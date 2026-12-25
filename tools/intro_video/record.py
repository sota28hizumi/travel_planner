# 場面ごとに、実際のアプリを操作して録画する
#   python tools\intro_video\record.py <作業フォルダ> [場面…]   （場面を省くと全部。3つずつ並行）
import base64
import json
import os
import shutil
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

from script import timetable
from stage import Server, new_page, open_trip

work = sys.argv[1]
SCENES = {s["name"]: s for s in timetable(work)}
PHONE = {"wish", "vote", "trip"}
APP = [n for n in SCENES if n not in ("title", "end")]


class Rec:
    """画面の変化を JPEG で受け取り続ける。時刻は録画の頭からの秒"""

    def __init__(self, page, scene, out):
        self.page, self.scene, self.out = page, scene, out
        self.frames, self.cams = [], []
        self.x, self.y = (180, 700) if scene["name"] in PHONE else (1000, 640)
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.on("Page.screencastFrame", self._frame)
        page.mouse.move(self.x, self.y)
        page.wait_for_timeout(300)
        w, h = (450, 900) if scene["name"] in PHONE else (1920, 1080)
        self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 93, "maxWidth": w, "maxHeight": h, "everyNthFrame": 1})
        page.wait_for_timeout(150)
        self.t0 = time.time()

    def _frame(self, e):
        self.frames.append((e["metadata"]["timestamp"], e["data"]))
        try:
            self.cdp.send("Page.screencastFrameAck", {"sessionId": e["sessionId"]})
        except Exception:  # 録画を止めた直後に届いたぶん
            pass

    def now(self):
        return time.time() - self.t0

    def cue(self, n):
        return self.scene["cues"][n]["at"]

    def at(self, t):
        d = t - self.now()
        if d > 0:
            self.page.wait_for_timeout(d * 1000)
        elif d < -0.35:
            print(f"  {self.scene['name']}: {t:.1f}秒の操作が{-d:.1f}秒遅れた")

    def cam(self, zoom, target=None):
        """寄り：target（要素）を中心に zoom 倍。zoom=1 で全体"""
        x, y = 640, 360
        if target:
            b = self.page.locator(target).first.bounding_box()
            x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        self.cams.append([round(self.now(), 2), zoom, x / 1280, y / 720])

    def move(self, x, y, sec=0.55):
        x0, y0, s = self.x, self.y, time.time()
        while True:
            k = min(1, (time.time() - s) / sec)
            e = k * k * (3 - 2 * k)
            self.page.mouse.move(x0 + (x - x0) * e, y0 + (y - y0) * e)
            if k >= 1:
                break
            self.page.wait_for_timeout(12)
        self.x, self.y = x, y

    def click(self, sel, sec=0.55, nth=0):
        loc = self.page.locator(sel).nth(nth) if isinstance(sel, str) else sel
        b = loc.bounding_box()
        self.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, sec)
        self.page.mouse.down()
        self.page.wait_for_timeout(50)
        self.page.mouse.up()

    def type(self, sel, text, delay=55):
        self.click(sel, 0.35)
        self.page.keyboard.type(text, delay=delay)

    def scroll(self, sel, dy, sec=1.0):
        """要素の中をなめらかに送る"""
        self.page.evaluate("""([q, dy, ms]) => new Promise((ok) => {
          const el = q ? document.querySelector(q) : document.scrollingElement, y = el.scrollTop, s = performance.now();
          (function f(t) { const k = Math.min(1, Math.max(0, (t - s) / ms)); el.scrollTop = y + dy * k * k * (3 - 2 * k); k < 1 ? requestAnimationFrame(f) : ok(); })(s); })""", [sel, dy, sec * 1000])

    def finish(self):
        self.at(self.scene["sec"] + 0.1)
        self.cdp.send("Page.stopScreencast")
        self.page.wait_for_timeout(100)
        shutil.rmtree(self.out, ignore_errors=True)
        os.makedirs(self.out)
        times = []
        for i, (ts, data) in enumerate(self.frames):
            with open(os.path.join(self.out, f"{i:05}.jpg"), "wb") as f:
                f.write(base64.b64decode(data))
            times.append(round(ts - self.t0, 4))
        json.dump({"times": times, "cams": self.cams}, open(os.path.join(self.out, "times.json"), "w"))
        self.page.screenshot(path=os.path.join(self.out, "last.png"))
        print(f"{self.scene['name']}: {self.scene['sec']:.1f}秒 {len(times)}コマ")


