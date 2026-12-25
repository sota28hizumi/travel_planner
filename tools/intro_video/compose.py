# 録画・音声・字幕を1本の動画にまとめる
#   python tools\intro_video\compose.py <作業フォルダ> <出力フォルダ>
# 場面ごとに並行して書き出し、最後に音と合わせてつなぐ
import array
import base64
import json
import os
import subprocess
import sys
import time
import wave

import cv2
import imageio_ffmpeg
import numpy as np
from playwright.sync_api import sync_playwright

from script import URL, timetable
from stage import ROOT

FF = imageio_ffmpeg.get_ffmpeg_exe()
FPS, W, H = 30, 1920, 1080
SUB_Y = 960  # 字幕の帯の上端
WIN = (192, 78, 1536, 864)       # PC 画面の枠（x, y, 幅, 高さ）
PHONE_BOX = (1180, 78, 432, 864)  # スマホの枠
PHONES = {"wish", "vote", "trip"}
STOPS = ["希望を集める", "みんなで決める", "旅をする", "思い出を残す"]
STOP_OF = {"home": 0, "invite": 0, "wish": 0, "proposals": 1, "vote": 1, "adopt": 1, "plan": 1, "trip": 2, "memories": 3, "movie": 3, "history": 3}
# スマホの場面の左に置く言葉
WORDS = {
    "wish": ("仲間の希望を、<br>絵馬に一枚。", "リンクを開くだけ。アカウントもアプリも要りません。"),
    "vote": ("「これがいい」を、<br>朱印でひとつ。", "1つの端末で1票。あとから変えられます。"),
    "trip": ("旅先で見るのは、<br>いまと、つぎ。", "済んだ予定は1行に畳まれ、経路は1タップで開きます。"),
}

work = sys.argv[1]
TIMES = timetable(work)

CSS = """
@import url('https://fonts.googleapis.com/css2?family=Shippori+Mincho+B1:wght@600;700&family=IBM+Plex+Sans+JP:wght@500;600&display=swap');
*{box-sizing:border-box;margin:0} body{width:1920px;height:1080px;position:relative;overflow:hidden;color:#1f2a30;font-family:'IBM Plex Sans JP';font-weight:500}
.paper{background:radial-gradient(circle at 88% 8%,#d9e3dc 0,transparent 34%),radial-gradient(circle at 6% 92%,#f3e3cb 0,transparent 36%),radial-gradient(#d8cfba 1.6px,transparent 1.7px) 0 0/28px 28px,#f5f0e6}
h1,h2{font-family:'Shippori Mincho B1';font-weight:700;letter-spacing:.03em}
.line{position:absolute;top:18px;left:0;right:0;display:flex;justify-content:center;gap:0;font-size:22px}
.line div{position:relative;width:300px;text-align:center;color:#6d777b;padding-top:1px}
.line div::before{content:"";position:absolute;left:0;right:0;top:42px;height:5px;background:#9fc9c0}
.line div:first-child::before{left:50%}.line div:last-child::before{right:50%}
.line div.on{color:#1f2a30;font-weight:600}
.line i{position:absolute;left:50%;top:36px;width:17px;height:17px;margin-left:-8px;border-radius:50%;background:#f5f0e6;border:4px solid #1e5f5a}
.line .on i{background:#c4402e;border-color:#c4402e;border-radius:3px}
.box{position:absolute;box-shadow:0 0 0 2px #cfc5ae,0 18px 50px rgba(60,45,20,.24)}
.words{position:absolute;left:230px;top:350px;width:840px}.words h2{font-size:78px;line-height:1.38}.words p{margin-top:34px;font-size:30px;color:#566369}
.sub{position:absolute;left:0;right:0;bottom:34px;text-align:center;font-size:36px;font-weight:600;line-height:1.4;letter-spacing:.02em}
"""


def png(page, body, cls="", clear=False):
    page.set_content(f'<html><style>{CSS}</style><body class="{cls}">{body}</body></html>', wait_until="load")
    page.evaluate("document.fonts.ready.then(() => 1)")  # 書体の読み込みを待つ
    raw = page.screenshot(omit_background=clear)
    return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)


