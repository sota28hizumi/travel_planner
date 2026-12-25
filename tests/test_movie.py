# 動画（構成・書き出し・AIで動かす）のAPIを検証する。写真はこの場で生成し、外部サービスは偽物に差し替える（料金はかからない）
#   ..\.venv\Scripts\python.exe tests\test_movie.py
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.error

TMP = tempfile.mkdtemp()
os.environ["PLANNER_DB_PATH"] = os.path.join(TMP, "test.db")
os.environ["PLANNER_DISABLE_AI"] = "1"
for k in ("PLANNER_MEDIA_DIR", "PLANNER_PUBLIC_URL", "PLANNER_I2V", "RUNWAYML_API_SECRET", "PLANNER_I2V_MAX_USD"):
    os.environ[k] = ""  # server/.env に本物のキーがあっても使わない

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from server import ai, db, i2v, media, movie_api, movie_outline, movie_render, movie_sound  # noqa: E402
from server.main import app  # noqa: E402

c = TestClient(app)
ok = ng = 0


def check(name, cond, got=None):
    global ok, ng
    ok, ng = ok + bool(cond), ng + (not cond)
    print("  OK:" if cond else "  NG:", name, "" if cond or got is None else got)


def photo(n, size=(800, 600)):
    im = Image.new("RGB", size, (40 + n * 9 % 200, 90, 200 - n * 11 % 180))
    ImageDraw.Draw(im).rectangle((n * 5, 40, n * 5 + 90, 200), fill=(240, 220, 90))
    ex = Image.Exif()
    ex.get_ifd(0x8769)[0x9003] = f"2026:10:{10 + n // 8} {9 + n % 8:02d}:00:00"
    b = io.BytesIO()
    im.save(b, "JPEG", exif=ex)
    return b.getvalue()


# 書体が1つも入っていない機械（CI）でも、描画の流れは確かめる
try:
    movie_render.load_font("gothic", 30)
except media.MediaError as e:
    check("書体がなければ、直し方を伝える", "PLANNER_FONT" in str(e))
    movie_render.load_font = lambda kind, size: ImageFont.load_default(size)

pid = c.post("/api/projects", json={"plan": {"region": "京都", "startDate": "2026-10-10", "days": [{"items": []}, {"items": []}]}}).json()["id"]
ids = []
for n in range(12):
    ids.append(c.post(f"/api/projects/{pid}/media", params={"name": f"{n}.jpg"}, content=photo(n, (600, 900) if n % 5 == 1 else (800, 600))).json()["id"])
keys = ["i-a", "i-a", "i-a", "i-b", "i-b", "hotel:0", "day:0", "day:0", "i-c", "i-c", "i-d", None]
c.put(f"/api/projects/{pid}/media/sort", json={"items": [{"id": i, "placeKey": k, "sortBy": "gps"} for i, k in zip(ids, keys)]})
c.patch(f"/api/media/{ids[2]}", json={"favorite": True, "caption": "夕日"})
c.put(f"/api/projects/{pid}/notes", json={"placeKey": "i-b", "text": "だし巻きの串がおいしい。昼前には行列"})
c.put(f"/api/projects/{pid}/notes", json={"placeKey": "trip", "text": "2日とも晴れ"})
trip = {
    "title": "秋の京都", "region": "京都", "dates": "2026年10月10日 – 10月11日", "stampDate": "2026.10.10", "facts": "2日間　4か所",
    "days": [{"label": "1日目　10/10（土）", "points": [{"name": "A", "lat": 34.96, "lng": 135.77, "order": 1}, {"name": "B", "lat": 35.0, "lng": 135.76, "order": 2}]}, {"label": "2日目　10/11（日）", "points": []}],
    "places": [{"key": "i-a", "name": "A寺", "day": 0}, {"key": "i-b", "name": "B市場", "day": 0}, {"key": "hotel:0", "name": "宿", "day": 0}, {"key": "day:0", "name": "移動中など", "day": 0},
               {"key": "i-c", "name": "C寺", "day": 1}, {"key": "i-d", "name": "D橋", "day": 1}, {"key": "day:1", "name": "移動中など", "day": 1}],
}


def make(**kw):
    return c.post(f"/api/projects/{pid}/movie/outline", json={"trip": trip, **kw})


