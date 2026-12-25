# デモ用の「旅の写真」：SVG のイラストを描き、撮影時刻と位置の情報を付けた JPEG にする（実写は使わない）
import io
import math
import os
import random

from PIL import Image

W, H = 1600, 1200


def svg(body, w=W, h=H):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">{body}</svg>'


def rect(x, y, w, h, c, **k):
    more = " ".join(f'{a.replace("_", "-")}="{v}"' for a, v in k.items())
    return f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" fill="{c}" {more}/>'


def poly(pts, c, extra=""):
    return f'<polygon points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in pts)}" fill="{c}" {extra}/>'


def grad(i, *stops):
    return f'<defs><linearGradient id="{i}" x1="0" y1="0" x2="0" y2="1">' + "".join(f'<stop offset="{o}" stop-color="{c}"/>' for o, c in stops) + "</linearGradient></defs>"


def glow(i, c):
    return f'<defs><radialGradient id="{i}"><stop offset="0" stop-color="{c}" stop-opacity=".85"/><stop offset="1" stop-color="{c}" stop-opacity="0"/></radialGradient></defs>'


def mix(a, b, t):
    p = lambda s: [int(s[i:i + 2], 16) for i in (1, 3, 5)]  # noqa: E731
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(p(a), p(b)))


def roof(cx, y, w, h, c, lip="#00000022"):
    """反りのある瓦屋根"""
    a, b = cx - w / 2, cx + w / 2
    return (f'<path d="M{a} {y + h} Q{cx - w * .3} {y + h * .75} {cx - w * .2} {y} L{cx + w * .2} {y} Q{cx + w * .3} {y + h * .75} {b} {y + h} L{b - 14} {y + h + 20} L{a + 14} {y + h + 20} Z" fill="{c}"/>'
            f'<path d="M{a + 14} {y + h + 20} L{b - 14} {y + h + 20} L{b - 26} {y + h + 32} L{a + 26} {y + h + 32} Z" fill="{lip}"/>')


def torii():
    o = grad("s", (0, "#dfe9d6"), (1, "#8fae8a")) + rect(0, 0, W, H, "url(#s)")
    rnd = random.Random(3)
    for _ in range(90):
        o += f'<circle cx="{rnd.random() * W:.0f}" cy="{rnd.random() * 900:.0f}" r="{rnd.randint(50, 120)}" fill="{rnd.choice(["#4f7a56", "#5f8a60", "#3f6a4c", "#77a070"])}" opacity=".45"/>'
    o += poly([(740, 640), (860, 640), (1500, H), (100, H)], "#b9ad98")
    for k in range(9):
        y = 660 + 540 * (k / 8) ** 1.8
        o += f'<line x1="{740 - 640 * (y - 640) / 560:.0f}" y1="{y:.0f}" x2="{860 + 640 * (y - 640) / 560:.0f}" y2="{y:.0f}" stroke="#8d816d" stroke-width="{2 + k}" opacity=".5"/>'
    n = 11
    for i in range(n):
        t = i / (n - 1)
        s = .13 * (1 / .13) ** t * 1.12
        c = mix("#e9a184", "#cf4526", t)
        d = mix("#c57d62", "#8e2b17", t)
        cx, base = 800, 640 + 610 * s
        half, ph = 640 * s, 1130 * s
        top = base - ph
        for sx in (-1, 1):
            x = cx + sx * half - 38 * s
            o += rect(x, top, 76 * s, ph, c) + rect(x + (48 * s if sx < 0 else 0), top, 28 * s, ph, d, opacity=.55) + rect(x - 5 * s, base - 90 * s, 86 * s, 90 * s, "#2b2523")
        o += rect(cx - half - 60 * s, top + 130 * s, half * 2 + 120 * s, 46 * s, c)
        o += f'<path d="M{cx - half - 190 * s:.1f} {top - 40 * s:.1f} Q{cx} {top + 26 * s:.1f} {cx + half + 190 * s:.1f} {top - 40 * s:.1f} L{cx + half + 170 * s:.1f} {top + 34 * s:.1f} Q{cx} {top + 84 * s:.1f} {cx - half - 170 * s:.1f} {top + 34 * s:.1f} Z" fill="{c}"/>'
        o += f'<path d="M{cx - half - 200 * s:.1f} {top - 66 * s:.1f} Q{cx} {top:.1f} {cx + half + 200 * s:.1f} {top - 66 * s:.1f} L{cx + half + 190 * s:.1f} {top - 36 * s:.1f} Q{cx} {top + 30 * s:.1f} {cx - half - 190 * s:.1f} {top - 36 * s:.1f} Z" fill="#2b2523"/>'
    return svg(o)