def icon():
    with open(os.path.join(ROOT, "assets", "icon-512.png"), "rb") as f:
        return "data:image/png;base64," + base64.b64encode(f.read()).decode()


def draw_plates():
    """背景・字幕・表紙・結びを、先に絵にしておく"""
    out = os.path.join(work, "plates")
    os.makedirs(out, exist_ok=True)
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(viewport={"width": W, "height": H})
        for s in TIMES:
            n = s["name"]
            if n == "title":
                body = f'<div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;padding-bottom:90px"><img src="{icon()}" width="210" style="border-radius:44px"><h1 style="font-size:150px;margin-top:26px">たびえま</h1><p style="font-size:42px;margin-top:14px;color:#1e5f5a">みんなの願いを、旅のしおりに</p></div>'
            elif n == "end":
                body = (f'<div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;padding-bottom:130px"><img src="{icon()}" width="150" style="border-radius:32px">'
                        f'<h1 style="font-size:92px;margin-top:26px">集めて、決めて、出かけて、残す。</h1><p style="font-size:38px;margin-top:34px;padding:14px 38px;background:#1e5f5a;color:#fffdf8;border-radius:8px">{URL}</p>'
                        '<p style="font-size:22px;margin-top:46px;color:#566369;line-height:1.8;text-align:center">画面はデモデータです。旅程案は API キーなしの簡易生成、写真は自作のイラストを使っています。<br>音声 AivisSpeech：まお　／　地図 © OpenStreetMap contributors　／　天気 Open-Meteo.com</p></div>')
            else:
                x, y, w, h = PHONE_BOX if n in PHONES else WIN
                r = 34 if n in PHONES else 14
                body = '<div class="line">' + "".join(f'<div class="{"on" if i == STOP_OF[n] else ""}">{t}<i></i></div>' for i, t in enumerate(STOPS)) + "</div>"
                body += f'<div class="box" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;border-radius:{r}px"></div>'
                if n in PHONES:
                    body += f'<div class="words"><h2>{WORDS[n][0]}</h2><p>{WORDS[n][1]}</p></div>'
            cv2.imwrite(os.path.join(out, n + ".png"), png(p, body, "paper")[:, :, :3])
            for c in s["cues"]:
                cv2.imwrite(os.path.join(out, f"sub{c['i']:02}.png"), png(p, f'<div class="sub">{c["text"]}</div>', clear=True))
        b.close()


def round_mask(w, h, r):
    m = np.zeros((h * 4, w * 4), np.uint8)
    r *= 4
    cv2.rectangle(m, (r, 0), (w * 4 - r, h * 4), 255, -1)
    cv2.rectangle(m, (0, r), (w * 4, h * 4 - r), 255, -1)
    for cx in (r, w * 4 - r - 1):
        for cy in (r, h * 4 - r - 1):
            cv2.circle(m, (cx, cy), r, 255, -1)
    return (cv2.resize(m, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32) / 255)[:, :, None]


def ease(k):
    k = min(1, max(0, k))
    return k * k * (3 - 2 * k)


def camera(cams, t):
    """寄りの動き：指示の時刻から 0.8 秒で次の構図へ"""
    z, x, y = 1.0, 0.5, 0.5
    for at, z1, x1, y1 in cams:
        k = ease((t - at) / 0.8)
        z, x, y = z + (z1 - z) * k, x + (x1 - x) * k, y + (y1 - y) * k
    return z, x, y


def paste(dst, img, box, mask):
    x, y, w, h = box
    a = dst[y:y + h, x:x + w]
    if mask.max() < 1:  # 全体が半透明（現れる途中）
        a[:] = (img * mask + a * (1 - mask)).astype(np.uint8)
        return
    r = 40  # 角の丸みのところだけ混ぜ、あとはそのまま写す
    keep = [(ys, xs, (img[ys, xs] * mask[ys, xs] + a[ys, xs] * (1 - mask[ys, xs])).astype(np.uint8)) for ys in (slice(0, r), slice(h - r, h)) for xs in (slice(0, r), slice(w - r, w))]
    a[:] = img
    for ys, xs, c in keep:
        a[ys, xs] = c


