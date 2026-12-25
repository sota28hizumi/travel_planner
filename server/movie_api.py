# ============================================================
# 動画 API：構成案 → 編集 → 書き出し（別スレッドで1本ずつ）→ 再生・保存
# 任意で、写真を1枚ずつ AI で動かす（i2v.py。既定では無効）
# ============================================================
import io
import json
import os
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from . import ai, db, i2v, media, movie_outline, movie_render
from .memories import fail, get_media, guard, media_of, require_project

router = APIRouter(dependencies=[Depends(guard)])

_render_lock = threading.Lock()   # 書き出しは1本ずつ
_live: dict = {}                  # 書き出し中：movie_id -> {"progress": 0..1, "cancel": bool}
_watching: set = set()            # 見張り中の AI カット（media_id）
_watch_lock = threading.Lock()
POLL_SEC = 6                      # Runway の案内：5秒より短い間隔で問い合わせない
POLL_MAX = 15 * 60


def notes_of(con, pid: str) -> dict:
    return {r["place_key"]: r["text"] for r in con.execute("SELECT place_key, text FROM memory_notes WHERE project_id = ?", (pid,))}


def outline_of(con, pid: str):
    r = con.execute("SELECT outline_json FROM movie_outlines WHERE project_id = ?", (pid,)).fetchone()
    return db.loads(r["outline_json"], None) if r else None


def save_outline(con, pid: str, outline: dict) -> None:
    con.execute("INSERT INTO movie_outlines (project_id, outline_json, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(project_id) DO UPDATE SET outline_json = excluded.outline_json, updated_at = excluded.updated_at",
                (pid, json.dumps(outline, ensure_ascii=False), db.now_iso()))


def movie_public(r) -> dict:
    if r is None:
        return None
    live = _live.get(r["id"])
    done = r["status"] == "done"
    return {"id": r["id"], "status": r["status"], "error": r["error"], "duration": r["duration"], "bytes": r["bytes"], "createdAt": r["created_at"],
            "progress": live["progress"] if live else (1 if done else 0), "url": f"/api/movies/{r['id']}/file" if done else None}


def cut_public(r) -> dict:
    return {"status": r["status"], "error": r["error"], "seconds": r["seconds"], "usd": r["usd"], "url": f"/api/media/{r['media_id']}/ai-cut/file" if r["status"] == "done" else None}


def latest(con, pid: str, only_done: bool = False):
    return con.execute("SELECT * FROM movies WHERE project_id = ?" + (" AND status = 'done'" if only_done else "") + " ORDER BY created_at DESC, rowid DESC LIMIT 1", (pid,)).fetchone()


@router.get("/api/projects/{pid}/movie")
def get_movie(pid: str):
    with db.connect() as con:
        require_project(con, pid)
        cuts = con.execute("SELECT * FROM ai_cuts WHERE project_id = ?", (pid,)).fetchall()
        outline, done = outline_of(con, pid), latest(con, pid, True)
        out = {"outline": outline, "job": movie_public(latest(con, pid)), "movie": movie_public(done),
               "movieIsOld": bool(done and db.loads(done["outline_json"], None) != outline),
               "cuts": {c["media_id"]: cut_public(c) for c in cuts}, "i2v": i2v.settings(), "ai": ai.ai_configured(),
               "ffmpeg": media.ffmpeg_path() is not None, "ffmpegHelp": media.FFMPEG_HELP}
    for c in cuts:  # 頼んだあとにサーバーが止まっていても、料金を払った分は受け取りに行く
        if c["status"] == "running" and c["task_id"]:
            watch(pid, c["media_id"], c["task_id"])
    return out


# ---------- 構成 ----------
class OutlineIn(BaseModel):
    trip: movie_outline.Trip
    seconds: int = 45
    sound: str = "none"
    useAi: bool = False


class OutlinePut(BaseModel):
    outline: dict


@router.post("/api/projects/{pid}/movie/outline")
def make_outline(pid: str, body: OutlineIn):
    with db.connect() as con:
        require_project(con, pid)
        rows = [dict(r) for r in media_of(con, pid)]
        notes = notes_of(con, pid)
    outline, source, note = movie_outline.make(body.trip, rows, notes, body.seconds, body.sound, body.useAi)
    if not outline["scenes"]:
        raise HTTPException(400, "動画に使える写真がありません。写真を追加して、場所に振り分けてください")
    with db.connect() as con:
        save_outline(con, pid, outline)
    return {"outline": outline, "source": source, "note": note}


@router.put("/api/projects/{pid}/movie/outline")
def put_outline(pid: str, body: OutlinePut):
    outline = movie_outline.clean(body.outline)
    with db.connect() as con:
        require_project(con, pid)
        save_outline(con, pid, outline)
    return outline


