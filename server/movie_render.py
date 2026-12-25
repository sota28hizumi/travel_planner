# ============================================================
# 思い出の動画の描画（縦 1080x1920・30fps）
#  - 1コマずつ Pillow で描いて ffmpeg に渡す。ffmpeg の文字描画や書体設定に頼らないので、Windows でも同じ絵になる
#  - 見た目は画面とそろえる：和紙の地、駅名標（地名・鉄色の帯・前後の駅）、帯の上を進む朱印「今」、記念スタンプ
#  - 縦の写真は全面に、横の写真は和紙の上に置く（横の写真を縦に切り抜くと、見せたいものが欠けるため）
#  - 写真に足す動きは、ゆっくりした寄りと横移動だけ。写真の中身は変えない
# ============================================================
import functools
import math
import os
import random
import subprocess
import tempfile
from typing import Callable, Optional

from . import media, movie_sound

W, H, FPS = 1080, 1920, 30
FADE = 0.4          # 場面のつなぎ（秒）
SLIDE = 0.55        # 日の変わり目は、列車のように横へ流す
PAPER, CARD, INK, INK2 = (245, 240, 230), (255, 253, 248), (31, 42, 48), (86, 99, 105)
TETSU, SHU, LINE2 = (30, 95, 90), (196, 64, 46), (195, 184, 159)

FONT_HELP = "日本語の書体が見つかりません。server/.env の PLANNER_FONT_MINCHO と PLANNER_FONT_GOTHIC に、書体ファイル（.ttf / .ttc）の場所を書いてください"
_WIN = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
_FONTS = {
    "mincho": [
        os.path.join(_WIN, "yumindb.ttf"), os.path.join(_WIN, "yumin.ttf"), os.path.join(_WIN, "BIZ-UDMinchoM.ttc"), os.path.join(_WIN, "msmincho.ttc"),
        "/System/Library/Fonts/ヒラギノ明朝 ProN.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc", "/usr/share/fonts/opentype/ipafont-mincho/ipamp.ttf",
    ],
    "gothic": [
        os.path.join(_WIN, "YuGothB.ttc"), os.path.join(_WIN, "BIZ-UDGothicB.ttc"), os.path.join(_WIN, "meiryob.ttc"), os.path.join(_WIN, "msgothic.ttc"),
        "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/opentype/ipafont-gothic/ipagp.ttf",
    ],
}
_font_cache: dict = {}


def load_font(kind: str, size: int):
    """kind: mincho / gothic。片方しかない PC では、もう片方で代える"""
    from PIL import ImageFont

    key = (kind, size)
    if key not in _font_cache:
        other = "gothic" if kind == "mincho" else "mincho"
        paths = [os.environ.get(f"PLANNER_FONT_{kind.upper()}")] + _FONTS[kind] + _FONTS[other]
        path = next((p for p in paths if p and os.path.isfile(p)), None)
        if not path:
            raise media.MediaError(FONT_HELP)
        _font_cache[key] = ImageFont.truetype(path, size)
    return _font_cache[key]