def market():
    o = rect(0, 0, W, H, "#f3e2c2")
    for i, c in enumerate(["#c4402e", "#d9a441", "#1e5f5a"] * 5):  # 奥へ続く天井の色ガラス
        t0, t1 = (i / 15) ** 1.7, ((i + 1) / 15) ** 1.7
        y0, y1 = 430 * (1 - t1), 430 * (1 - t0)
        w0, w1 = 130 + 800 * t0, 130 + 800 * t1
        o += poly([(800 - w1, y0), (800 + w1, y0), (800 + w0, y1), (800 - w0, y1)], c, 'opacity=".78" stroke="#fff6e2" stroke-width="7"')
    o += poly([(670, 560), (930, 560), (1500, H), (100, H)], "#cdbd9f")
    goods = ["#c4402e", "#e08a3c", "#7d9a4a", "#e9c46a", "#a8563b", "#f2efe4"]
    rnd = random.Random(5)
    for side in (-1, 1):
        for k in range(4, -1, -1):
            s = 1.75 ** (4 - k) / 6.2
            x = 800 + side * (150 + 660 * s * 1.0)
            y = 560 + 330 * s
            w = 420 * s
            bx = x - w / 2
            o += rect(bx, y - 520 * s, w, 520 * s, "#5a3f2c") + rect(bx + 14 * s, y - 380 * s, w - 28 * s, 210 * s, "#ffdf9a")
            for q in range(5):
                o += rect(bx + q * w / 5, y - 470 * s, w / 5, 100 * s, "#fffdf8" if q % 2 else ["#1e5f5a", "#c4402e", "#33506e", "#8a5a2b", "#1e5f5a"][k])
            o += rect(bx - 10 * s, y - 170 * s, w + 20 * s, 190 * s, "#8a6242")
            for q in range(14):
                o += f'<circle cx="{bx + w * (q % 7 + .5) / 7:.1f}" cy="{y - (180 - 34 * (q // 7)) * s:.1f}" r="{25 * s:.1f}" fill="{rnd.choice(goods)}"/>'
            o += f'<ellipse cx="{x:.1f}" cy="{y - 560 * s:.1f}" rx="{42 * s:.1f}" ry="{58 * s:.1f}" fill="#e2553c"/><ellipse cx="{x:.1f}" cy="{y - 560 * s:.1f}" rx="{20 * s:.1f}" ry="{56 * s:.1f}" fill="#f0866b"/>'
    return svg(o)


def stage():
    o = grad("s", (0, "#7fb2cf"), (.6, "#f4dcc0"), (1, "#f4dcc0")) + rect(0, 0, W, H, "url(#s)")
    for y, c, a in ((470, "#a9bfc4", 60), (560, "#7f9ea2", 80), (650, "#5e8486", 60)):
        o += f'<path d="M0 {y} ' + " ".join(f"Q{x + 100} {y - a * (1 + math.sin(x))} {x + 200} {y - a * .3 * math.cos(x)}" for x in range(0, W, 200)) + f' L{W} {H} L0 {H} Z" fill="{c}"/>'
    o += roof(980, 220, 1000, 210, "#4a3a34") + rect(620, 480, 720, 170, "#7a4a32")
    for i in range(9):
        o += rect(620 + i * 88, 480, 18, 170, "#54301f")
    o += rect(500, 645, 960, 34, "#8d5a3b")
    for i in range(17):
        o += rect(510 + i * 58, 595, 9, 52, "#6a3f29")
    o += rect(500, 590, 960, 12, "#6a3f29")
    for i in range(9):
        o += rect(540 + i * 108, 679, 24, 520, "#6f452e")
    for j in range(4):
        o += rect(520, 750 + j * 105, 920, 16, "#5b3724")
    rnd = random.Random(8)
    for _ in range(120):
        x, y = rnd.random() * W, 1000 + rnd.random() * 220 - (260 if rnd.random() < .5 else 0) * (rnd.random())
        if 520 < x < 1440 and y < 960:
            continue
        o += f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{rnd.randint(50, 100)}" fill="{rnd.choice(["#f7f8f5", "#dfe9ea", "#3f6a4c", "#5b8462", "#c9d9da"])}"/>'
    return svg(o)


