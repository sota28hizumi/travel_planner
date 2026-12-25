# デモ用のサーバーとブラウザ。ふだんの data/ は使わず、作業フォルダの一時DBだけで動かす
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

# 押した場所が分かるように、画面の中に矢印と波紋を描く
CURSOR = """
addEventListener("DOMContentLoaded", () => {
  const touch = innerWidth < 600;
  const c = document.createElement("div");
  c.style.cssText = "position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;transform:translate(-90px,-90px)";
  c.innerHTML = touch
    ? '<div style="width:34px;height:34px;margin:-17px 0 0 -17px;border-radius:50%;background:#1f2a3055;border:2px solid #fff"></div>'
    : '<svg width="30" height="36" viewBox="0 0 30 36"><path d="M3 2 L3 27 L9.5 21.5 L14 32 L19 30 L14.6 19.8 L23.5 19.5 Z" fill="#1f2a30" stroke="#fff" stroke-width="2.2" stroke-linejoin="round"/></svg>';
  document.documentElement.appendChild(c);
  addEventListener("mousemove", (e) => { c.style.transform = `translate(${e.clientX}px,${e.clientY}px)`; }, true);
  addEventListener("mousedown", (e) => {
    const r = document.createElement("div");
    r.style.cssText = `position:fixed;left:${e.clientX - 26}px;top:${e.clientY - 26}px;width:52px;height:52px;border-radius:50%;border:4px solid #c4402e;z-index:2147483646;pointer-events:none`;
    document.documentElement.appendChild(r);
    r.animate([{ transform: "scale(.25)", opacity: 1 }, { transform: "scale(1.25)", opacity: 0 }], { duration: 520, easing: "ease-out" }).onfinish = () => r.remove();
  }, true);
});
"""


class Server:
    def __init__(self, folder, port):
        self.base = f"http://127.0.0.1:{port}"
        env = dict(os.environ, PLANNER_DB_PATH=os.path.join(folder, "demo.db"), PLANNER_MEDIA_DIR=os.path.join(folder, "media"), PLANNER_DISABLE_AI="1",
                   PLANNER_PUBLIC_URL="https://tabiema.example", PLANNER_ALLOW_PUBLIC_MEDIA="1")  # QR に手元のIPを出さない
        self.p = subprocess.Popen([sys.executable, "-m", "uvicorn", "server.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=env)
        for _ in range(100):
            try:
                self.api("GET", "/api/info")
                return
            except OSError:
                time.sleep(0.15)
        raise RuntimeError("サーバーが起動しない")

    def api(self, method, path, body=None, raw=None):
        data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/octet-stream" if raw is not None else "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())

    def stop(self):
        self.p.terminate()
        self.p.wait(10)


def new_page(browser, phone=False, cursor=True):
    size = {"width": 360, "height": 720} if phone else {"width": 1280, "height": 720}
    c = browser.new_context(viewport=size, device_scale_factor=1.25 if phone else 1.5, is_mobile=phone, has_touch=phone, locale="ja-JP", timezone_id="Asia/Tokyo")
    c.grant_permissions(["clipboard-read", "clipboard-write"])
    # Google のキーは使わない：地図は OpenStreetMap になる
    c.route("**/js/config.js", lambda r: r.fulfill(body='const CONFIG = { GOOGLE_MAPS_API_KEY: "" };', content_type="application/javascript"))
    if cursor:
        c.add_init_script(CURSOR)
    p = c.new_page()
    p.on("dialog", lambda d: d.accept())
    p.on("pageerror", lambda e: print("画面のエラー:", e))
    return p


def open_trip(page, srv, pid, query=""):
    page.goto(srv.base + "/" + query, wait_until="load")
    page.wait_for_function("typeof Projects !== 'undefined' && Projects.isServerMode()")
    page.evaluate("(id) => Projects.openProject(id)", pid)
    page.wait_for_selector("#hero-screen", state="hidden")
    page.evaluate("document.fonts.ready.then(() => 1)")