print("[1] 構成")
r = c.get(f"/api/projects/{pid}/movie").json()
check("はじめは何もない", r["outline"] is None and r["movie"] is None and r["i2v"]["enabled"] is False)
o = make(seconds=30).json()["outline"]
kinds = [s["type"] for s in o["scenes"]]
shots = [s for s in o["scenes"] if s["type"] == "photo"]
check("表紙・日ごとの地図・写真・結びの順に並ぶ", kinds[0] == "title" and kinds[1] == "day" and kinds.count("day") == 2 and kinds[-1] == "end", kinds)
check("選んだ長さに近い", abs(sum(s["sec"] for s in o["scenes"]) - 30) < 5)
check("優先の写真は必ず入り、説明が字幕になる", any(s["mediaId"] == ids[2] and s["caption"] == "夕日" for s in shots))
check("ひとことの最初の一文が字幕になる", any(s["place"] == "B市場" and s["caption"] == "だし巻きの串がおいしい" for s in shots))
check("場所が偏らない", {"A寺", "B市場", "C寺", "D橋"} <= {s["place"] for s in shots}, [s["place"] for s in shots])
check("場所の分からない写真は使わない", ids[11] not in [s["mediaId"] for s in shots])
check("写真は撮った順", [s["mediaId"] for s in shots] == [i for i in ids if i in {s["mediaId"] for s in shots}])
check("結びに旅の感想", o["scenes"][-1]["caption"] == "2日とも晴れ" and o["scenes"][-1]["facts"] == "2日間　4か所")
long = make(seconds=60).json()["outline"]
check("長くすると写真が増える", sum(s["type"] == "photo" for s in long["scenes"]) == 11)
check("保存されている", c.get(f"/api/projects/{pid}/movie").json()["outline"] == long)
empty = c.post("/api/projects", json={"plan": {"region": "奈良"}}).json()["id"]
r = c.post(f"/api/projects/{empty}/movie/outline", json={"trip": trip})
check("写真がなければ、次にすることを伝える", r.status_code == 400 and "写真を追加" in r.json()["detail"])

bad = dict(o, sound="../x", scenes=o["scenes"][:4] + [{"type": "script"}, {"type": "photo", "mediaId": ids[0], "sec": 999, "caption": "長" * 200}, {"type": "photo", "mediaId": ids[0], "sec": "abc"}])
r = c.put(f"/api/projects/{pid}/movie/outline", json={"outline": bad}).json()
check("編集した内容は、描ける範囲に整える", r["sound"] == "none" and r["scenes"][4]["sec"] == 8 and len(r["scenes"][4]["caption"]) == 40 and len(r["scenes"]) == 6)

print("[2] Claude（偽物）")
seen = {}


class FakeMessages:
    def parse(self, **kw):
        seen.update(kw)
        cuts = [movie_outline.DraftCut(media_id=ids[4], caption="行列のできる串"), movie_outline.DraftCut(media_id="m_nai", caption="x"), movie_outline.DraftCut(media_id=ids[8], caption="")]
        return types.SimpleNamespace(stop_reason="end_turn", parsed_output=movie_outline.Draft(cuts=cuts))


r = make(useAi=True).json()
check("キーがなければルールで作り、そう伝える", r["source"] == "rules" and "キー" in r["note"])
fake = types.ModuleType("anthropic")
fake.Anthropic = lambda: types.SimpleNamespace(messages=FakeMessages())
real_anthropic, sys.modules["anthropic"] = sys.modules.get("anthropic"), fake
real_conf, ai.ai_configured = ai.ai_configured, lambda: True
r = make(useAi=True).json()
used = [s for s in r["outline"]["scenes"] if s["type"] == "photo"]
check("選ばれた写真と字幕を使い、存在しない写真は捨てる", r["source"] == "claude" and [s["mediaId"] for s in used] == [ids[4], ids[8]] and used[0]["caption"] == "行列のできる串")
text = json.dumps(seen["messages"], ensure_ascii=False)
check("写真そのものと位置情報は送らない", "base64" not in text and "135.7" not in text and "だし巻き" in text)
fake.Anthropic = lambda: (_ for _ in ()).throw(RuntimeError("x"))
r = make(useAi=True).json()
check("失敗したらルールに切り替わる", r["source"] == "rules" and "呼び出せなかった" in r["note"] and len(r["outline"]["scenes"]) > 5)
ai.ai_configured = real_conf
if real_anthropic:
    sys.modules["anthropic"] = real_anthropic
else:
    del sys.modules["anthropic"]

print("[3] 書き出し")


def wait_job(limit=90):
    end = time.time() + limit
    while time.time() < end:
        s = c.get(f"/api/projects/{pid}/movie").json()
        if s["job"] is None or s["job"]["status"] in ("done", "error"):
            return s
        time.sleep(0.2)
    return s