def gion():
    o = grad("s", (0, "#171f3d"), (.55, "#4c4a78"), (1, "#c98a6c")) + rect(0, 0, W, H, "url(#s)") + glow("g", "#ffc569")
    o += '<circle cx="1010" cy="190" r="56" fill="#fbf1cf"/>'
    o += poly([(740, 690), (860, 690), (1420, H), (180, H)], "#4b4358")
    for side in (-1, 1):
        for k in range(5, -1, -1):
            s = 1.55 ** (5 - k) / 6
            a, b = 800 + side * (70 + 560 * s), 800 + side * (70 + 560 * s * 1.62)
            y = 690 + 270 * s
            x, w = min(a, b), abs(b - a)
            o += rect(x, y - 620 * s, w, 620 * s, "#2c2130") + poly([(x - 20 * s, y - 610 * s), (x + w + 20 * s, y - 610 * s), (x + w, y - 700 * s), (x, y - 700 * s)], "#171320")
            o += rect(x + w * .12, y - 300 * s, w * .76, 260 * s, "#f3b65c")
            for q in range(12):
                o += rect(x + w * (.12 + .76 * q / 12), y - 300 * s, w * .028, 260 * s, "#3a2424")
            o += poly([(x - 24 * s, y - 330 * s), (x + w + 24 * s, y - 330 * s), (x + w, y - 385 * s), (x, y - 385 * s)], "#1d1826")
            lx = a + side * 24 * s
            o += f'<circle cx="{lx:.1f}" cy="{y - 230 * s:.1f}" r="{170 * s:.1f}" fill="url(#g)"/><ellipse cx="{lx:.1f}" cy="{y - 230 * s:.1f}" rx="{34 * s:.1f}" ry="{52 * s:.1f}" fill="#ee5f3e"/>'
    o += '<ellipse cx="800" cy="1010" rx="330" ry="60" fill="#ffc569" opacity=".22"/>'
    return svg(o)


def bamboo():
    w, h = 1200, 1600
    o = grad("s", (0, "#f3f7cf"), (.6, "#b8d48c"), (1, "#6d9a5b")) + rect(0, 0, w, h, "url(#s)")
    o += poly([(570, 980), (630, 980), (980, h), (220, h)], "#d8c69c")
    rnd = random.Random(2)
    for layer, (c, d, wd, n) in enumerate((("#a9c983", "#8db26c", 16, 34), ("#7fae5c", "#628f48", 28, 22), ("#4f8a45", "#386b35", 48, 12))):
        for _ in range(n):
            gap = 70 + 120 * layer
            x = rnd.random() * (w / 2 - gap)
            if rnd.random() < .5:
                x = w - x
            base = 1000 + layer * 260
            o += rect(x - wd / 2, 0, wd, base, c) + rect(x + wd * .16, 0, wd * .34, base, d)
            for y in range(rnd.randint(0, 120), base, 130 + 40 * layer):
                o += rect(x - wd / 2 - 2, y, wd + 4, 5 + layer * 2, d)
    for _ in range(170):
        x, y, a = rnd.random() * w, rnd.random() * 420, rnd.random() * 180
        o += f'<ellipse cx="{x:.0f}" cy="{y:.0f}" rx="52" ry="9" fill="{rnd.choice(["#5f9a4c", "#7db55e", "#3f7a3c"])}" transform="rotate({a:.0f} {x:.0f} {y:.0f})" opacity=".85"/>'
    return svg(o, w, h)


def pavilion():
    def house(fl=1):
        g = roof(820, 300, 420, 90, "#6b5a43") + rect(690, 420, 260, 90, "#e8b93e") + roof(820, 500, 560, 70, "#6b5a43")
        g += rect(640, 602, 360, 100, "#f0c64c") + roof(820, 690, 700, 70, "#6b5a43") + rect(600, 792, 440, 90, "#c9a878")
        for i in range(8):
            g += rect(646 + i * 48, 602, 8, 100, "#b88a24") + rect(604 + i * 60, 792, 9, 90, "#6d4a2e")
        return g + f'<path d="M812 296 q8 -60 30 -62 q-8 24 -10 62 Z" fill="#e8b93e"/>'
    o = grad("s", (0, "#a9d0e2"), (1, "#eef3df")) + rect(0, 0, W, 890, "url(#s)")
    rnd = random.Random(4)
    for _ in range(80):
        o += f'<circle cx="{rnd.random() * W:.0f}" cy="{640 + rnd.random() * 230:.0f}" r="{rnd.randint(60, 120)}" fill="{rnd.choice(["#3f6e4c", "#4f7f56", "#2f5c42", "#6b9160"])}"/>'
    o += rect(0, 885, W, H, "#5f8f97") + f'<g transform="translate(0 1772) scale(1 -1)" opacity=".42">{house()}</g>' + house()
    for _ in range(40):
        o += rect(rnd.random() * W, 905 + rnd.random() * 290, rnd.randint(80, 260), 4, "#dcebe6", opacity=.35)
    return svg(o)


