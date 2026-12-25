# ============================================================
# 写真を AI で動かす（任意・有料）。外部サービス Runway の画像→動画 API を使う
#  - 既定では動かない。server/.env に PLANNER_I2V=on と RUNWAYML_API_SECRET の両方があるときだけ有効
#  - 1回ごとに料金の見積もりを画面に出し、承認された金額と一致したときだけ送る
#  - 選んだ写真1枚が Runway に送られる。顔や景色が実物と変わることがある
#  仕様: https://docs.dev.runwayml.com/api （X-Runway-Version 2024-11-06、2026-12-25 に確認）
#  料金: https://docs.dev.runwayml.com/guides/pricing/ （gen4_turbo は1秒5クレジット、1クレジット $0.01）
#  ※ 本物のキーでは試していない（お金がかかるため）。通信は tests/test_movie.py で偽のサーバーを相手に確かめている
# ============================================================
import base64
import io
import json
import os
import re
import urllib.error
import urllib.request

from . import media

BASE = "https://api.dev.runwayml.com"
VERSION = "2024-11-06"
MODEL = "gen4_turbo"
CREDITS_PER_SEC = 5
USD_PER_CREDIT = 0.01
SECONDS = (5, 10)
RATIOS = {"720:1280": 720 / 1280, "832:1104": 832 / 1104, "960:960": 1.0, "1104:832": 1104 / 832, "1280:720": 1280 / 720}
MOTIONS = {
    "still": ("風や水だけ動かす", "Locked-off camera. Only gentle natural movement: leaves, water, steam, clouds and light."),
    "push": ("ゆっくり近づく", "Very slow, smooth push-in. Gentle natural movement of leaves, water and light."),
    "pan": ("ゆっくり横へ", "Very slow, smooth sideways drift of the camera. Gentle natural movement of leaves, water and light."),
}
KEEP = " Keep every person, face, building and sign exactly as in the photo. No new objects or people. Realistic travel footage."


def settings() -> dict:
    """画面に渡す設定。キーそのものは決して返さない"""
    on = os.environ.get("PLANNER_I2V", "").lower() in ("1", "on", "true", "yes")
    key = bool(os.environ.get("RUNWAYML_API_SECRET"))
    return {
        "enabled": on and key, "switchedOn": on, "hasKey": key, "service": "Runway", "model": MODEL, "seconds": list(SECONDS), "maxUsd": max_usd(),
        "motions": [{"id": k, "label": v[0]} for k, v in MOTIONS.items()], "prices": {str(s): price(s) for s in SECONDS},
    }


def max_usd() -> float:
    """1回あたりの上限（ドル）"""
    try:
        return float(os.environ.get("PLANNER_I2V_MAX_USD") or 1.0)
    except ValueError:
        return 1.0


def price(seconds: int) -> float:
    return round(seconds * CREDITS_PER_SEC * USD_PER_CREDIT, 2)


def ratio_for(width: int, height: int) -> str:
    r = (width or 1) / (height or 1)
    return min(RATIOS, key=lambda k: abs(RATIOS[k] - r))


def _call(method: str, path: str, body=None) -> dict:
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Authorization", "Bearer " + os.environ.get("RUNWAYML_API_SECRET", ""))
    req.add_header("X-Runway-Version", VERSION)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        why = {401: "APIキーが正しくありません", 402: "Runway のクレジットが足りません", 429: "Runway が混み合っているか、1日の上限に達しました"}.get(e.code)
        if not why:
            try:
                why = str(json.loads(e.read()).get("error", ""))[:160]
            except Exception:  # noqa: BLE001
                why = ""
        raise media.MediaError(f"Runway に断られました（{e.code}{'：' + why if why else ''}）")
    except (urllib.error.URLError, TimeoutError, OSError):
        raise media.MediaError("Runway に接続できませんでした" + ("。返事の前に切れたときは、料金がかかっていることがあります。Runway の管理画面で確かめてください" if method == "POST" else ""))


def start(photo: str, width: int, height: int, seconds: int, motion: str) -> str:
    """生成を頼む。ここで料金が発生する。→ タスクID"""
    Image = media._pillow()
    with Image.open(photo) as im:
        im = im.convert("RGB")
        im.thumbnail((1536, 1536))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)  # データURIは 5MB まで。この大きさなら十分に収まる
    r = _call("POST", "/v1/image_to_video", {
        "model": MODEL, "promptImage": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode(),
        "promptText": MOTIONS.get(motion, MOTIONS["still"])[1] + KEEP, "ratio": ratio_for(width, height), "duration": seconds,
    })
    if not re.fullmatch(r"[A-Za-z0-9-]{8,64}", str(r.get("id") or "")):
        raise media.MediaError("Runway からの返事を読めませんでした。Runway の管理画面で、利用が記録されていないか確かめてください")
    return r["id"]


def check(task: str) -> dict:
    """→ { state: running|done|failed, url, why, progress }"""
    r = _call("GET", f"/v1/tasks/{task}")
    s = r.get("status")
    if s == "SUCCEEDED" and r.get("output"):
        return {"state": "done", "url": r["output"][0]}
    if s in ("FAILED", "CANCELLED", "SUCCEEDED"):
        return {"state": "failed", "why": str(r.get("failure") or "結果がありませんでした")[:160]}
    return {"state": "running", "progress": r.get("progress") or 0}


def fetch(url: str, dest: str, limit: int = 300 * 1024 * 1024) -> None:
    """できた動画を手元に取り込む（URL は1〜2日で使えなくなる）"""
    if not url.startswith("https://"):
        raise media.MediaError("動画の受け取り先が正しくありません")
    tmp = dest + ".part"
    try:
        with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
            size = 0
            while chunk := r.read(1 << 20):
                size += len(chunk)
                if size > limit:
                    raise media.MediaError("できた動画が大きすぎます")
                f.write(chunk)
        done = media.run_ffmpeg(["-y", "-i", tmp, "-an", "-map_metadata", "-1", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", dest])
        if done.returncode != 0:
            raise media.MediaError("できた動画を読めませんでした")
    except (urllib.error.URLError, TimeoutError, OSError):
        raise media.MediaError("できた動画を受け取れませんでした")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
