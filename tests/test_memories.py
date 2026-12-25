# 思い出（写真・動画・ひとこと）のAPIを検証する。写真と動画はこの場で生成する（実写は使わない）
#   ..\.venv\Scripts\python.exe tests\test_memories.py
import io
import os
import sqlite3
import sys
import tempfile
import time

TMP = tempfile.mkdtemp()
DB = os.path.join(TMP, "test.db")
os.environ["PLANNER_DB_PATH"] = DB
os.environ["PLANNER_DISABLE_AI"] = "1"
os.environ.pop("PLANNER_MEDIA_DIR", None)
os.environ.pop("PLANNER_PUBLIC_URL", None)

# 以前の版のDB（media 表がなく、日程に itemId もない）を先に作っておく
with sqlite3.connect(DB) as con:
    con.executescript("""
    CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, name_auto INTEGER NOT NULL DEFAULT 1, region TEXT, start_date TEXT,
      num_days INTEGER, status TEXT NOT NULL DEFAULT 'collecting', plan_json TEXT, share_token TEXT UNIQUE, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    INSERT INTO projects VALUES ('pold', '前からある旅', 0, '京都', '2026-10-10', 1, 'done', '{"region":"京都","days":[{"items":[{"spotId":"kyoto-1"}]}]}', 'tok', 'x', 'x');
    """)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from server import db, media  # noqa: E402
from server.main import app  # noqa: E402

c = TestClient(app)
ok = ng = 0


def check(name, cond):
    global ok, ng
    ok, ng = ok + bool(cond), ng + (not cond)
    print("  OK:" if cond else "  NG:", name)


def photo(color=(200, 80, 40), size=(1600, 1200), when="2026:10:10 09:30:00", offset="+09:00", gps=(34.9671, 135.7727), fmt="JPEG", orient=None):
    im = Image.new("RGB", size, color)
    ex = Image.Exif()
    if orient:
        ex[0x0112] = orient
    if when:
        sub = ex.get_ifd(0x8769)
        sub[0x9003] = when
        if offset:
            sub[0x9011] = offset
    if gps:
        g = ex.get_ifd(0x8825)
        dms = lambda v: (float(int(v)), float(int(v % 1 * 60)), round(v * 3600 % 60, 3))  # noqa: E731
        g[1], g[2], g[3], g[4] = "N", dms(gps[0]), "E", dms(gps[1])
    buf = io.BytesIO()
    im.save(buf, fmt, exif=ex, quality=80)
    return buf.getvalue()


def add(pid, data, name="a.jpg", **kw):
    return c.post(f"/api/projects/{pid}/media", params={"name": name}, content=data, **kw)


print("[1] 前の版のDB")
r = c.get("/api/projects/pold")
check("前からある旅がそのまま読める", r.status_code == 200 and r.json()["plan"]["days"][0]["items"][0]["spotId"] == "kyoto-1")
r = c.get("/api/projects/pold/memories")
check("前からある旅にも思い出を足せる", r.status_code == 200 and r.json()["media"] == [] and r.json()["notes"] == {})
db.init_db()
check("もう一度起動してもデータは残る", c.get("/api/projects/pold").status_code == 200)