def parfait():
    w, h = 1200, 1600
    o = grad("s", (0, "#f7ecd2"), (1, "#e6cfa5")) + rect(0, 0, w, h, "url(#s)") + rect(0, 1280, w, 320, "#8a6242") + '<ellipse cx="600" cy="1400" rx="330" ry="46" fill="#5a3c27" opacity=".45"/>'
    o += '<defs><clipPath id="c"><path d="M330 620 L870 620 L735 1240 L465 1240 Z"/></clipPath></defs><g clip-path="url(#c)">'
    for y, hh, c in ((620, 110, "#fff8ea"), (730, 130, "#5f8f45"), (860, 90, "#fff3da"), (950, 90, "#5b2f27"), (1040, 80, "#dfe8b9"), (1120, 130, "#3f7038")):
        o += rect(300, y, 600, hh, c)
    for i in range(9):
        o += rect(360 + i * 58, 1048, 44, 44, "#7fa650", rx=8, opacity=.9)
    o += '</g><path d="M330 620 L870 620 L735 1240 L465 1240 Z" fill="#fff" opacity=".12"/><path d="M372 640 L412 640 L510 1220 L488 1220 Z" fill="#fff" opacity=".45"/>'
    o += rect(560, 1240, 80, 110, "#e9e4d2") + '<ellipse cx="600" cy="1365" rx="180" ry="30" fill="#f4efdf"/>'
    o += '<circle cx="500" cy="520" r="140" fill="#6f9f4d"/><circle cx="460" cy="470" r="46" fill="#8bb868" opacity=".7"/><path d="M590 620 q-20 -190 110 -250 q-10 60 60 90 q90 50 70 160 Z" fill="#fffaf0"/>'
    for x, y in ((640, 590), (700, 600), (760, 590)):
        o += f'<circle cx="{x}" cy="{y}" r="44" fill="#fdf5e4" stroke="#e3d3b2" stroke-width="4"/>'
    o += '<g transform="rotate(18 770 330)">' + rect(740, 170, 60, 330, "#c98b4b", rx=20) + rect(740, 210, 60, 14, "#7a4a24") + rect(740, 260, 60, 14, "#7a4a24") + "</g>"
    o += '<circle cx="560" cy="380" r="34" fill="#c4402e"/>'
    return svg(o, w, h)


def castle():
    o = grad("s", (0, "#8fbbd6"), (1, "#f6e8cf")) + rect(0, 0, W, 760, "url(#s)")
    for x, y, r in ((260, 190, 60), (330, 170, 80), (420, 200, 56), (1230, 280, 50), (1300, 260, 72), (1380, 290, 48)):
        o += f'<circle cx="{x}" cy="{y}" r="{r}" fill="#fff" opacity=".85"/>'
    o += rect(0, 560, W, 90, "#fbf8ee") + rect(0, 540, W, 26, "#4d555b")
    o += roof(1180, 200, 460, 90, "#4d555b") + rect(1010, 320, 340, 90, "#fdfaf1") + roof(1180, 400, 620, 90, "#4d555b") + rect(950, 520, 460, 130, "#fdfaf1")
    for i in range(4):
        o += rect(1040 + i * 78, 345, 40, 44, "#3a4247") + rect(990 + i * 110, 555, 50, 54, "#3a4247")
    rnd = random.Random(6)
    o += rect(0, 645, W, 260, "#8f8b80")
    for r in range(5):
        x = -rnd.randint(0, 80)
        while x < W:
            q = rnd.randint(80, 170)
            o += rect(x + 3, 648 + r * 52, q - 6, 46, rnd.choice(["#a8a498", "#9b968a", "#b7b2a4", "#8a867b"]), rx=12)
            x += q
    o += rect(0, 900, W, 300, "#4f7f86")
    for _ in range(60):
        o += rect(rnd.random() * W, 915 + rnd.random() * 280, rnd.randint(60, 240), 4, "#dcebe6", opacity=.4)
    o += f'<path d="M-20 0 Q240 120 300 420" stroke="#5a4030" stroke-width="26" fill="none"/>'
    for _ in range(120):
        t = rnd.random()
        o += f'<circle cx="{-20 + 330 * t + rnd.randint(-110, 90):.0f}" cy="{30 + 380 * t * t + rnd.randint(-70, 100):.0f}" r="{rnd.randint(16, 34)}" fill="{rnd.choice(["#4f7a56", "#6a9464", "#3f6a4c"])}"/>'
    return svg(o)


