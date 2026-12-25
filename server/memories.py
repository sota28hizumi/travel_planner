# ============================================================
# 旅の思い出 API（写真・動画・ひとこと）
#  - 写真は plan_json に入れず media 表に持つ（計画の保存は plan_json を丸ごと書き換えるため）
#  - どの場所の写真かは place_key で持つ："i-…"＝日程項目の itemId ／ "hotel:0"＝1日目の宿 ／ "day:0"＝1日目の移動中など
#  - どの場所に入れるかの計算は画面側（js/memories.js）。サーバーは撮影日時と場所を読んで渡すだけ
# ============================================================
import hashlib
import os
import tempfile
import threading
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import db, media


# ---------- 写真を守る ----------
def guard(request: Request) -> None:
    """ログイン機能がないので、同じ画面からの操作だけを受け付ける。
    - 外部公開の設定（PLANNER_PUBLIC_URL）があるときは、友人の顔写真が誰でも見られる状態になるため止める
    - 別のサイトのページから localhost を読み書きされるのも断る（有料の動画生成を勝手に動かされないように）"""
    if os.environ.get("PLANNER_PUBLIC_URL") and not os.environ.get("PLANNER_ALLOW_PUBLIC_MEDIA"):
        raise HTTPException(403, "外部公開の設定（PLANNER_PUBLIC_URL）があるため、写真の機能を止めています。ログイン機能がなく、URLを知る人が誰でも写真を見られるためです")
    origin = request.headers.get("origin")
    if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
        raise HTTPException(403, "別のサイトからは使えません")
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "別のサイトからは使えません")


router = APIRouter(dependencies=[Depends(guard)])


def fail(e: media.MediaError, status: int = 400):
    raise HTTPException(status, str(e))


def require_project(con, pid: str):
    row = con.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise HTTPException(404, "旅が見つかりません")
    return row


def media_public(r) -> dict:
    d = dict(r)
    base = f"/api/media/{d['id']}"
    ready = d["status"] == "ready"
    return {
        "id": d["id"], "kind": d["kind"], "status": d["status"], "error": d["error"], "name": d["orig_name"],
        "placeKey": d["place_key"], "sortBy": d["sort_by"], "confirmed": bool(d["confirmed"]),
        "takenAt": d["taken_at"], "lat": d["lat"], "lng": d["lng"], "width": d["width"], "height": d["height"],
        "duration": d["duration"], "caption": d["caption"] or "", "favorite": bool(d["favorite"]), "createdAt": d["created_at"],
        "thumb": f"{base}/thumb.jpg" if ready else None, "display": f"{base}/display.jpg" if ready else None,
        "clip": f"{base}/clip.mp4" if ready and d["kind"] == "video" else None,
    }


def media_of(con, pid: str) -> list:
    # 撮影順。撮影日時の分からないものは後ろへ
    return con.execute("SELECT * FROM media WHERE project_id = ? ORDER BY taken_at IS NULL, taken_at, created_at, rowid", (pid,)).fetchall()


def get_media(con, mid: str):
    row = con.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
    if row is None:
        raise HTTPException(404, "写真が見つかりません")
    return row


# ---------- 一覧 ----------
@router.get("/api/projects/{pid}/memories")
def get_memories(pid: str):
    with db.connect() as con:
        require_project(con, pid)
        notes = con.execute("SELECT place_key, text FROM memory_notes WHERE project_id = ?", (pid,)).fetchall()
        return {"media": [media_public(r) for r in media_of(con, pid)], "notes": {n["place_key"]: n["text"] for n in notes},
                "can": media.capabilities()}


# ---------- 追加 ----------
_video_lock = threading.Lock()  # 動画の変換は1本ずつ（PC が重くなりすぎないように）


async def _receive(request: Request, limit: int) -> tuple:
    """本文をそのまま一時ファイルへ書く。→ (パス, SHA-256)"""
    fd, path = tempfile.mkstemp(prefix="tabiema_")
    size, digest = 0, hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"ファイルが大きすぎます（{limit // 1024 // 1024}MBまで）")
                digest.update(chunk)
                f.write(chunk)
        if size == 0:
            raise HTTPException(400, "ファイルが空です")
        return path, digest.hexdigest()
    except BaseException:
        os.remove(path)
        raise


@router.post("/api/projects/{pid}/media")
async def add_media(pid: str, request: Request, name: str = ""):
    """1ファイルずつ、本文にそのまま載せて受け取る（同じ写真は二重に登録しない）"""
    name = os.path.basename(name.replace("\\", "/"))[:120]
    ext = os.path.splitext(name)[1].lower()
    if ext not in media.PHOTO_EXT | media.VIDEO_EXT:
        raise HTTPException(400, "写真（JPEG・PNG・WebP・HEIC）か動画（MP4・MOV など）を選んでください")
    kind = "video" if ext in media.VIDEO_EXT else "photo"
    if kind == "video" and not media.ffmpeg_path():
        raise HTTPException(503, media.FFMPEG_HELP)
    with db.connect() as con:
        require_project(con, pid)
    path, sha = await _receive(request, media.MAX_VIDEO_BYTES if kind == "video" else media.MAX_PHOTO_BYTES)
    mid = db.new_id("m")
    try:
        with db.connect() as con:
            require_project(con, pid)
            same = con.execute("SELECT * FROM media WHERE project_id = ? AND sha256 = ? AND status != 'error'", (pid, sha)).fetchone()
            if same:
                os.remove(path)
                return dict(media_public(same), duplicate=True)
            con.execute("DELETE FROM media WHERE project_id = ? AND sha256 = ?", (pid, sha))  # 前に失敗したものは入れ直す
            con.execute("INSERT INTO media (id, project_id, kind, status, orig_name, sha256, created_at) VALUES (?, ?, ?, 'processing', ?, ?, ?)",
                        (mid, pid, kind, name, sha, db.now_iso()))
    except HTTPException:
        os.remove(path)
        raise
    if kind == "video":
        threading.Thread(target=_finish, args=(path, pid, mid, kind, name), daemon=True).start()
    else:
        await run_in_threadpool(_finish, path, pid, mid, kind, name)
    with db.connect() as con:
        row = get_media(con, mid)
        if row["status"] == "error":
            con.execute("DELETE FROM media WHERE id = ?", (mid,))
    if row["status"] == "error":  # with の中で投げると、消した行まで元に戻ってしまう
        raise HTTPException(400, row["error"])
    return dict(media_public(row), duplicate=False)