def resolver(pid: str):
    def resolve(scene: dict):
        with db.connect() as con:
            r = con.execute("SELECT * FROM media WHERE id = ? AND project_id = ? AND status = 'ready'", (scene["mediaId"], pid)).fetchone()
            cut = con.execute("SELECT * FROM ai_cuts WHERE media_id = ? AND status = 'done'", (scene["mediaId"],)).fetchone() if r and scene.get("useAi") else None
        if r is None:
            return None
        if cut and os.path.exists(media.file_path(pid, r["id"], "ai.mp4")):
            w, h = map(int, cut["ratio"].split(":"))
            return {"path": media.file_path(pid, r["id"], "ai.mp4"), "kind": "video", "width": w, "height": h}
        path = media.file_path(pid, r["id"], "clip.mp4" if r["kind"] == "video" else "display.jpg")
        return {"path": path, "kind": r["kind"], "width": r["width"], "height": r["height"]} if os.path.exists(path) else None
    return resolve


@router.get("/api/projects/{pid}/movie/frame/{index}.jpg")
def preview_frame(pid: str, index: int):
    """場面の下見：書き出しと同じ描画で1コマだけ作る"""
    with db.connect() as con:
        require_project(con, pid)
        o = outline_of(con, pid)
    if not o or not 0 <= index < len(o["scenes"]):
        raise HTTPException(404, "場面が見つかりません")
    movie = None
    try:
        media._pillow()
        s = o["scenes"][index]
        # 前後の駅が分かるよう全場面を渡し、消された写真の分だけ番号をずらす
        movie = movie_render.Movie(o, resolver(pid))
        same = [k for k, x in enumerate(movie.scenes) if {a: x.get(a) for a in s} == s]
        before = sum(1 for x in o["scenes"][:index] if x == s)
        if len(same) <= before:
            raise media.MediaError("この写真は、もう使えません")
        im = movie.draw_scene(same[before], s["sec"] * 0.62)
        buf = io.BytesIO()
        im.resize((540, 960)).save(buf, "JPEG", quality=84)
        return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except media.MediaError as e:
        fail(e)
    finally:
        if movie:
            movie.close()


# ---------- 書き出し ----------
@router.post("/api/projects/{pid}/movie/render")
def start_render(pid: str):
    if not media.ffmpeg_path():
        raise HTTPException(503, media.FFMPEG_HELP)
    with db.connect() as con:
        require_project(con, pid)
        o = outline_of(con, pid)
        if not o:
            raise HTTPException(400, "先に構成を作ってください")
        busy = con.execute("SELECT 1 FROM movies WHERE project_id = ? AND status IN ('queued', 'running')", (pid,)).fetchone()
        if busy:
            raise HTTPException(409, "いま書き出しています")
        mid = db.new_id("v")
        con.execute("INSERT INTO movies (id, project_id, status, outline_json, created_at) VALUES (?, ?, 'queued', ?, ?)", (mid, pid, json.dumps(o, ensure_ascii=False), db.now_iso()))
        row = con.execute("SELECT * FROM movies WHERE id = ?", (mid,)).fetchone()
        _live[mid] = {"progress": 0.0, "cancel": False}
    threading.Thread(target=_render, args=(mid, pid, o), daemon=True).start()
    return movie_public(row)


def _set(mid: str, **f) -> None:
    with db.connect() as con:
        con.execute(f"UPDATE movies SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", (*f.values(), mid))


def _render(mid: str, pid: str, outline: dict) -> None:
    live = _live[mid]
    try:
        with _render_lock:
            if live["cancel"]:
                raise movie_render.Cancelled()
            _set(mid, status="running")
            os.makedirs(media.project_dir(pid), exist_ok=True)
            out = media.file_path(pid, mid, "movie.mp4")
            info = movie_render.render(outline, resolver(pid), out, lambda p: live.update(progress=p), lambda: live["cancel"])
        with db.connect() as con:
            if con.execute("UPDATE movies SET status = 'done', duration = ?, bytes = ? WHERE id = ?", (info["duration"], info["bytes"], mid)).rowcount == 0:
                media.remove_files(pid, mid)  # 書き出しているあいだに旅が消された
            old = [r["id"] for r in con.execute("SELECT id FROM movies WHERE project_id = ? AND id != ?", (pid, mid))]
            con.execute("DELETE FROM movies WHERE project_id = ? AND id != ?", (pid, mid))
        for x in old:  # 残すのは最新の1本だけ
            media.remove_files(pid, x)
    except movie_render.Cancelled:
        with db.connect() as con:
            con.execute("DELETE FROM movies WHERE id = ?", (mid,))
    except media.MediaError as e:
        _set(mid, status="error", error=str(e))
    except Exception as e:  # noqa: BLE001 - 理由を画面に出し、サーバーは止めない
        _set(mid, status="error", error=f"動画を書き出せませんでした（{type(e).__name__}）")
    finally:
        _live.pop(mid, None)


@router.post("/api/movies/{mid}/cancel")
def cancel_render(mid: str):
    if mid in _live:
        _live[mid]["cancel"] = True
    return {"ok": True}