# ---------- 小さな道具 ----------
def ease(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return t * t * (3 - 2 * t)


def fit_font(kind: str, text: str, size: int, width: int, least: int = 30):
    while size > least and load_font(kind, size).getlength(text) > width:
        size -= 2
    return load_font(kind, size)


def wrap(text: str, font, width: int, lines: int) -> list:
    """文字の幅で折り返す。句読点や閉じ括弧を行の頭に置かない"""
    text = " ".join(text.split())
    if lines > 1 and font.getlength(text) > width:  # 句読点で2行に分けられるなら、言葉の途中で折らない
        cuts = [(text[:k].rstrip(), text[k:].lstrip()) for k in range(1, len(text)) if text[k - 1] in "、。！？ " and text[k] not in "」』）)"]
        cuts = [c for c in cuts if max(font.getlength(c[0]), font.getlength(c[1])) <= width]
        if cuts:
            return list(min(cuts, key=lambda c: abs(font.getlength(c[0]) - font.getlength(c[1]))))
    out, cur = [], ""
    for ch in text:
        if cur and font.getlength(cur + ch) > width and ch not in "、。，．！？」』）)・…ー":
            out.append(cur)
            cur = ""
        cur += ch
    out.append(cur)
    if len(out) > lines:
        out = out[:lines]
        out[-1] = out[-1][:-1] + "…"
    return [x for x in out if x]


@functools.lru_cache(maxsize=1)  # 下見のたびに描き直さない。使う側は必ず copy() してから描く
def paper_image(w: int, h: int):
    """和紙：生成りの地に、こまかい繊維のむら"""
    from PIL import Image, ImageChops, ImageFilter

    rnd = random.Random(7)
    noise = Image.frombytes("L", (w // 2, h // 2), rnd.randbytes((w // 2) * (h // 2)))
    grain = ImageChops.add(noise.filter(ImageFilter.GaussianBlur(0.7)), noise.filter(ImageFilter.GaussianBlur(5)), 2)
    grain = grain.resize((w, h)).point(lambda v: max(0, min(255, int((v - 128) * 0.5 + 24))))
    return Image.composite(Image.new("RGB", (w, h), (214, 203, 180)), Image.new("RGB", (w, h), PAPER), grain)


def stamp_image(region: str, date: str, size: int):
    """記念スタンプ（朱・背景は透明）。画面の mem-stamp と同じ図案"""
    from PIL import Image, ImageDraw

    s = size * 2  # 2倍で描いて縮め、輪郭をなめらかにする
    k = s / 120
    im = Image.new("RGBA", (s, s), (*SHU, 0))
    d = ImageDraw.Draw(im)
    red = (*SHU, 255)
    for r, w in ((55, 3.5), (48.5, 1.2)):
        d.ellipse((60 * k - r * k, 60 * k - r * k, 60 * k + r * k, 60 * k + r * k), outline=red, width=max(1, round(w * k)))
    d.line((14.5 * k, 77 * k, 105.5 * k, 77 * k), fill=red, width=max(1, round(1.2 * k)))
    d.polygon([(x * k, y * k) for x, y in ((22, 45), (38, 30), (47, 38), (61, 22), (75, 39), (83, 32), (98, 45))], fill=red)
    name = (region or "旅")[:6]
    f = fit_font("mincho", name, round(34 * k), round(74 * k), 12)
    d.text((60 * k, 61 * k), name, font=f, fill=red, anchor="mm", stroke_width=round(3 * k), stroke_fill=(*SHU, 0))
    d.text((60 * k, 61 * k), name, font=f, fill=red, anchor="mm")
    d.text((60 * k, 88 * k), date, font=load_font("gothic", round(12 * k)), fill=red, anchor="mm")
    return im.resize((size, size), Image.Resampling.LANCZOS).rotate(7, resample=Image.Resampling.BICUBIC, expand=True)


# ---------- 場面 ----------
class Clip:
    """動画クリップ（または AI で動かした写真）を、場面の大きさに合わせて1コマずつ読む"""

    def __init__(self, path: str, size: tuple):
        self.size = size
        w, h = size
        self.proc = subprocess.Popen(
            [media.ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-nostdin", "-i", path, "-an",
             "-vf", f"fps={FPS},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **media.popen_flags())
        self.pos, self.last = -1, None

    def frame(self, t: float):
        from PIL import Image

        want, n = int(t * FPS), self.size[0] * self.size[1] * 3
        while self.pos < want:
            buf = self.proc.stdout.read(n)
            if len(buf) < n:  # 終わったら最後のコマで止める
                self.pos = want
                break
            self.last = Image.frombytes("RGB", self.size, buf)
            self.pos += 1
        return self.last or Image.new("RGB", self.size, INK)

    def close(self) -> None:
        self.proc.kill()
        self.proc.stdout.close()
        self.proc.wait()


class Movie:
    def __init__(self, outline: dict, resolve: Callable[[dict], Optional[dict]]):
        """resolve(scene) → { path, kind: photo|video, width, height }。消された写真は None"""
        from PIL import Image, ImageDraw

        self.Image, self.Draw = Image, ImageDraw
        self.o = outline
        self.paper = paper_image(W, H)
        self.scenes = []
        for s in outline["scenes"]:
            src = resolve(s) if s["type"] in ("photo", "title") and s.get("mediaId") else None
            if s["type"] == "photo" and not src:
                continue
            self.scenes.append(dict(s, src=src))
        if not any(s["type"] == "photo" for s in self.scenes):
            raise media.MediaError("動画に使える写真がありません")
        # 帯の上の駅：この動画に出てくる場所だけを、出てくる順に
        self.stops = []
        for s in self.scenes:
            if s["type"] == "photo" and (not self.stops or self.stops[-1] != s.get("place", "")):
                self.stops.append(s.get("place", ""))
        i = -1
        prev = None
        for s in self.scenes:
            if s["type"] != "photo":
                continue
            s["moved"] = i < 0 or s.get("place", "") != prev
            if s["moved"]:
                i += 1
            s["stop"], prev = i, s.get("place", "")
        t = 0.0
        for s in self.scenes:
            s["start"] = t
            t += s["sec"]
        self.length = t
        self.ready: dict = {}

    # 場面の下絵は、使う直前に作って、過ぎたら捨てる（メモリを使いすぎない）
    def prepare(self, i: int) -> dict:
        if i not in self.ready:
            for k in [k for k in self.ready if k < i - 1]:
                self.drop(k)
            s = self.scenes[i]
            self.ready[i] = {"photo": self._prep_photo, "title": self._prep_title, "day": self._prep_day, "end": self._prep_end}[s["type"]](s, i)
        return self.ready[i]

    def drop(self, k: int) -> None:
        r = self.ready.pop(k, None)
        if r and r.get("clip"):
            r["clip"].close()

    def close(self) -> None:
        for k in list(self.ready):
            self.drop(k)

    def draw_scene(self, i: int, t: float):
        r = self.prepare(i)
        return r["draw"](t)

    def frame(self, n: int):
        t = n / FPS
        i = max(k for k, s in enumerate(self.scenes) if s["start"] <= t + 1e-6)
        s = self.scenes[i]
        dt = t - s["start"]
        im = self.draw_scene(i, dt)
        if i == 0:
            return im
        before = self.scenes[i - 1]
        if s["type"] == "day" and dt < SLIDE:
            x = round(W * (1 - ease(dt / SLIDE)))
            out = self.Image.new("RGB", (W, H), CARD)
            out.paste(self.draw_scene(i - 1, before["sec"] + dt), (x - W, 0))
            out.paste(im, (x, 0))
            return out
        if s["type"] != "day" and dt < FADE:
            return self.Image.blend(self.draw_scene(i - 1, before["sec"] + dt), im, ease(dt / FADE))
        return im

    # ---------- 写真の動き ----------
    def _mover(self, s: dict, w: int, h: int, i: int):
        """w×h の窓に写真を敷き、ゆっくり動かす。→ (t→画像, 動画なら Clip)"""
        src = s["src"]
        if src["kind"] == "video":
            clip = Clip(src["path"], (w, h))
            return clip.frame, clip
        zoom = 1.10
        with self.Image.open(src["path"]) as im:
            im = im.convert("RGB")
            k = max(w / im.width, h / im.height) * zoom
            im = im.resize((max(round(im.width * k), w), max(round(im.height * k), h)), self.Image.Resampling.LANCZOS)
        # 寄り・引き・横（余っている向き）を順に変える。余りが大きい写真は、その向きへ流して全体を見せる
        spare_x, spare_y = im.width - w, im.height - h
        mode = i % 3
        total = s["sec"] + FADE + 0.2

        def frame(t: float):
            p = t / total
            if mode == 2 and max(spare_x, spare_y) > 0.12 * w:
                q = 0.12 + 0.76 * ease(p) if i % 2 else 0.88 - 0.76 * ease(p)
                box = (spare_x * (q if spare_x >= spare_y else 0.5), spare_y * (0.5 if spare_x >= spare_y else q))
                return im.resize((w, h), self.Image.Resampling.BILINEAR, box=(*box, box[0] + w, box[1] + h))
            z = p if mode == 0 else 1 - p
            scale = zoom + (1.0 - zoom) * z  # zoom=引いた状態の切り抜き → 1.0=寄った状態
            bw, bh = min(w * scale, im.width), min(h * scale, im.height)
            x, y = (im.width - bw) / 2, (im.height - bh) * 0.46
            return im.resize((w, h), self.Image.Resampling.BILINEAR, box=(x, y, x + bw, y + bh))

        return frame, None

    # ---------- 駅名標 ----------
    def _sign(self, s: dict):
        """帯より上（地名とひとこと）と、帯より下（前後の駅）を描いた板。→ (画像, 帯のy)"""
        cap = wrap(s.get("caption") or "", load_font("mincho", 42), W - 200, 2)
        name_f = fit_font("gothic", s.get("place") or " ", 68, W - 200)
        top = 40 + 84 + (len(cap) * 58 + 10 if cap else 0)
        band = top + 34
        im = self.Image.new("RGBA", (W, band + 92), (0, 0, 0, 0))
        d = self.Draw.Draw(im)
        if s.get("place"):
            d.text((W / 2, 40 + 42), s["place"], font=name_f, fill=INK, anchor="mm")
        for k, line in enumerate(cap):
            d.text((W / 2, 40 + 84 + 10 + 29 + k * 58), line, font=load_font("mincho", 42), fill=INK, anchor="mm")
        d.rectangle((60, band - 9, W - 78, band + 9), fill=TETSU)
        d.polygon([(W - 78, band - 9), (W - 60, band), (W - 78, band + 9)], fill=TETSU)
        small = load_font("gothic", 30)
        k = s["stop"]
        for name, x, anchor in ((self.stops[k - 1] if k > 0 else "", 60, "lm"), (self.stops[k + 1] if k + 1 < len(self.stops) else "", W - 60, "rm")):
            if name:
                f = fit_font("gothic", name, 30, 440, 20)
                d.text((x, band + 56), name, font=f if f.size < 30 else small, fill=INK2, anchor=anchor)
        for j in range(len(self.stops)):
            x = self._stop_x(j)
            d.ellipse((x - 7, band - 7, x + 7, band + 7), fill=CARD)
        return im, band

    def _stop_x(self, j: int) -> float:
        n = len(self.stops)
        return W / 2 if n == 1 else 104 + (W - 104 - 140) * j / (n - 1)

    def _seal(self):
        if "seal" not in self.__dict__:
            im = self.Image.new("RGB", (64, 64), CARD)
            d = self.Draw.Draw(im)
            d.rounded_rectangle((5, 5, 58, 58), 5, fill=SHU)
            d.text((32, 31), "今", font=load_font("mincho", 36), fill=CARD, anchor="mm")
            self.seal = im
        return self.seal

    def _prep_photo(self, s: dict, i: int) -> dict:
        src = s["src"]
        ratio = src["width"] / src["height"]
        sign, band = self._sign(s)
        tall = ratio <= 0.85
        if tall:
            win = (0, 0, W, H)
            plate_h = sign.height + 6
            y0 = 1560 - plate_h  # 下の約2割は、SNS の画面で文字やボタンが重なる
            base = None
        else:
            wh = round(W / min(max(ratio, 1.0), 1.78))
            y0 = 0
            block = wh + sign.height + 20
            py = max(250, (H - block) // 2 - 60)
            win = (0, py, W, wh)
            base = self.paper.copy()
            y0 = py + wh + 20
            d = self.Draw.Draw(base)
            if s.get("dayLabel"):
                d.text((60, py - 54), s["dayLabel"], font=load_font("mincho", 40), fill=INK2, anchor="lm")
            base.paste(sign, (0, y0), sign)
        move, clip = self._mover(s, win[2], win[3], i)
        x1 = self._stop_x(s["stop"])
        x0 = self._stop_x(s["stop"] - 1) if s["moved"] and s["stop"] > 0 else x1
        plate = None
        if tall:
            plate = self.Image.new("RGB", (W, plate_h), CARD)
            plate.paste(sign, (0, 0), sign)

        def draw(t: float):
            pic = move(t)
            if tall:
                out = pic
                out.paste(plate, (0, y0))
            else:
                out = base.copy()
                out.paste(pic, win[:2])
            x = x0 + (x1 - x0) * ease((t - FADE) / 0.7)
            out.paste(self._seal(), (round(x) - 32, y0 + band - 32))
            return out

        return {"draw": draw, "clip": clip}

    def _prep_title(self, s: dict, i: int) -> dict:
        ph = 1120
        base = self.paper.copy()
        d = self.Draw.Draw(base)
        move = clip = None
        if s["src"]:
            move, clip = self._mover(s, W, ph, 0)
        f = fit_font("mincho", self.o["title"], 118, W - 140, 56)
        lines = wrap(self.o["title"], f, W - 140, 2)
        y = ph + 250
        for k, line in enumerate(lines):
            d.text((70, y + k * f.size * 1.25), line, font=f, fill=INK, anchor="lm")
        d.text((72, y + len(lines) * f.size * 1.25 + 8), self.o.get("dates", ""), font=load_font("gothic", 38), fill=INK2, anchor="lm")
        stamp = stamp_image(self.o.get("region", ""), self.o.get("stampDate", ""), 330)

        def draw(t: float):
            out = base.copy()
            if move:
                out.paste(move(t), (0, 0))
            p = (t - 0.45) / 0.22  # 記念スタンプを押す
            if p > 0:
                k = 1 + 0.55 * (1 - ease(p))
                st = stamp if p >= 1 else stamp.resize((round(stamp.width * k), round(stamp.height * k)), self.Image.Resampling.BILINEAR)
                a = st if p >= 1 else self._alpha(st, ease(p))
                cx, cy = W - 250, ph + 20
                pad = self.Image.new("RGBA", st.size, (0, 0, 0, 0))
                dd = self.Draw.Draw(pad)
                r = min(st.size) * 0.462
                c = (st.width / 2, st.height / 2)
                dd.ellipse((c[0] - r, c[1] - r, c[0] + r, c[1] + r), fill=(*CARD, round(238 * ease(p))))
                pad.alpha_composite(a)
                out.paste(pad, (round(cx - st.width / 2), round(cy - st.height / 2)), pad)
            return out

        return {"draw": draw, "clip": clip}

    def _alpha(self, im, a: float):
        out = im.copy()
        out.putalpha(im.getchannel("A").point(lambda v: round(v * a)))
        return out

    def _prep_day(self, s: dict, i: int) -> dict:
        """その日に回った順を、線路が伸びるように描く（地図の画像は使わず、座標の位置関係だけ）"""
        base = self.paper.copy()
        d = self.Draw.Draw(base)
        head, _, date = s["label"].partition("　")
        d.text((80, 300), head, font=load_font("mincho", 128), fill=INK, anchor="lm")
        d.text((84, 404), date, font=load_font("gothic", 42), fill=INK2, anchor="lm")
        pts = [p for p in s.get("points", []) if p.get("lat") is not None and p.get("lng") is not None]
        xy = project(pts, (150, 600, W - 150, 1440))
        labels = place_labels(pts, xy, load_font("gothic", 36))

        def draw(t: float):
            out = base.copy()
            if not xy:
                return out
            dd = self.Draw.Draw(out)
            segs = [math.dist(a, b) for a, b in zip(xy, xy[1:])]
            left = sum(segs) * ease((t - 0.45) / max(0.6, s["sec"] - 1.1))
            reach = [0.0]
            for a, b, ln in zip(xy, xy[1:], segs):
                reach.append(reach[-1] + ln)
                if left <= 0:
                    continue
                q = min(1.0, left / ln) if ln else 1.0
                e = (a[0] + (b[0] - a[0]) * q, a[1] + (b[1] - a[1]) * q)
                dd.line((a, e), fill=TETSU, width=14)
                dd.ellipse((e[0] - 7, e[1] - 7, e[0] + 7, e[1] + 7), fill=TETSU)
                left -= ln
            done = sum(segs) * ease((t - 0.45) / max(0.6, s["sec"] - 1.1))
            for k, (p, (x, y)) in enumerate(zip(pts, xy)):
                if t < 0.3 or done + 1 < reach[k]:
                    continue
                dd.ellipse((x - 25, y - 25, x + 25, y + 25), fill=TETSU)
                dd.text((x, y - 1), str(p.get("order") or k + 1), font=load_font("gothic", 28), fill=CARD, anchor="mm")
                lx, ly, anchor = labels[k]
                dd.text((lx, ly), p["name"], font=load_font("gothic", 36), fill=INK, anchor=anchor, stroke_width=8, stroke_fill=PAPER)
            return out

        return {"draw": draw}

    def _prep_end(self, s: dict, i: int) -> dict:
        base = self.paper.copy()
        d = self.Draw.Draw(base)
        stamp = stamp_image(self.o.get("region", ""), self.o.get("stampDate", ""), 300)
        base.paste(stamp, ((W - stamp.width) // 2, 460), stamp)
        y = 940
        note = wrap(s.get("caption") or "", load_font("mincho", 54), W - 220, 4)
        for k, line in enumerate(note):
            d.text((W / 2, y + k * 88), line, font=load_font("mincho", 54), fill=INK, anchor="mm")
        y += len(note) * 88 + 40
        d.rectangle((W / 2 - 150, y - 7, W / 2 + 150, y + 7), fill=TETSU)
        d.text((W / 2, y + 74), s.get("facts", ""), font=fit_font("gothic", s.get("facts", ""), 40, W - 200), fill=INK2, anchor="mm")
        return {"draw": lambda t: base.copy()}


def project(pts: list, box: tuple) -> list:
    """緯度経度を、縦横の比を保って box に収める"""
    if len(pts) < 2:
        return [((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)] * len(pts)
    k = math.cos(math.radians(sum(p["lat"] for p in pts) / len(pts)))
    xs, ys = [p["lng"] * k for p in pts], [-p["lat"] for p in pts]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    scale = min((box[2] - box[0]) / (w or 1e-9), (box[3] - box[1]) / (h or 1e-9))
    ox = (box[0] + box[2] - (max(xs) + min(xs)) * scale) / 2
    oy = (box[1] + box[3] - (max(ys) + min(ys)) * scale) / 2
    out = [[x * scale + ox, y * scale + oy] for x, y in zip(xs, ys)]
    # 近すぎる駅は、番号が読めるだけ離す
    for _ in range(40):
        for a in range(len(out)):
            for b in range(a):
                dx, dy = out[a][0] - out[b][0], out[a][1] - out[b][1]
                dist = math.hypot(dx, dy)
                if dist < 92:
                    if dist < 1:
                        dx, dy, dist = 0.0, 1.0, 1.0
                    push = (92 - dist) / 2
                    out[a][0] += dx / dist * push
                    out[a][1] += dy / dist * push
                    out[b][0] -= dx / dist * push
                    out[b][1] -= dy / dist * push
    return [(min(max(x, box[0] - 60), box[2] + 60), min(max(y, box[1]), box[3] + 60)) for x, y in out]


def place_labels(pts: list, xy: list, font) -> list:
    """駅名を、線・番号・ほかの駅名と重なりにくい側（右・左・下・上）に置く"""
    boxes, out = [], []
    for p, (x, y) in zip(pts, xy):
        w = font.getlength(p["name"])
        best = None
        cx = min(max(x, 40 + w / 2), W - 40 - w / 2)  # 端の駅の名前は、はみ出さない所まで寄せる
        for cost, (lx, ly, anchor, bx) in enumerate((
            (x + 40, y, "lm", (x + 40, y - 24, x + 40 + w, y + 24)), (x - 40, y, "rm", (x - 40 - w, y - 24, x - 40, y + 24)),
            (cx, y + 56, "mm", (cx - w / 2, y + 32, cx + w / 2, y + 80)), (cx, y - 56, "mm", (cx - w / 2, y - 80, cx + w / 2, y - 32)))):
            bad = cost * 0.4 + 50 * (bx[0] < 30) + 50 * (bx[2] > W - 30)
            bad += sum(12 for b in boxes if bx[0] < b[2] and b[0] < bx[2] and bx[1] < b[3] and b[1] < bx[3])
            bad += sum(8 for q in xy if q != (x, y) and bx[0] - 28 < q[0] < bx[2] + 28 and bx[1] - 28 < q[1] < bx[3] + 28)
            for a, b in zip(xy, xy[1:]):
                bad += 4 * any(bx[0] < a[0] + (b[0] - a[0]) * k / 24 < bx[2] and bx[1] < a[1] + (b[1] - a[1]) * k / 24 < bx[3] for k in range(25))
            if best is None or bad < best[0]:
                best = (bad, (lx, ly, anchor), bx)
        out.append(best[1])
        boxes.append(best[2])
    return out


# ---------- 書き出し ----------
class Cancelled(Exception):
    pass


def render(outline: dict, resolve, out_path: str, progress: Callable[[float], None], cancelled: Callable[[], bool]) -> dict:
    exe = media.ffmpeg_path()
    if not exe:
        raise media.MediaError(media.FFMPEG_HELP)
    media._pillow()
    movie = Movie(outline, resolve)
    total = round(movie.length * FPS)
    tmp = out_path + ".part.mp4"
    with tempfile.TemporaryDirectory(prefix="tabiema_") as work, open(os.path.join(work, "log.txt"), "wb+") as log:
        args = [exe, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-"]
        if outline.get("sound") == "musicbox":
            wav = os.path.join(work, "music.wav")
            movie_sound.write_music(wav, movie.length)
            args += ["-i", wav, "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-shortest"]
        args += ["-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart", tmp]
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log, **media.popen_flags())
        try:
            for n in range(total):
                if n % 10 == 0:
                    if cancelled():
                        raise Cancelled()
                    progress(n / total)
                proc.stdin.write(movie.frame(n).tobytes())
            proc.stdin.close()
            code = proc.wait(timeout=300)
        except (BrokenPipeError, OSError):
            proc.kill()
            code = proc.wait() or 1
        except BaseException:
            proc.kill()
            proc.wait()
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        finally:
            movie.close()
        if code != 0:
            log.seek(0)
            why = log.read().decode("utf-8", "replace").strip().splitlines()
            if os.path.exists(tmp):
                os.remove(tmp)
            raise media.MediaError("動画を書き出せませんでした" + (f"（{why[-1][:120]}）" if why else ""))
    os.replace(tmp, out_path)
    return {"duration": round(movie.length, 2), "bytes": os.path.getsize(out_path)}