short = dict(o, sound="musicbox", scenes=[dict(o["scenes"][0], sec=1.2), dict(o["scenes"][1], sec=1.2), dict(shots[0], sec=1.2), dict(shots[-1], sec=1.2), dict(o["scenes"][-1], sec=1.2)])
c.put(f"/api/projects/{pid}/movie/outline", json={"outline": short})
r = c.get(f"/api/projects/{pid}/movie/frame/2.jpg")
check("場面の下見が1コマ返る", r.status_code == 200 and Image.open(io.BytesIO(r.content)).size == (540, 960), r.text[:200] if r.status_code != 200 else None)
check("範囲の外の場面は 404", c.get(f"/api/projects/{pid}/movie/frame/99.jpg").status_code == 404)
if media.ffmpeg_path():
    r = c.post(f"/api/projects/{pid}/movie/render")
    check("書き出しを始められる", r.status_code == 200 and r.json()["status"] == "queued")
    check("同じ旅を二重に書き出さない", c.post(f"/api/projects/{pid}/movie/render").status_code == 409)
    s = wait_job()
    check("書き出しが終わる", s["job"]["status"] == "done" and s["movieIsOld"] is False, s["job"])
    v = c.get(s["movie"]["url"], headers={"Range": "bytes=0-99"})
    check("途中からの再生に対応（iPhone で必要）", v.status_code == 206)
    v = c.get(s["movie"]["url"] + "?download=true")
    check("名前を付けて保存できる", "filename" in v.headers["content-disposition"])
    path = media.file_path(pid, s["movie"]["id"], "movie.mp4")
    info = subprocess.run([media.ffmpeg_path(), "-hide_banner", "-i", path], capture_output=True).stderr.decode("utf-8", "replace")
    check("1080x1920・H.264・30fps・音あり", all(x in info for x in ("1080x1920", "h264", "30 fps", "Audio: aac")), info[-400:])
    check("長さが構成と同じ", abs(s["movie"]["duration"] - 6.0) < 0.1 and abs(media.probe(path)["duration"] - 6.0) < 0.3)
    c.put(f"/api/projects/{pid}/movie/outline", json={"outline": dict(short, title="別の題")})
    check("直すと「変更前の動画」と分かる", c.get(f"/api/projects/{pid}/movie").json()["movieIsOld"] is True)
    first = s["movie"]["id"]
    c.put(f"/api/projects/{pid}/movie/outline", json={"outline": o})
    job = c.post(f"/api/projects/{pid}/movie/render").json()
    time.sleep(0.5)
    c.post(f"/api/movies/{job['id']}/cancel")
    end = time.time() + 20
    while job["id"] in movie_api._live and time.time() < end:
        time.sleep(0.1)
    s = c.get(f"/api/projects/{pid}/movie").json()
    check("途中でやめると、前の動画が残る", s["movie"]["id"] == first and s["job"]["id"] == first and not [f for f in os.listdir(media.project_dir(pid)) if f.endswith(".part.mp4")])
    real_render, movie_render.render = movie_render.render, lambda *a: (_ for _ in ()).throw(ZeroDivisionError())
    c.post(f"/api/projects/{pid}/movie/render")
    s = wait_job()
    check("失敗しても止まらず、理由と前の動画が残る", s["job"]["status"] == "error" and "書き出せません" in s["job"]["error"] and s["movie"]["id"] == first)
    movie_render.render = real_render
else:
    print("  -- ffmpeg がないため、書き出しは確かめていません")
real, media.ffmpeg_path = media.ffmpeg_path, lambda: None
r = c.post(f"/api/projects/{pid}/movie/render")
check("ffmpeg がなければ、入れ方を返す", r.status_code == 503 and "pip install" in r.json()["detail"])
media.ffmpeg_path = real
with db.connect() as con:
    con.execute("INSERT INTO movies (id, project_id, status, outline_json, created_at) VALUES ('v_stop', ?, 'running', '{}', '2099-01-01')", (pid,))
db.init_db()
r = c.get(f"/api/projects/{pid}/movie").json()["job"]
check("書き出し中に止まったら、もう一度できる状態に戻る", r["id"] == "v_stop" and r["status"] == "error")
wav = os.path.join(TMP, "m.wav")
movie_sound.write_music(wav, 3.0)
check("音は、その場で作る", os.path.getsize(wav) > 100_000)

print("[4] 写真をAIで動かす（偽の Runway）")
calls = []
state = {"status": ["RUNNING"], "fail": None}
clip = os.path.join(TMP, "clip.mp4")
if media.ffmpeg_path():
    media.run_ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc=size=1104x832:rate=24:duration=1", "-pix_fmt", "yuv420p", clip])


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def fake_open(req, timeout=None):
    if isinstance(req, str):
        return open(clip, "rb")
    calls.append((req.get_method(), req.full_url, dict(req.header_items()), json.loads(req.data) if req.data else None))
    if state["fail"]:
        raise urllib.error.HTTPError(req.full_url, state["fail"], "x", {}, io.BytesIO(b'{"error":"nope"}'))
    if req.get_method() == "POST":
        return Reply(b'{"id":"17f20503-6c24-4c16-946b-35dbbce2af2f"}')
    s = state["status"].pop(0) if len(state["status"]) > 1 else state["status"][0]
    return Reply(json.dumps({"status": s, "output": ["https://cdn.example/x.mp4"] if s == "SUCCEEDED" else None, "failure": "blocked"}).encode())