def train():
    o = grad("s", (0, "#f2b98a"), (.6, "#f7dfbf"), (1, "#f7dfbf")) + rect(0, 0, W, H, "url(#s)") + '<circle cx="1050" cy="330" r="90" fill="#fff3d6"/>'
    o += poly([(360, 760), (760, 330), (840, 330), (1300, 760)], "#8aa3b5") + poly([(640, 460), (760, 330), (840, 330), (985, 465), (900, 440), (820, 480), (740, 435)], "#fffdf8")
    o += rect(0, 740, W, 300, "#a9b977")
    for i in range(9):
        o += poly([(i * 210 - 60, 1040), (i * 210 + 60, 1040), (740 + i * 16, 745), (730 + i * 16, 745)], "#8ea160", 'opacity=".7"')
    o += f'<path d="M0 0 H{W} V{H} H0 Z M130 110 Q130 70 170 70 H1430 Q1470 70 1470 110 V900 Q1470 940 1430 940 H170 Q130 940 130 900 Z" fill="#efe9da" fill-rule="evenodd"/>'
    o += '<rect x="130" y="70" width="1340" height="870" rx="40" fill="none" stroke="#c3b89f" stroke-width="14"/>' + rect(80, 985, 1440, 60, "#d8cdb3", rx=20)
    o += rect(1080, 830, 200, 160, "#c4402e", rx=14) + rect(1080, 870, 200, 26, "#fffdf8") + rect(420, 850, 90, 140, "#7fa650", rx=16) + rect(435, 822, 60, 34, "#fffdf8", rx=8)
    return svg(o)


# (ファイル名, 絵, 撮影日時, 緯度経度 or None)
SHOTS = [
    ("IMG_0412", train, "2027-01-09 08:35", (35.32, 137.4)),
    ("IMG_0418", torii, "2027-01-09 10:20", (34.9672, 135.7730)),
    ("IMG_0431", market, "2027-01-09 12:25", (35.0050, 135.7651)),
    ("IMG_0440", stage, "2027-01-09 14:30", (34.9948, 135.7848)),
    ("IMG_0452", gion, "2027-01-09 17:10", (35.0036, 135.7752)),
    ("IMG_0467", bamboo, "2027-01-10 09:45", (35.0171, 135.6712)),
    ("IMG_0475", pavilion, "2027-01-10 12:05", (35.0393, 135.7291)),
    ("IMG_0481", castle, "2027-01-10 14:00", (35.0143, 135.7482)),
    ("IMG_0490", parfait, "2027-01-10 15:50", (35.0039, 135.7744)),
]


def make(page, out):
    """Playwright の page で SVG を絵にして、EXIF を付けて保存する → ファイルの一覧"""
    os.makedirs(out, exist_ok=True)
    paths = []
    for name, draw, when, gps in SHOTS:
        s = draw()
        w, h = (1200, 1600) if 'width="1200"' in s[:120] else (W, H)
        page.set_viewport_size({"width": w, "height": h})
        page.set_content(f"<style>body{{margin:0}}svg{{display:block}}</style>{s}")
        im = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
        ex = Image.Exif()
        sub = ex.get_ifd(0x8769)
        sub[0x9003], sub[0x9011] = when.replace("-", ":") + ":00", "+09:00"
        g = ex.get_ifd(0x8825)
        dms = lambda v: (float(int(v)), float(int(v % 1 * 60)), round(v * 3600 % 60, 3))  # noqa: E731
        g[1], g[2], g[3], g[4] = "N", dms(gps[0]), "E", dms(gps[1])
        p = os.path.join(out, name + ".jpg")
        im.save(p, quality=92, exif=ex)
        paths.append(p)
    return paths


if __name__ == "__main__":
    import sys

    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        print(len(make(b.new_page(), sys.argv[1])))
        b.close()
