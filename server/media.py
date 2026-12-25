# ============================================================
# 写真・動画ファイルの下ごしらえ（保存先・EXIF・縮小・ffmpeg の呼び出し）
#  - 元のファイルは残さず、表示用（長辺2048px）とサムネイル（長辺640px）の控えだけを作る
#  - 控えには EXIF を書き込まない。撮影場所（GPS）は振り分けのために DB にだけ残す
#  - Pillow・pillow-heif・ffmpeg が入っていなくてもサーバーは起動する。使うときに MediaError で理由を返す
# ============================================================
import io
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from typing import Optional

from . import db

JST = timezone(timedelta(hours=9))
DISPLAY_PX = 2048
THUMB_PX = 640
MAX_PIXELS = 120_000_000        # これより大きい画像は開かない（メモリを使い切るのを防ぐ）
MAX_PHOTO_BYTES = 80 * 1024 * 1024
MAX_VIDEO_BYTES = 600 * 1024 * 1024
MAX_CLIP_SEC = 60               # 動画は先頭60秒まで
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".avi", ".mts", ".3gp"}

PIP = r"..\.venv\Scripts\python.exe -m pip install -r server\requirements.txt"
FFMPEG_HELP = f"動画の処理に必要な ffmpeg が見つかりません。travel_planner フォルダで「{PIP}」を実行し、サーバーを起動し直してください"


class MediaError(Exception):
    """画面にそのまま出せる日本語の理由を持つエラー"""


# ---------- 保存先 ----------
def media_root() -> str:
    """写真と動画の置き場所。DB と同じ data/ の下（.gitignore 済み）"""
    return os.environ.get("PLANNER_MEDIA_DIR") or os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), "media")


def project_dir(pid: str) -> str:
    # ID は自分で発行した英数字だけ。それ以外が来たらパスに使わない
    if not re.fullmatch(r"[A-Za-z0-9_-]+", pid or ""):
        raise MediaError("旅のIDが不正です")
    return os.path.join(media_root(), pid)


def file_path(pid: str, mid: str, kind: str) -> str:
    """kind: display.jpg / thumb.jpg / clip.mp4 / ai.mp4 / movie.mp4"""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", mid or ""):
        raise MediaError("写真のIDが不正です")
    return os.path.join(project_dir(pid), f"{mid}_{kind}")


def remove_files(pid: str, mid: str) -> None:
    folder = project_dir(pid)
    if not os.path.isdir(folder):
        return
    for name in os.listdir(folder):
        if name.startswith(mid + "_"):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass  # Windows で再生中のファイルは消せないことがある。DB からは消えている


def remove_project(pid: str) -> None:
    shutil.rmtree(project_dir(pid), ignore_errors=True)


# ---------- 使えるもの ----------
def _pillow():
    try:
        import PIL.Image as Image

        Image.MAX_IMAGE_PIXELS = MAX_PIXELS
        return Image
    except ImportError:
        raise MediaError(f"写真の処理に必要な Pillow が入っていません。travel_planner フォルダで「{PIP}」を実行し、サーバーを起動し直してください")


def _register_heif() -> bool:
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
        return True
    except ImportError:
        return False


def ffmpeg_path() -> Optional[str]:
    """PLANNER_FFMPEG → pip で入る同梱版（imageio-ffmpeg）→ 自分で入れた ffmpeg（PATH）の順に探す"""
    env = os.environ.get("PLANNER_FFMPEG")
    if env:
        return env if os.path.isfile(env) else None
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - 未導入・同梱なし・壊れた導入は、どれも「使えない」で同じ
        return shutil.which("ffmpeg")


def capabilities() -> dict:
    try:
        _pillow()
        photos = True
    except MediaError:
        photos = False
    return {"photos": photos, "heic": photos and _register_heif(), "ffmpeg": ffmpeg_path() is not None}


def run_ffmpeg(args: list, timeout: int = 600) -> subprocess.CompletedProcess:
    exe = ffmpeg_path()
    if not exe:
        raise MediaError(FFMPEG_HELP)
    try:
        return subprocess.run([exe, "-hide_banner", "-nostdin", *args], capture_output=True, timeout=timeout, **popen_flags())
    except subprocess.TimeoutExpired:
        raise MediaError("動画の処理に時間がかかりすぎたため中止しました")
    except OSError as e:
        raise MediaError(f"ffmpeg を起動できませんでした（{type(e).__name__}）")


