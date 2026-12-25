# デモデータ（一時DB）を作る：python tools\intro_video\seed.py <作業フォルダ>
import json
import os
import shutil
import sys
import time

from playwright.sync_api import sync_playwright

import photos
from stage import Server, new_page, open_trip

work = sys.argv[1]
folder = os.path.join(work, "seed")
shutil.rmtree(folder, ignore_errors=True)  # このスクリプトが前に作ったものだけを作り直す
os.makedirs(folder)
STAY = {"kyoto-1": (90, 400), "kyoto-2": (90, 0), "kyoto-3": (60, 500), "kyoto-4": (90, 0), "kyoto-5": (60, 1500), "kyoto-6": (90, 800), "kyoto-7": (60, 0), "kyoto-8": (60, 1300)}
HOTEL = {"name": "京都タワーホテル", "price": 9000, "rating": 4.0, "lat": 34.9873, "lng": 135.7593, "placeId": None, "desc": "京都駅前の定番ホテル"}
TOKYO = {"name": "東京駅", "lat": 35.6812, "lng": 139.7671}


def plan(days, start="2027-01-09", hotel=None, first="06:45", region="京都"):
    return {"region": region, "customDest": None, "heroSeen": True, "startDate": start, "numDays": len(days), "activeDay": 0, "customSpots": [],
            "transport": {"out": None, "ret": None}, "origin": TOKYO,
            "days": [{"startTime": first if i == 0 else "09:00", "hotel": hotel if i == 0 else None,
                      "items": [{"spotId": f"kyoto-{n}", "stayMin": STAY[f"kyoto-{n}"][0], "cost": STAY[f"kyoto-{n}"][1], "travelMin": 0} for n in d]} for i, d in enumerate(days)]}


WISHES = [
    {"nickname": "さとう", "vibes": ["グルメ", "のんびり"], "transport": "電車・バス", "budget": "3〜5万円", "places": "伏見稲荷、錦市場で食べ歩き", "avoid": "長い階段"},
    {"nickname": "たなか", "vibes": ["絶景・自然", "写真映え", "グルメ"], "transport": "電車・バス", "places": "嵐山の竹林", "foods": "抹茶パフェ"},
    {"nickname": "すずき", "vibes": ["歴史・文化", "写真映え"], "transport": "徒歩中心", "places": "清水寺、二条城", "must": "夕方の祇園を歩きたい"},
]
CAPTIONS = {"IMG_0412": "行きの新幹線から富士山", "IMG_0418": "千本鳥居は朝がいい", "IMG_0431": "食べ歩きは3軒め", "IMG_0440": "舞台から見た雪景色", "IMG_0452": "灯りがともる時間",
            "IMG_0467": "竹の音だけが聞こえる", "IMG_0475": "池に映る金色", "IMG_0481": "石垣の大きさに驚く", "IMG_0490": "しめは抹茶パフェ"}