def render(name):
    s = next(x for x in TIMES if x["name"] == name)
    plates = os.path.join(work, "plates")
    base = cv2.imread(os.path.join(plates, name + ".png"))
    subs = [(c, cv2.imread(os.path.join(plates, f"sub{c['i']:02}.png"), cv2.IMREAD_UNCHANGED)[SUB_Y:]) for c in s["cues"]]
    subs = [(c, im[:, :, :3].astype(np.float32), im[:, :, 3:].astype(np.float32) / 255) for c, im in subs]
    live = name not in ("title", "end")
    if live:
        d = os.path.join(work, "shots", name)
        info = json.load(open(os.path.join(d, "times.json")))
        box = PHONE_BOX if name in PHONES else WIN
        mask = round_mask(box[2], box[3], 34 if name in PHONES else 14)
        idx, shot = -1, None
    clip = None
    if name == "movie":  # 右下に、アプリが書き出した動画そのものを再生する
        clip = cv2.VideoCapture(os.path.join(work, "trip_movie.mp4"))
        clip_fps = clip.get(cv2.CAP_PROP_FPS)
        cbox = (1330, 118, 441, 784)
        cmask = round_mask(cbox[2], cbox[3], 22)
        cpos, cimg = -1, None
    n = round(s["sec"] * FPS)
    out = os.path.join(work, "parts", name + ".mp4")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    ff = subprocess.Popen([FF, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                           "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p",
                           "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-threads", "4", out], stdin=subprocess.PIPE)
    last_key, last = None, None
    band_key, band = None, None
    for f in range(n):
        t = f / FPS
        key = [f if t < 0.4 or t > s["sec"] - 0.3 else 0]
        if live:
            j = max([k for k, x in enumerate(info["times"]) if x <= t] or [0])
            cam = camera(info["cams"], t)
            key += [j, cam]
        show = next(((c, a, b, min(1, (t - c["at"] + 0.2) / 0.2, (c["at"] + c["sec"] + 0.3 - t) / 0.2)) for c, a, b in subs if c["at"] - 0.2 < t < c["at"] + c["sec"] + 0.3), None)
        key.append((show[0]["i"], round(show[3], 3)) if show else None)
        if clip:
            key.append(f)
        if key == last_key:  # 前のコマと同じなら描き直さない
            ff.stdin.write(last)
            continue
        im = base.copy()
        if live:
            if j != idx:
                idx, shot = j, cv2.imread(os.path.join(d, f"{j:05}.jpg"))
            sh, sw = shot.shape[:2]
            z, cx, cy = cam
            vw, vh = sw / z, sh / z
            x0, y0 = min(max(cx * sw - vw / 2, 0), sw - vw), min(max(cy * sh - vh / 2, 0), sh - vh)
            if z > 1.001:
                m = np.float32([[box[2] / vw, 0, -x0 * box[2] / vw], [0, box[3] / vh, -y0 * box[3] / vh]])
                view = cv2.warpAffine(shot, m, (box[2], box[3]), flags=cv2.INTER_CUBIC)
            else:
                view = cv2.resize(shot, (box[2], box[3]), interpolation=cv2.INTER_AREA)
            paste(im, view, box, mask)
        if clip and t > 0.9:
            want = int((t - 0.9 + 2.0) * clip_fps)  # 表紙の途中から見せる
            while cpos < want:
                ok, fr = clip.read()
                if not ok:
                    break
                cpos, cimg = cpos + 1, fr
            k = ease((t - 0.9) / 0.5)
            x, y, w, h = cbox
            y2 = y + round((1 - k) * 40)
            cv2.rectangle(im, (x - 6, y2 - 6), (x + w + 5, y2 + h + 5), (248, 253, 255), -1) if k > 0.98 else None
            paste(im, cv2.resize(cimg, (w, h), interpolation=cv2.INTER_AREA), (x, y2, w, h), cmask * k)
        if show:
            _, a, b, o = show
            if (show[0]["i"], o) != band_key:
                al = b * max(0, o)
                band_key, band = (show[0]["i"], o), (a * al + base[SUB_Y:] * (1 - al)).astype(np.uint8)
            im[SUB_Y:] = band
        fade = min(1, t / 0.3 if name != "title" else 1, (s["sec"] - t) / 0.25 if name != "end" else (s["sec"] - t) / 0.8)
        if fade < 1:  # 場面の変わり目は紙の色を通す
            im = cv2.addWeighted(im, max(0, fade), np.full_like(im, (230, 240, 245)), 1 - max(0, fade), 0)
        last_key, last = key, im.tobytes()
        ff.stdin.write(last)
    ff.stdin.close()
    if ff.wait():
        raise RuntimeError(name)
    print(f"{name}: {n}コマ")