print("[2] 写真")
pid = c.post("/api/projects", json={"plan": {"region": "京都", "startDate": "2026-10-10", "days": [{"items": []}]}}).json()["id"]
one = photo()
r = add(pid, one)
m = r.json()
check("追加 200", r.status_code == 200 and m["status"] == "ready" and m["kind"] == "photo")
check("撮影日時と場所を読む", m["takenAt"] == "2026-10-10T09:30:00" and abs(m["lat"] - 34.9671) < 1e-4 and abs(m["lng"] - 135.7727) < 1e-4)
img = c.get(m["display"])
saved = Image.open(io.BytesIO(img.content))
check("表示用の控えに撮影場所が残らない", img.status_code == 200 and len(saved.getexif()) == 0 and b"GPS" not in img.content and b"Exif" not in img.content)
check("サムネイルは小さい", max(Image.open(io.BytesIO(c.get(m["thumb"]).content)).size) == media.THUMB_PX)
r = add(pid, one, "b.jpg")
check("同じ写真は二重に登録しない", r.json()["duplicate"] is True and r.json()["id"] == m["id"])
r = add(pid, photo((1, 2, 3), size=(4000, 3000)))
check("大きい写真は長辺2048pxに縮める", r.json()["width"] == 2048 and r.json()["height"] == 1536)
r = add(pid, photo((4, 5, 6), orient=6))
check("横倒しで記録された写真を起こす", r.json()["width"] == 1200 and r.json()["height"] == 1600)
r = add(pid, photo((7, 8, 9), when="2026:10:09 17:30:00", offset="-07:00", gps=None))
check("海外の時差で記録されていたら日本時間に直す", r.json()["takenAt"] == "2026-10-10T09:30:00")
r = add(pid, photo((9, 8, 7), when=None, gps=None), "IMG_20261010_131500.jpg")
check("EXIF がなければファイル名の日時を使う", r.json()["takenAt"] == "2026-10-10T13:15:00" and r.json()["lat"] is None)
r = add(pid, photo((9, 9, 7), when=None, gps=None), "PXL_20261010_041500123.jpg")
check("Pixel のファイル名は世界標準時", r.json()["takenAt"] == "2026-10-10T13:15:00")
r = add(pid, photo((9, 9, 9), when="0000:00:00 00:00:00", gps=(0.0, 0.0)))
check("壊れた日時と 0,0 の位置は使わない", r.json()["takenAt"] is None and r.json()["lat"] is None)
if media.capabilities()["heic"]:
    r = add(pid, photo((50, 90, 60), size=(640, 480), fmt="HEIF"), "IMG_0001.HEIC")
    check("iPhone の HEIC を読める", r.status_code == 200 and r.json()["takenAt"] == "2026-10-10T09:30:00")
r = add(pid, b"not an image", "x.jpg")
check("画像でないファイルは理由を返す", r.status_code == 400 and "読めません" in r.json()["detail"])
check("失敗したものは一覧に残らない", all(x["status"] == "ready" for x in c.get(f"/api/projects/{pid}/memories").json()["media"]))
check("対象外の形式は断る", add(pid, b"x", "x.exe").status_code == 400)
check("空のファイルは断る", add(pid, b"", "x.jpg").status_code == 400)
check("ない旅には追加できない", add("pnone", one).status_code == 404)

print("[3] 振り分け・説明・ひとこと")
r = c.put(f"/api/projects/{pid}/media/sort", json={"items": [{"id": m["id"], "placeKey": "i-kyoto-2", "sortBy": "gps"}]})
got = next(x for x in r.json() if x["id"] == m["id"])
check("候補として保存（まだ確定しない）", got["placeKey"] == "i-kyoto-2" and got["sortBy"] == "gps" and got["confirmed"] is False)
r = c.patch(f"/api/media/{m['id']}", json={"placeKey": "i-kyoto-5"})
check("手で移すと確定になる", r.json()["placeKey"] == "i-kyoto-5" and r.json()["confirmed"] is True and r.json()["sortBy"] == "manual")
r = c.patch(f"/api/media/{m['id']}", json={"caption": " だし巻き ", "favorite": True})
check("説明と「動画に使う」", r.json()["caption"] == "だし巻き" and r.json()["favorite"] is True and r.json()["placeKey"] == "i-kyoto-5")
c.put(f"/api/projects/{pid}/notes", json={"placeKey": "i-kyoto-5", "text": "昼前には行列"})
c.put(f"/api/projects/{pid}/notes", json={"placeKey": "trip", "text": "晴れた"})
check("ひとことを保存", c.get(f"/api/projects/{pid}/memories").json()["notes"] == {"i-kyoto-5": "昼前には行列", "trip": "晴れた"})
c.put(f"/api/projects/{pid}/notes", json={"placeKey": "trip", "text": ""})
check("空にすると消える", "trip" not in c.get(f"/api/projects/{pid}/memories").json()["notes"])
c.put(f"/api/projects/{pid}/plan", json={"plan": {"region": "京都", "startDate": "2026-10-10", "days": [{"items": []}]}})
check("計画を保存し直しても写真とひとことは残る", len(c.get(f"/api/projects/{pid}/memories").json()["media"]) >= 6 and "i-kyoto-5" in c.get(f"/api/projects/{pid}/memories").json()["notes"])
check("一覧に写真の枚数が出る", next(p for p in c.get("/api/projects").json() if p["id"] == pid)["mediaCount"] >= 6)