i2v.urllib.request.urlopen = fake_open
movie_api.POLL_SEC = 0.05
m = ids[0]
go = lambda usd=0.25, seconds=5, mid=m: c.post(f"/api/media/{mid}/ai-cut", json={"seconds": seconds, "motion": "still", "approvedUsd": usd})  # noqa: E731


def wait_cut(mid=m):
    end = time.time() + 20
    while time.time() < end:
        s = c.get(f"/api/projects/{pid}/movie").json()["cuts"].get(mid)
        if s and s["status"] != "running":
            return s
        time.sleep(0.1)
    return s


check("設定がなければ動かない", go().status_code == 403 and not calls)
os.environ["RUNWAYML_API_SECRET"] = "key_test_secret"
check("キーだけでは有効にならない", go().status_code == 403 and not calls)
os.environ["PLANNER_I2V"] = "on"
conf = c.get(f"/api/projects/{pid}/movie")
check("画面にキーを渡さない", conf.json()["i2v"]["enabled"] is True and "key_test_secret" not in conf.text)
check("承認した金額が見積もりと違えば送らない", go(usd=0.10).status_code == 409 and not calls)
os.environ["PLANNER_I2V_MAX_USD"] = "0.3"
check("1回の上限を超えたら送らない", go(usd=0.5, seconds=10).status_code == 400 and not calls)
if media.ffmpeg_path():
    res = []
    ts = [threading.Thread(target=lambda: res.append(go().status_code)) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    state["status"] = ["SUCCEEDED"]
    s = wait_cut()
    posts = [x for x in calls if x[0] == "POST"]
    check("二度押ししても、頼むのは1回", sorted(res) == [200, 409, 409, 409] and len(posts) == 1, (res, len(posts)))
    _, url, head, body = posts[0]
    check("Runway の決まりどおりに送る", url == "https://api.dev.runwayml.com/v1/image_to_video" and head["Authorization"] == "Bearer key_test_secret" and head["X-runway-version"] == "2024-11-06"
          and body["model"] == "gen4_turbo" and body["duration"] == 5 and body["ratio"] == "1104:832" and body["promptImage"].startswith("data:image/jpeg;base64,"))
    check("できた動画を手元に取り込む", s["status"] == "done" and s["usd"] == 0.25 and c.get(s["url"]).status_code == 200, s)
    c.put(f"/api/projects/{pid}/movie/outline", json={"outline": dict(short, scenes=[dict(shots[0], mediaId=m, sec=1.2, useAi=True)])})
    src = movie_api.resolver(pid)({"mediaId": m, "useAi": True})
    check("動画の場面に使われる", src["kind"] == "video" and src["width"] == 1104 and c.get(f"/api/projects/{pid}/movie/frame/0.jpg").status_code == 200)
    check("使わないと決めれば元の写真", movie_api.resolver(pid)({"mediaId": m, "useAi": False})["kind"] == "photo")
    state["status"] = ["FAILED"]
    go(mid=ids[3])
    s = wait_cut(ids[3])
    check("失敗の理由が残る", s["status"] == "error" and "blocked" in s["error"], s)
    state["fail"] = 402
    s = go(mid=ids[4]).json()
    check("クレジット不足が分かる", s["status"] == "error" and "クレジット" in s["error"], s)

print("[5] 消す・守る")
r = c.get(f"/api/projects/{pid}/movie", headers={"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"})
check("よそのサイトからは読めない", r.status_code == 403, r.status_code)
folder = media.project_dir(pid)
c.delete(f"/api/projects/{pid}")
with db.connect() as con:
    left = [con.execute(f"SELECT COUNT(*) FROM {t} WHERE project_id = ?", (pid,)).fetchone()[0] for t in ("movies", "movie_outlines", "ai_cuts", "media")]
check("旅を消すと、動画と構成も消える", left == [0, 0, 0, 0] and not os.path.exists(folder), left)
code = "import sys\nfor m in ('PIL','imageio_ffmpeg','pillow_heif'): sys.modules[m]=None\nimport server.main\nprint('started')"
r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, env=dict(os.environ, PLANNER_DB_PATH=os.path.join(TMP, "b.db")))
check("追加のライブラリを入れる前でも、アプリは起動する", "started" in r.stdout, r.stderr[-300:])

print(f"\n合計: OK {ok} / NG {ng}")
sys.exit(1 if ng else 0)