def sound():
    """ナレーション＋アプリのオルゴール（自作の合成音）を小さく敷く"""
    sys.path.insert(0, ROOT)
    from server.movie_sound import write_music
    total = TIMES[-1]["start"] + TIMES[-1]["sec"]
    music = os.path.join(work, "music.wav")
    write_music(music, total)
    rate = 44100
    mix = np.zeros(int(total * rate) + rate, np.float32)
    for s in TIMES:
        for c in s["cues"]:
            with wave.open(os.path.join(work, "voice", f"{c['i']:02}.wav")) as w:
                v = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32)
            at = int((s["start"] + c["at"]) * rate)
            mix[at:at + len(v)] += v
    voice = os.path.join(work, "voice.wav")
    with wave.open(voice, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(array.array("h", np.clip(mix[:int(total * rate)], -32768, 32767).astype(np.int16).tolist()).tobytes())
    return voice, music


def srt(path):
    f = lambda t: f"{int(t // 3600):02}:{int(t // 60 % 60):02}:{int(t % 60):02},{int(t * 1000 % 1000):03}"  # noqa: E731
    with open(path, "w", encoding="utf-8") as fh:
        for k, (s, c) in enumerate(((s, c) for s in TIMES for c in s["cues"]), 1):
            a = s["start"] + c["at"]
            fh.write(f"{k}\n{f(a)} --> {f(a + c['sec'])}\n{c['text']}\n\n")


def stale(s):
    """前に書き出した場面が、いまの録画・台本・このファイルより古いか"""
    mark = os.path.join(work, "parts", s["name"] + ".json")
    src = [__file__, os.path.join(work, "shots", s["name"], "times.json")] + ([os.path.join(work, "trip_movie.mp4")] if s["name"] == "movie" else [])
    now = json.dumps([s["sec"], s["cues"], [os.path.getmtime(f) for f in src if os.path.exists(f)]], ensure_ascii=False)
    same = os.path.exists(mark) and open(mark, encoding="utf-8").read() == now
    return None if same else (mark, now)


def main(out):
    t = time.time()
    draw_plates()
    todo = {s["name"]: stale(s) for s in TIMES}
    names, running = [n for n, v in todo.items() if v], []
    while names or running:
        while names and len(running) < 3:
            running.append(subprocess.Popen([sys.executable, __file__, work, "--part", names.pop(0)]))
        for q in list(running):
            if q.poll() is not None:
                running.remove(q)
                if q.returncode:
                    raise SystemExit("場面の書き出しに失敗")
        time.sleep(0.1)
    for v in filter(None, todo.values()):
        with open(v[0], "w", encoding="utf-8") as f:
            f.write(v[1])
    voice, music = sound()
    lst = os.path.join(work, "parts", "list.txt")
    with open(lst, "w") as f:
        f.writelines(f"file '{s['name']}.mp4'\n" for s in TIMES)
    os.makedirs(out, exist_ok=True)
    subprocess.run([FF, "-y", "-loglevel", "error", "-f", "concat", "-i", lst, "-i", voice, "-i", music, "-filter_complex",
                    "[1:a]loudnorm=I=-17:TP=-2:LRA=9,aresample=48000[v];[2:a]volume=-21dB,aresample=48000[m];[v][m]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.89[a]",
                    "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart", "-shortest", os.path.join(out, "intro.mp4")], check=True)
    srt(os.path.join(out, "intro.srt"))
    print(f"{os.path.getsize(os.path.join(out, 'intro.mp4')) / 1048576:.1f}MB　{time.time() - t:.0f}秒で書き出し")


if __name__ == "__main__":
    if sys.argv[2] == "--part":
        render(sys.argv[3])
    else:
        main(sys.argv[2])