def popen_flags() -> dict:
    # Windows で黒いコンソール窓が一瞬出るのを防ぐ
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


# ---------- 撮影日時・場所 ----------
# 時刻はすべて日本時間の "YYYY-MM-DDTHH:MM:SS"（時差の表記なし）でそろえる
def _fmt(dt: datetime) -> str:
    return dt.replace(tzinfo=None, microsecond=0).isoformat()


def parse_exif_time(text, offset=None) -> Optional[str]:
    """EXIF の "2026:10:10 09:30:00"。海外設定のカメラは、時差があれば日本時間に直す"""
    m = re.match(r"\s*(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})", str(text or ""))
    if not m:
        return None
    try:
        dt = datetime(*map(int, m.groups()))
    except ValueError:
        return None
    o = re.match(r"\s*([+-])(\d{2}):?(\d{2})", str(offset or ""))
    if o:
        delta = timedelta(hours=int(o.group(2)), minutes=int(o.group(3)))
        dt = dt.replace(tzinfo=timezone(delta if o.group(1) == "+" else -delta)).astimezone(JST)
    return _fmt(dt)


def time_from_name(name: str) -> Optional[str]:
    """EXIF がないときの手がかり：IMG_20261010_093000.jpg のような名前（Pixel の PXL_ は世界標準時）"""
    m = re.search(r"(?<!\d)(20\d{2})(\d{2})(\d{2})[_-](\d{2})(\d{2})(\d{2})", name or "")
    if not m:
        return None
    try:
        dt = datetime(*map(int, m.groups()))
    except ValueError:
        return None
    if (name or "").upper().startswith("PXL_"):
        dt = dt.replace(tzinfo=timezone.utc).astimezone(JST)
    return _fmt(dt)


def _degrees(v, ref) -> Optional[float]:
    try:
        d, m, s = (float(x) for x in v)
        x = d + m / 60 + s / 3600
        return -x if str(ref).upper().startswith(("S", "W")) else x
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _valid_point(lat, lng) -> bool:
    # 測位できなかった機種は 0,0 を書き込むことがある
    return lat is not None and lng is not None and abs(lat) <= 90 and abs(lng) <= 180 and (abs(lat) > 0.01 or abs(lng) > 0.01)


def read_exif(im) -> dict:
    out = {"takenAt": None, "lat": None, "lng": None}
    try:
        exif = im.getexif()
        sub = exif.get_ifd(0x8769)
        out["takenAt"] = parse_exif_time(sub.get(0x9003), sub.get(0x9011)) or parse_exif_time(sub.get(0x9004), sub.get(0x9012)) \
            or parse_exif_time(exif.get(0x0132), sub.get(0x9010))
        gps = exif.get_ifd(0x8825)
        lat, lng = _degrees(gps.get(2), gps.get(1)), _degrees(gps.get(4), gps.get(3))
        if _valid_point(lat, lng):
            out["lat"], out["lng"] = round(lat, 6), round(lng, 6)
    except Exception:  # noqa: BLE001 - 壊れた EXIF は「情報なし」として扱う
        pass
    return out


# ---------- 写真 ----------
def _to_srgb(im):
    """iPhone の Display P3 などを sRGB に直す（色の情報を消すと、くすんで見えるため）"""
    icc = im.info.get("icc_profile")
    if icc:
        try:
            from PIL import ImageCms

            return ImageCms.profileToProfile(im, ImageCms.ImageCmsProfile(io.BytesIO(icc)), ImageCms.createProfile("sRGB"), outputMode="RGB")
        except Exception:  # noqa: BLE001 - 直せない色空間はそのまま使う
            pass
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        base = im.copy()
        base.paste((255, 253, 248, 255), (0, 0, *im.size))
        base.alpha_composite(im)
        return base.convert("RGB")
    return im.convert("RGB")