# ---------- 場面 ----------
def home(p, srv, ids, rec):
    for x in srv.api("GET", "/api/projects"):
        if x["id"] not in (ids["fukuoka"], ids["past"]):
            srv.api("DELETE", f"/api/projects/{x['id']}")
    p.goto(srv.base + "/")
    p.wait_for_selector("#hero-trips .project-card")
    p.wait_for_timeout(1200)
    r = rec()
    r.at(2.0)
    r.scroll("#hero-screen", 330, 1.2)
    r.at(4.7)
    r.scroll("#hero-screen", -330, 0.9)
    r.at(r.cue(1) + 0.1)
    r.click("#hero-region-cards .hero-card")
    p.wait_for_selector("#wz-cal-months [data-date]")
    r.at(r.cue(1) + 1.7)
    r.click('#wz-cal-months [data-date="2027-01-09"]', 0.5)
    r.at(r.cue(1) + 2.7)
    r.click('#wz-cal-months [data-date="2027-01-10"]', 0.3)
    r.at(r.cue(1) + 3.4)
    r.move(1000, 640, 0.5)
    return r


def invite(p, srv, ids, rec):
    open_trip(p, srv, ids["invite"])
    p.evaluate("Wizard.open(3)")
    p.wait_for_selector("#wz-qr img")
    p.wait_for_timeout(1500)
    r = rec()
    r.at(0.6)
    r.type('#wz-wish-form input[name="nickname"]', "ぬし", 90)
    r.click('#wz-wish-form .chip:has-text("グルメ")', 0.4)
    r.click('#wz-wish-form .chip:has-text("のんびり")', 0.3)
    r.at(2.9)
    r.cam(1.55, "#wz-qr")
    r.move(985, 420, 0.7)
    r.at(5.0)
    r.click("#wz-copy", 0.6)
    return r


def wish(p, srv, ids, rec):
    p.goto(f"{srv.base}/s/{ids['invite_token']}")
    p.wait_for_selector("#wish-form")
    p.wait_for_timeout(1000)
    p.fill('input[name="nickname"]', "すずき")
    y = p.locator(".chip-set").first.bounding_box()["y"]
    p.evaluate("(y) => scrollTo(0, y)", y - 200)
    r = rec()
    r.at(0.3)
    r.click('.chip-set[data-multi="1"] .chip:has-text("歴史")', 0.35)
    r.click('.chip-set[data-multi="1"] .chip:has-text("写真映え")', 0.3)
    y = p.locator('textarea[name="places"]').bounding_box()["y"]
    r.scroll(None, y - 250, 0.6)
    r.type('textarea[name="places"]', "清水寺、二条城", 60)
    r.type('input[name="foods"]', "抹茶パフェ", 60)
    y = p.locator('#wish-form button[type="submit"]').bounding_box()["y"]
    r.scroll(None, y - 480, 0.5)
    r.click('#wish-form button[type="submit"]', 0.3)
    p.wait_for_selector(".sh-thanks")
    return r


def proposals(p, srv, ids, rec):
    open_trip(p, srv, ids["propose"])
    p.evaluate("Wizard.open(3)")
    p.wait_for_selector("#wz-qr img")
    p.evaluate("document.querySelector('#wizard-screen').scrollTop = 9999")
    p.wait_for_timeout(1500)
    r = rec()
    r.at(0.15)
    r.click("#wz-next", 0.5)
    p.wait_for_selector("#wz-proposals .proposal")
    p.evaluate("document.querySelector('#wizard-screen').scrollTop = 0")
    r.at(1.7)
    r.move(420, 330, 0.5)
    r.at(2.4)
    r.move(640, 330, 0.6)
    r.at(3.2)
    r.move(900, 330, 0.6)
    r.at(4.0)
    r.scroll("#wizard-screen", 260, 1.2)
    return r


def vote(p, srv, ids, rec):
    p.goto(f"{srv.base}/s/{ids['vote_token']}")
    p.wait_for_selector(".proposal")
    p.wait_for_timeout(1000)
    r = rec()
    r.at(0.4)
    b = p.locator("[data-vote]").first.bounding_box()["y"]
    r.scroll(None, b - 430, 1.7)
    r.at(2.5)
    r.click("[data-vote]", 0.45)
    p.wait_for_selector(".proposal.mine")
    p.wait_for_timeout(200)
    b = p.locator(".proposal.mine [data-vote]").bounding_box()["y"]  # 描き直しで動いたぶんを戻し、押された朱印を見せる
    p.evaluate("(y) => scrollBy(0, y)", b - 430)
    r.at(3.7)
    r.move(250, 640, 0.4)
    return r


def adopt(p, srv, ids, rec):
    srv.api("POST", f"/api/s/{ids['vote_token']}/vote", {"proposalId": ids["props"][0], "voterId": "seed-すずき", "nickname": "すずき"})
    open_trip(p, srv, ids["vote"])
    p.evaluate("Projects.switchMode('collab')")
    p.wait_for_selector("#proposal-grid .proposal")
    p.wait_for_selector("#share-qr img")
    p.wait_for_timeout(800)
    p.evaluate("""() => { const v = document.querySelector('#collab-view');
      const b = document.querySelector('#proposal-grid .proposal.leading [data-act="adopt"]');
      v.scrollTop += b.getBoundingClientRect().bottom - innerHeight + 60; }""")
    p.wait_for_timeout(500)
    r = rec()
    r.at(0.5)
    r.click('#proposal-grid .proposal.leading [data-act="adopt"]', 0.7)
    p.wait_for_selector("#timeline .tl-entry")
    r.at(2.3)
    r.move(1040, 400, 0.8)
    return r