print("[4] 写真を守る")
check("別のサイトからは読めない", c.get(f"/api/projects/{pid}/memories", headers={"Origin": "https://evil.example"}).status_code == 403)
check("別のサイトの画像としても読めない", c.get(m["display"], headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403)
check("自分の画面からは読める", c.get(m["display"], headers={"Origin": "http://testserver"}).status_code == 200)
os.environ["PLANNER_PUBLIC_URL"] = "https://example.com"
check("外部公開の設定があると、写真の機能は止まる", c.get(m["display"]).status_code == 403 and c.get(f"/api/projects/{pid}").status_code == 200)
os.environ.pop("PLANNER_PUBLIC_URL")
check("決めた名前のファイル以外は配らない", c.get(f"/api/media/{m['id']}/test.db").status_code == 404 and c.get("/api/media/..%2f..%2ftest/thumb.jpg").status_code == 404)

print("[5] 動画クリップ")
text = """  Metadata:
    creation_time   : 2026-10-10T01:00:00.000000Z
    com.apple.quicktime.location.ISO6709: +34.9671+135.7727+030.123/
    com.apple.quicktime.creationdate: 2026-10-10T10:00:05+0900
  Duration: 00:01:12.50, start: 0.000000, bitrate: 1000 kb/s
  Stream #0:0[0x1](und): Video: hevc (Main) (hvc1 / 0x31637668), yuv420p, 1920x1080"""
p = media.parse_probe(text)
check("iPhone の動画の撮影日時・場所・長さを読む", p["takenAt"] == "2026-10-10T10:00:05" and p["lat"] == 34.9671 and p["duration"] == 72.5 and p["video"])
p = media.parse_probe(text.replace("    com.apple.quicktime.creationdate: 2026-10-10T10:00:05+0900\n", ""))
check("世界標準時の撮影日時は日本時間に直す", p["takenAt"] == "2026-10-10T10:00:00")
if media.ffmpeg_path():
    src = os.path.join(TMP, "src.mp4")
    media.run_ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc=size=1280x960:rate=30:duration=2", "-metadata", "creation_time=2026-10-10T01:00:00Z", src])
    r = add(pid, open(src, "rb").read(), "clip.mov")
    v = r.json()
    check("動画は受け取ってから変換する", r.status_code == 200 and v["kind"] == "video")
    for _ in range(100):
        v = next(x for x in c.get(f"/api/projects/{pid}/memories").json()["media"] if x["id"] == v["id"])
        if v["status"] != "processing":
            break
        time.sleep(0.2)
    check("変換が終わると再生できる", v["status"] == "ready" and abs(v["duration"] - 2) < 0.2 and v["height"] == 720 and v["takenAt"] == "2026-10-10T10:00:00")
    r = c.get(v["clip"], headers={"Range": "bytes=0-99"})
    check("途中からの再生に対応（iPhone で必要）", r.status_code == 206 and len(r.content) == 100)
    check("動画の控えに撮影日時が残らない", media.probe(media.file_path(pid, v["id"], "clip.mp4"))["takenAt"] is None)
else:
    print("  -- ffmpeg がないため、動画の変換は確かめていません")
real, media.ffmpeg_path = media.ffmpeg_path, lambda: None
r = add(pid, b"xxxx", "clip.mp4")
check("ffmpeg がなければ、入れ方を返す（止まらない）", r.status_code == 503 and "pip install" in r.json()["detail"])
check("ffmpeg がなくても写真は使える", add(pid, photo((60, 61, 62))).status_code == 200 and c.get(f"/api/projects/{pid}/memories").json()["can"]["ffmpeg"] is False)
media.ffmpeg_path = real

print("[6] 消す")
folder = media.project_dir(pid)
check("1枚消すとファイルも消える", c.delete(f"/api/media/{m['id']}").status_code == 200 and not any(f.startswith(m["id"]) for f in os.listdir(folder)) and c.get(m["display"]).status_code == 404)
c.delete(f"/api/projects/{pid}")
check("旅を消すと、写真とひとことも消える", not os.path.exists(folder) and db.connect().execute("SELECT COUNT(*) FROM media").fetchone()[0] == 0
      and db.connect().execute("SELECT COUNT(*) FROM memory_notes").fetchone()[0] == 0)

print(f"\n合計: OK {ok} / NG {ng}")
sys.exit(1 if ng else 0)