@router.get("/api/movies/{mid}/file")
def movie_file(mid: str, download: bool = False):
    with db.connect() as con:
        r = con.execute("SELECT m.*, p.name FROM movies m JOIN projects p ON p.id = m.project_id WHERE m.id = ? AND m.status = 'done'", (mid,)).fetchone()
    path = media.file_path(r["project_id"], mid, "movie.mp4") if r else ""
    if not r or not os.path.exists(path):
        raise HTTPException(404, "動画が見つかりません")
    name = "".join(ch for ch in r["name"] if ch not in '\\/:*?"<>|')[:40] + ".mp4"
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "private, no-cache"}, **({"filename": name} if download else {}))


# ---------- 写真を AI で動かす（任意・有料） ----------
class CutIn(BaseModel):
    seconds: int = 5
    motion: str = "still"
    approvedUsd: float   # 画面で承認した金額。見積もりと違えば送らない


@router.post("/api/media/{mid}/ai-cut")
def start_cut(mid: str, body: CutIn):
    conf = i2v.settings()
    if not conf["enabled"]:
        raise HTTPException(403, "写真をAIで動かす機能は無効です。使うには server/.env に設定が要ります")
    if body.seconds not in i2v.SECONDS:
        raise HTTPException(400, "長さは5秒か10秒です")
    usd = i2v.price(body.seconds)
    if abs(usd - body.approvedUsd) > 0.001:
        raise HTTPException(409, f"見積もりが変わりました（${usd:.2f}）。もう一度確かめてください")
    if usd > conf["maxUsd"]:
        raise HTTPException(400, f"1回の上限（${conf['maxUsd']:.2f}）を超えます")
    if not media.ffmpeg_path():
        raise HTTPException(503, media.FFMPEG_HELP)
    with db.connect() as con:
        m = get_media(con, mid)
        if m["kind"] != "photo" or m["status"] != "ready":
            raise HTTPException(400, "写真だけ動かせます")
        pid = m["project_id"]
        # 先に「頼んでいる途中」の印を付ける。二度押しで2回分の料金がかからないように
        cur = con.execute("INSERT INTO ai_cuts (media_id, project_id, status, seconds, usd, ratio, created_at) VALUES (?, ?, 'running', ?, ?, ?, ?) "
                          "ON CONFLICT(media_id) DO UPDATE SET status = 'running', error = NULL, task_id = NULL, seconds = excluded.seconds, usd = excluded.usd, "
                          "ratio = excluded.ratio, created_at = excluded.created_at WHERE ai_cuts.status != 'running'",
                          (mid, pid, body.seconds, usd, i2v.ratio_for(m["width"], m["height"]), db.now_iso()))
        if cur.rowcount == 0:
            raise HTTPException(409, "この写真は、いま動かしています")
    try:
        task = i2v.start(media.file_path(pid, mid, "display.jpg"), m["width"], m["height"], body.seconds, body.motion)
    except Exception as e:  # noqa: BLE001
        _set_cut(mid, status="error", error=str(e) if isinstance(e, media.MediaError) else f"頼めませんでした（{type(e).__name__}）")
    else:
        _set_cut(mid, task_id=task)
        watch(pid, mid, task)
    with db.connect() as con:
        return cut_public(con.execute("SELECT * FROM ai_cuts WHERE media_id = ?", (mid,)).fetchone())


def _set_cut(mid: str, **f) -> None:
    with db.connect() as con:
        con.execute(f"UPDATE ai_cuts SET {', '.join(k + ' = ?' for k in f)} WHERE media_id = ?", (*f.values(), mid))


def watch(pid: str, mid: str, task: str) -> None:
    with _watch_lock:
        if mid in _watching:
            return
        _watching.add(mid)
    threading.Thread(target=_watch, args=(pid, mid, task), daemon=True).start()


def _watch(pid: str, mid: str, task: str) -> None:
    try:
        end, misses = time.monotonic() + POLL_MAX, 0
        while time.monotonic() < end:
            try:
                r = i2v.check(task)
                misses = 0
            except media.MediaError:
                misses += 1  # 通信の途切れで、払った分をあきらめない
                if misses >= 5:
                    raise
                r = {"state": "running"}
            if r["state"] == "done":
                i2v.fetch(r["url"], media.file_path(pid, mid, "ai.mp4"))
                _set_cut(mid, status="done")
                return
            if r["state"] == "failed":
                raise media.MediaError(f"Runway で作れませんでした（{r['why']}）")
            time.sleep(POLL_SEC)
        raise media.MediaError("時間がかかりすぎています。Runway の管理画面で確かめてください")
    except Exception as e:  # noqa: BLE001
        _set_cut(mid, status="error", error=str(e) if isinstance(e, media.MediaError) else f"受け取れませんでした（{type(e).__name__}）")
    finally:
        _watching.discard(mid)


@router.get("/api/media/{mid}/ai-cut/file")
def cut_file(mid: str):
    with db.connect() as con:
        m = get_media(con, mid)
    path = media.file_path(m["project_id"], mid, "ai.mp4")
    if not os.path.exists(path):
        raise HTTPException(404, "動画が見つかりません")
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "private, no-cache"})