def process_photo(src: str, pid: str, mid: str, name: str = "") -> dict:
    """表示用とサムネイルを作り、撮影情報を返す"""
    Image = _pillow()
    from PIL import ImageOps

    heif = _register_heif()
    try:
        with Image.open(src) as im:
            if im.width * im.height > MAX_PIXELS:
                raise MediaError("画像が大きすぎます（1億2000万画素まで）")
            info = read_exif(im)
            im.draft("RGB", (DISPLAY_PX, DISPLAY_PX))  # JPEG は読み込みの時点で縮めて速くする
            im = ImageOps.exif_transpose(im)
            im = _to_srgb(im)
    except MediaError:
        raise
    except Exception as e:  # noqa: BLE001
        if os.path.splitext(name)[1].lower() in (".heic", ".heif") and not heif:
            raise MediaError(f"iPhone の写真（HEIC）を読むには pillow-heif が必要です。「{PIP}」を実行してください")
        raise MediaError(f"画像として読めませんでした（{type(e).__name__}）")
    os.makedirs(project_dir(pid), exist_ok=True)
    disp = im.copy()
    disp.thumbnail((DISPLAY_PX, DISPLAY_PX), Image.Resampling.LANCZOS)
    disp.save(file_path(pid, mid, "display.jpg"), "JPEG", quality=88, optimize=True, progressive=True)
    im.thumbnail((THUMB_PX, THUMB_PX), Image.Resampling.LANCZOS)
    im.save(file_path(pid, mid, "thumb.jpg"), "JPEG", quality=82, optimize=True, progressive=True)
    info["takenAt"] = info["takenAt"] or time_from_name(name)
    info.update(width=disp.width, height=disp.height)
    return info


# ---------- 動画クリップ ----------
def parse_probe(text: str) -> dict:
    """ffmpeg -i が標準エラーに出す説明から、長さ・撮影日時・場所を読む（ffprobe は同梱版に入っていない）"""
    out = {"takenAt": None, "lat": None, "lng": None, "duration": None, "video": bool(re.search(r"Stream #.*Video:", text))}
    m = re.search(r"Duration: (\d+):(\d{2}):(\d{2}(?:\.\d+)?)", text)
    if m:
        out["duration"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = re.search(r"com\.apple\.quicktime\.creationdate\s*:\s*(\S+?)([+-]\d{2}:?\d{2})?\s*$", text, re.M)
    if m:
        out["takenAt"] = parse_exif_time(m.group(1), m.group(2))
    if not out["takenAt"]:
        m = re.search(r"creation_time\s*:\s*(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", text)
        if m and not m.group(1).startswith(("1904", "1970")):
            out["takenAt"] = parse_exif_time(m.group(1), "+00:00")  # 動画の撮影日時は世界標準時で入る
    m = re.search(r"location(?:\.ISO6709|-eng)?\s*:\s*([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", text)
    if m and _valid_point(float(m.group(1)), float(m.group(2))):
        out["lat"], out["lng"] = round(float(m.group(1)), 6), round(float(m.group(2)), 6)
    return out


def probe(src: str) -> dict:
    return parse_probe(run_ffmpeg(["-i", src], timeout=60).stderr.decode("utf-8", "replace"))


def process_video(src: str, pid: str, mid: str, name: str = "") -> dict:
    """先頭60秒を720pのMP4にし、表紙の画像を作る。撮影情報（メタデータ）は控えから消す"""
    Image = _pillow()
    info = probe(src)
    if not info.pop("video"):
        raise MediaError("動画として読めませんでした")
    os.makedirs(project_dir(pid), exist_ok=True)
    clip = file_path(pid, mid, "clip.mp4")
    scale = "scale='if(gt(iw,ih),-2,min(720,iw))':'if(gt(iw,ih),min(720,ih),-2)',setsar=1"
    r = run_ffmpeg(["-y", "-i", src, "-t", str(MAX_CLIP_SEC), "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1",
                    "-vf", scale + ",format=yuv420p", "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                    "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart", clip], timeout=1200)
    if r.returncode != 0 or not os.path.exists(clip):
        raise MediaError("動画を変換できませんでした（対応していない形式の可能性があります）")
    info["duration"] = min(info["duration"] or MAX_CLIP_SEC, MAX_CLIP_SEC)
    poster = file_path(pid, mid, "poster.png")
    run_ffmpeg(["-y", "-ss", f"{min(1.0, info['duration'] / 2):.2f}", "-i", clip, "-frames:v", "1", poster], timeout=60)
    try:
        with Image.open(poster) as im:
            im = im.convert("RGB")
            info.update(width=im.width, height=im.height)
            im.save(file_path(pid, mid, "display.jpg"), "JPEG", quality=88)
            im.thumbnail((THUMB_PX, THUMB_PX))
            im.save(file_path(pid, mid, "thumb.jpg"), "JPEG", quality=82)
    except OSError:
        raise MediaError("動画の表紙を作れませんでした")
    finally:
        if os.path.exists(poster):
            os.remove(poster)
    info["takenAt"] = info["takenAt"] or time_from_name(name)
    return info