srv = Server(folder, 8140)
try:
    api = srv.api
    ids = {}

    def trip(key, name, p, status=None, wishes=()):
        r = api("POST", "/api/projects", {"plan": p})
        ids[key], ids[key + "_token"] = r["id"], r["shareToken"]
        api("PATCH", f"/api/projects/{r['id']}", {"name": name})
        for w in wishes:
            api("POST", f"/api/s/{r['shareToken']}/wishes", w)
        if status:
            api("PATCH", f"/api/projects/{r['id']}", {"status": status})

    trip("fukuoka", "福岡 屋台めぐり", dict(plan([[]], "2026-05-02"), region="福岡", origin=None))
    api("POST", f"/api/projects/{ids['fukuoka']}/archive", {"totalCost": 42000, "places": [
        {"name": "中洲屋台街", "category": "food", "region": "福岡", "lat": 33.5937, "lng": 130.4066, "cost": 2500, "memo": "20時を過ぎると混む"},
        {"name": "太宰府天満宮", "category": "sightseeing", "region": "福岡", "lat": 33.5216, "lng": 130.5350, "memo": "梅ヶ枝餅は焼きたてを"}]})
    api("PATCH", f"/api/projects/{ids['fukuoka']}", {"status": "done"})
    trip("past", "秋の京都 日帰り", dict(plan([[]], "2026-10-10"), origin=None))
    api("POST", f"/api/projects/{ids['past']}/archive", {"totalCost": 9800, "places": [
        {"name": "錦市場", "category": "food", "region": "京都", "lat": 35.0050, "lng": 135.7649, "cost": 1500, "stayMin": 60, "memo": "朝10時前が空いている"},
        {"name": "南禅寺", "category": "sightseeing", "region": "京都", "lat": 35.0113, "lng": 135.7944, "stayMin": 60, "memo": "水路閣のそばは人が少ない"},
        {"name": "鴨川デルタ", "category": "sightseeing", "region": "京都", "lat": 35.0299, "lng": 135.7724, "stayMin": 30, "memo": "飛び石を渡れる"}]})
    api("PATCH", f"/api/projects/{ids['past']}", {"status": "done"})

    trip("invite", "冬の京都", plan([[], []]), wishes=WISHES[:2])
    trip("propose", "冬の京都", plan([[], []]), wishes=WISHES)
    trip("vote", "冬の京都", plan([[], []], first="09:00"), wishes=WISHES)
    trip("plan", "冬の京都", plan([[1, 5, 2, 7], [4, 3, 6, 8]], first="06:45"), "decided", WISHES)
    trip("trip", "冬の京都", plan([[2, 5, 1, 7], [4, 3, 6, 8]], hotel=HOTEL), "decided", WISHES)
    trip("mem", "冬の京都", plan([[2, 5, 1, 7], [4, 3, 6, 8]], hotel=HOTEL), "decided", WISHES)
    trip("movie", "冬の京都", plan([[2, 5, 1, 7], [4, 3, 6, 8]], hotel=HOTEL), "done", WISHES)

    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pics = photos.make(b.new_page(), os.path.join(work, "photos"))
        # 投票用の案は、画面と同じ候補リストから作る
        pg = new_page(b, cursor=False)
        open_trip(pg, srv, ids["vote"])
        props = pg.evaluate("Collab.generateProposals()")["proposals"]
        api("PATCH", f"/api/projects/{ids['vote']}", {"status": "voting"})
        for who, n in (("さとう", 1), ("たなか", 0)):
            api("POST", f"/api/s/{ids['vote_token']}/vote", {"proposalId": props[n]["id"], "voterId": "seed-" + who, "nickname": who})
        ids["props"] = [p["id"] for p in props]
        # 往復の新幹線は、画面の計算をそのまま使う
        for key in ("trip", "mem", "movie"):
            open_trip(pg, srv, ids[key])
            pg.evaluate("""async () => {
              const o = buildTransportOptions().find((x) => x.method.startsWith("新幹線"));
              selectTransport("out", o); selectTransport("ret", o); ensureSegmentTravels(); saveState(); await Projects.flushSave(); }""")
        # 思い出と動画（オルゴールつき）
        for f in pics:
            with open(f, "rb") as fh:
                m = api("POST", f"/api/projects/{ids['movie']}/media?name={os.path.basename(f)}", raw=fh.read())
            api("PATCH", f"/api/media/{m['id']}", {"caption": CAPTIONS[os.path.basename(f)[:8]]})
        open_trip(pg, srv, ids["movie"])
        pg.evaluate("Projects.switchMode('memories')")
        pg.wait_for_selector('.mem [data-act="movie"]')
        if pg.locator('[data-act="confirm"]').count():
            pg.click('[data-act="confirm"]')
            pg.wait_for_timeout(500)
        pg.click('.mem [data-act="movie"]')
        pg.wait_for_selector(".mv-scene")
        pg.click('[data-mv="seconds"][data-v="30"]')
        pg.wait_for_timeout(800)
        pg.click('[data-mv="sound"][data-v="musicbox"]')
        pg.wait_for_timeout(1200)
        pg.click('[data-mv="render"]')
        t = time.time()
        pg.wait_for_function("Movie.state() && Movie.state().movie", timeout=180000)
        ids["movie_url"] = pg.evaluate("Movie.state().movie.url")
        print(f"旅の動画の書き出し {time.time() - t:.0f}秒")
        b.close()
    json.dump(ids, open(os.path.join(folder, "ids.json"), "w", encoding="utf-8"))
    import urllib.request
    with urllib.request.urlopen(srv.base + ids["movie_url"]) as r, open(os.path.join(work, "trip_movie.mp4"), "wb") as f:
        f.write(r.read())
finally:
    srv.stop()
print("準備できました")