def _finish(path: str, pid: str, mid: str, kind: str, name: str) -> None:
    try:
        if kind == "video":
            with _video_lock:
                info = media.process_video(path, pid, mid, name)
        else:
            info = media.process_photo(path, pid, mid, name)
        fields = dict(status="ready", taken_at=info["takenAt"], lat=info["lat"], lng=info["lng"], width=info["width"],
                      height=info["height"], duration=info.get("duration"))
    except media.MediaError as e:
        fields = dict(status="error", error=str(e))
    except Exception as e:  # noqa: BLE001 - 理由を画面に出し、サーバーは止めない
        fields = dict(status="error", error=f"保存できませんでした（{type(e).__name__}）")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    with db.connect() as con:
        cur = con.execute(f"UPDATE media SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?", (*fields.values(), mid))
        gone = cur.rowcount == 0  # 変換しているあいだに消された
    if gone or fields["status"] == "error":
        media.remove_files(pid, mid)


# ---------- 直す・消す ----------
class MediaPatch(BaseModel):
    placeKey: Optional[str] = None
    caption: Optional[str] = None
    favorite: Optional[bool] = None


class SortItem(BaseModel):
    id: str
    placeKey: Optional[str] = None
    sortBy: Optional[str] = None  # gps | time | day | none | manual
    confirmed: bool = False


class SortIn(BaseModel):
    items: list[SortItem]


@router.patch("/api/media/{mid}")
def patch_media(mid: str, body: MediaPatch):
    with db.connect() as con:
        get_media(con, mid)
        if body.placeKey is not None:
            con.execute("UPDATE media SET place_key = ?, sort_by = 'manual', confirmed = 1 WHERE id = ?", (body.placeKey[:120] or None, mid))
        if body.caption is not None:
            con.execute("UPDATE media SET caption = ? WHERE id = ?", (body.caption.strip()[:200], mid))
        if body.favorite is not None:
            con.execute("UPDATE media SET favorite = ? WHERE id = ?", (int(body.favorite), mid))
        return media_public(get_media(con, mid))


@router.put("/api/projects/{pid}/media/sort")
def sort_media(pid: str, body: SortIn):
    """振り分けをまとめて保存する（自動の候補・まとめて移す・この振り分けで確定）"""
    with db.connect() as con:
        require_project(con, pid)
        for it in body.items:
            con.execute("UPDATE media SET place_key = ?, sort_by = ?, confirmed = ? WHERE id = ? AND project_id = ?",
                        ((it.placeKey or "")[:120] or None, it.sortBy if it.sortBy in ("gps", "time", "day", "none", "manual") else None,
                         int(it.confirmed), it.id, pid))
        return [media_public(r) for r in media_of(con, pid)]


@router.delete("/api/media/{mid}")
def delete_media(mid: str):
    with db.connect() as con:
        row = get_media(con, mid)
        con.execute("DELETE FROM media WHERE id = ?", (mid,))
        con.execute("DELETE FROM ai_cuts WHERE media_id = ?", (mid,))
    media.remove_files(row["project_id"], mid)
    return {"ok": True}


# ---------- ひとこと ----------
class NoteIn(BaseModel):
    placeKey: str
    text: str = ""


@router.put("/api/projects/{pid}/notes")
def put_note(pid: str, body: NoteIn):
    """場所ごとのひとこと。placeKey が "trip" なら旅全体の感想"""
    key, text = body.placeKey[:120], body.text.strip()[:1000]
    if not key:
        raise HTTPException(400, "placeKey は必須です")
    with db.connect() as con:
        require_project(con, pid)
        if text:
            con.execute("INSERT INTO memory_notes (project_id, place_key, text, updated_at) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(project_id, place_key) DO UPDATE SET text = excluded.text, updated_at = excluded.updated_at",
                        (pid, key, text, db.now_iso()))
        else:
            con.execute("DELETE FROM memory_notes WHERE project_id = ? AND place_key = ?", (pid, key))
    return {"placeKey": key, "text": text}


# ---------- 配信 ----------
TYPES = {"thumb.jpg": "image/jpeg", "display.jpg": "image/jpeg", "clip.mp4": "video/mp4"}


@router.get("/api/media/{mid}/{size}")
def serve_media(mid: str, size: str):
    if size not in TYPES:
        raise HTTPException(404, "見つかりません")
    with db.connect() as con:
        row = get_media(con, mid)
    path = media.file_path(row["project_id"], mid, size)
    if not os.path.exists(path):
        raise HTTPException(404, "ファイルが見つかりません")
    # 中身は変わらないので長く覚えてよい。共有の中継サーバーには残させない
    return FileResponse(path, media_type=TYPES[size], headers={"Cache-Control": "private, max-age=31536000, immutable"})


# ---------- 旅の削除 ----------
def delete_project_data(con, pid: str) -> None:
    for t in ("media", "memory_notes", "movie_outlines", "movies", "ai_cuts"):
        con.execute(f"DELETE FROM {t} WHERE project_id = ?", (pid,))