def plan(p, srv, ids, rec):
    open_trip(p, srv, ids["plan"])
    p.wait_for_timeout(3000)
    r = rec()
    r.at(0.5)
    r.cam(1.4, "#timeline")
    r.move(600, 470, 0.6)
    r.at(1.1)
    r.scroll("#timeline", 230, 1.3)
    r.at(3.0)
    r.scroll("#timeline", -230, 0.4)
    r.at(3.5)
    r.click("#ai-sort-btn", 0.5)
    r.at(4.7)
    r.cam(1)
    r.at(r.cue(1) - 0.1)
    r.click('.ptab[data-tab="hotels"]', 0.6)
    r.at(r.cue(1) + 0.9)
    r.click("#hotel-list .add-spot-btn", 0.5, nth=2)
    r.at(r.cue(1) + 2.0)
    r.click('.ptab[data-tab="transport"]', 0.5)
    p.wait_for_timeout(250)
    r.click("#transport-out .transport-option", 0.5)
    r.at(r.cue(1) + 3.7)
    r.move(620, 640, 0.6)
    return r


def trip(p, srv, ids, rec):
    open_trip(p, srv, ids["trip"], "?now=2027-01-09T13:05")
    p.wait_for_selector("#trip-now .tn-bar")
    p.wait_for_timeout(2500)
    r = rec()
    r.at(1.7)
    r.click('[data-tn="toggle"]', 0.6)
    r.at(4.3)
    r.scroll(None, 260, 1.1)
    return r


def memories(p, srv, ids, rec):
    open_trip(p, srv, ids["mem"])
    p.evaluate("Projects.switchMode('memories')")
    p.wait_for_selector('.mem [data-act="add"]')
    p.wait_for_timeout(2500)
    pics = [os.path.join(work, "photos", f) for f in sorted(os.listdir(os.path.join(work, "photos")))]
    # ファイルを選ぶ窓は画面の外なので、押した瞬間に選び終えたことにする
    p.on("filechooser", lambda f: f.set_files(pics))
    r = rec()
    r.at(0.5)
    r.click('.mem-actions [data-act="add"]', 0.7)
    p.wait_for_selector(".mem-photo img", timeout=15000)
    r.at(3.9)
    r.move(500, 420, 0.5)
    r.scroll("#memories-view", 420, 1.6)
    r.at(6.5)
    r.scroll("#memories-view", 520, 1.6)
    return r


def movie(p, srv, ids, rec):
    open_trip(p, srv, ids["movie"])
    p.evaluate("Projects.switchMode('memories')")
    p.wait_for_selector('.mem [data-act="movie"]')
    p.click('.mem [data-act="movie"]')
    p.wait_for_selector(".mv-scene")
    p.click('.mv-scene[data-i="2"] [data-mv="look"]')
    p.wait_for_selector("#mv-frame img")
    p.wait_for_timeout(1500)
    r = rec()
    r.at(0.6)
    r.click('.mv-scene[data-i="3"] [data-mv="look"]', 0.6)
    r.at(2.3)
    r.scroll("#memories-view", 240, 1.0)
    r.at(3.4)
    r.click('.mv-scene[data-i="5"] [data-mv="look"]', 0.5)
    return r


def history(p, srv, ids, rec):
    open_trip(p, srv, ids["plan"])
    p.wait_for_timeout(1500)
    p.evaluate("Projects.switchMode('history')")
    p.wait_for_selector(".history-card")
    p.wait_for_timeout(1200)
    r = rec()
    r.at(0.6)
    r.click('#history-regions .chip:has-text("京都")', 0.6)
    p.wait_for_timeout(400)
    r.at(2.3)
    r.click('.history-card:has-text("南禅寺") [data-act="add"]', 0.7)
    r.at(3.8)
    r.move(300, 420, 0.6)
    return r


def run(name):
    folder = os.path.join(work, "run_" + name)
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(os.path.join(work, "seed"), folder)
    ids = json.load(open(os.path.join(folder, "ids.json"), encoding="utf-8"))
    srv = Server(folder, 8150 + APP.index(name))
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            p = new_page(b, phone=name in PHONE)
            r = globals()[name](p, srv, ids, lambda: Rec(p, SCENES[name], os.path.join(work, "shots", name)))
            r.finish()
            p.context.close()
            b.close()
    finally:
        srv.stop()


if __name__ == "__main__":
    names = sys.argv[2:] or APP
    if len(names) == 1:
        run(names[0])
        sys.exit()
    running = []
    bad = 0
    while names or running:
        while names and len(running) < 3:
            n = names.pop(0)
            running.append((n, subprocess.Popen([sys.executable, __file__, work, n])))
        time.sleep(0.2)
        for n, q in list(running):
            if q.poll() is not None:
                running.remove((n, q))
                bad += q.returncode != 0
    sys.exit(bad)
