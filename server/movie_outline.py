# ============================================================
# 動画の構成案（どの写真を、どの順で、何秒、どんな字幕で見せるか）
#  1) ルール：場所ごとに順番に選ぶ。「動画に使う」を付けた写真と、説明のある写真を優先する
#  2) Claude（キーがあって、画面で選んだとき）：写真を選び、短い字幕を付ける
#     送るのは場所の名前・撮影時刻・説明・ひとことの文字だけで、写真そのものは送らない
# どちらも同じ形の outline を返す。Claude が使えない・失敗したときは 1) に切り替わる
# ============================================================
import re
from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from . import ai

TITLE_SEC, DAY_SEC, END_SEC, PHOTO_SEC = 2.8, 2.4, 3.0, 2.8
MIN_SEC, MAX_SEC, MAX_SCENES, MAX_TOTAL = 1.2, 8.0, 60, 150
CAPTION_MAX = 40


def _text(v, n: int) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def first_sentence(text: str) -> str:
    """ひとことの最初の一文。長すぎる一文は字幕にしない（途中で切ると意味が変わるため）"""
    s = re.split(r"(?<=[。！？!?])|\n", (text or "").strip(), maxsplit=1)[0].strip()
    return s.rstrip("。") if len(s) <= CAPTION_MAX else ""


# ---------- 旅の情報（画面から受け取る） ----------
class Point(BaseModel):
    name: str
    lat: Optional[float] = None
    lng: Optional[float] = None
    order: Optional[int] = None


class Day(BaseModel):
    label: str
    points: list[Point] = []


class Place(BaseModel):
    key: str
    name: str
    day: int


class Trip(BaseModel):
    title: str
    region: str = ""
    dates: str = ""
    stampDate: str = ""
    facts: str = ""
    days: list[Day] = []
    places: list[Place] = []   # 見せる順


# ---------- 選ぶ ----------
def _seconds(a, b) -> float:
    try:
        return abs((datetime.fromisoformat(a["taken_at"]) - datetime.fromisoformat(b["taken_at"])).total_seconds())
    except (TypeError, ValueError):
        return 1e9


def _rank(group: list) -> list:
    """1つの場所の中での優先順：★ → 説明あり → 似た写真（20秒以内の連写）でないもの → 時間が散らばるように"""
    rest, out = list(group), []
    while rest:
        def score(m):
            far = min((_seconds(m, x) for x in out), default=1e9)
            return (bool(m["favorite"]), far > 20, bool(m["caption"]), min(far, 7200))
        best = max(rest, key=score)  # 同点なら撮影順で先のもの
        rest.remove(best)
        out.append(best)
    return out


def pick(groups: list, n: int) -> list:
    """場所ごとに1枚ずつ、順番に配る。★は枚数に余裕がなくても落とさない。→ 選んだ media の id"""
    ranked = [_rank(g) for g in groups if g]
    chosen = [m["id"] for g in ranked for m in g if m["favorite"]][:n]
    k = 0
    while len(chosen) < n and any(k < len(g) for g in ranked):
        layer = [g[k]["id"] for g in ranked if k < len(g) and g[k]["id"] not in chosen]
        room = n - len(chosen)
        if len(layer) > room:  # 全部の場所は入らないとき、旅の初めだけに偏らないよう間を空けて選ぶ
            layer = [layer[round(i * (len(layer) - 1) / max(1, room - 1))] for i in range(room)]
        chosen += list(dict.fromkeys(layer))
        k += 1
    return chosen


def build(trip: Trip, media: list, notes: dict, seconds: int, sound: str = "none", chosen: Optional[list] = None, captions: Optional[dict] = None) -> dict:
    """media は撮影順。場所の決まっていない写真は、★を付けたものだけ最後に入れる"""
    seconds = min(max(int(seconds), 15), 90)
    order = {p.key: i for i, p in enumerate(trip.places)}
    usable = [m for m in media if m["status"] == "ready" and (m["place_key"] in order or m["favorite"])]
    groups: dict = {}
    for m in usable:
        groups.setdefault(order.get(m["place_key"], len(order)), []).append(m)
    keys = sorted(groups)
    days = {trip.places[k].day for k in keys if k < len(order)}
    show_days = len(days) > 1
    fixed = TITLE_SEC + END_SEC + (DAY_SEC * len(days) if show_days else 0)
    n = max(1, round((seconds - fixed) / PHOTO_SEC))
    ids = set(chosen if chosen is not None else pick([groups[k] for k in keys], n))
    count = sum(1 for m in usable if m["id"] in ids)
    sec = round(min(max((seconds - fixed) / max(count, 1), 2.0), 3.6), 1)  # 写真が少なければ、短い動画にする

    scenes, last_day = [], None
    for k in keys:
        place = trip.places[k] if k < len(order) else None
        shown = [m for m in groups[k] if m["id"] in ids]
        if not shown:
            continue
        if place and show_days and place.day != last_day and place.day < len(trip.days):
            d = trip.days[place.day]
            scenes.append({"type": "day", "label": d.label, "points": [p.model_dump() for p in d.points], "sec": DAY_SEC})
            last_day = place.day
        for j, m in enumerate(shown):
            cap = (captions or {}).get(m["id"]) or m["caption"] or (first_sentence(notes.get(m["place_key"], "")) if j == 0 else "")
            scenes.append({
                "type": "photo", "mediaId": m["id"], "place": place.name if place and not place.key.startswith("day:") else "",
                "caption": _text(cap, CAPTION_MAX), "dayLabel": trip.days[place.day].label if place and place.day < len(trip.days) else "",
                "sec": sec if m["kind"] == "photo" else round(min(max(sec, 3.0), m["duration"] or 3.0), 1), "useAi": False,
            })
    photos = [m for m in usable if m["id"] in ids]
    if not photos:
        return {"scenes": []}
    # 表紙：★のうち横向き → 横向き → どれか（表紙の写真は、ほぼ正方形の窓に入る）
    cover = max(photos, key=lambda m: (m["kind"] == "photo", bool(m["favorite"]), (m["width"] or 0) >= (m["height"] or 0)))
    scenes.insert(0, {"type": "title", "mediaId": cover["id"], "sec": TITLE_SEC})
    scenes.append({"type": "end", "caption": _text(notes.get("trip", ""), 90), "facts": trip.facts, "sec": END_SEC})
    return clean({"title": trip.title, "region": trip.region, "dates": trip.dates, "stampDate": trip.stampDate, "sound": sound, "seconds": seconds, "scenes": scenes})


def clean(o: dict) -> dict:
    """画面で編集された構成を、描画できる形に整える（知らない項目・範囲の外の数字を落とす）"""
    out = {"title": _text(o.get("title"), 40) or "旅の思い出", "region": _text(o.get("region"), 20), "dates": _text(o.get("dates"), 60),
           "stampDate": _text(o.get("stampDate"), 20), "sound": "musicbox" if o.get("sound") == "musicbox" else "none",
           "seconds": int(o.get("seconds") or 45), "scenes": []}
    total = 0.0
    for s in (o.get("scenes") or [])[:MAX_SCENES]:
        kind = s.get("type")
        if kind not in ("title", "day", "photo", "end"):
            continue
        try:
            sec = round(min(max(float(s.get("sec") or PHOTO_SEC), MIN_SEC), MAX_SEC), 1)
        except (TypeError, ValueError):
            sec = PHOTO_SEC
        if total + sec > MAX_TOTAL:
            break
        total += sec
        c = {"type": kind, "sec": sec}
        if kind in ("title", "photo"):
            c["mediaId"] = _text(s.get("mediaId"), 40)
        if kind == "photo":
            c.update(place=_text(s.get("place"), 40), caption=_text(s.get("caption"), CAPTION_MAX), dayLabel=_text_keep(s.get("dayLabel")), useAi=bool(s.get("useAi")))
        if kind == "day":
            c["label"] = _text_keep(s.get("label"))
            c["points"] = [Point(**p).model_dump() for p in (s.get("points") or [])[:20] if isinstance(p, dict) and p.get("name")]
        if kind == "end":
            c.update(caption=_text(s.get("caption"), 90), facts=_text_keep(s.get("facts")))
        out["scenes"].append(c)
    return out


def _text_keep(v) -> str:
    # 「1日目　10/10（土）」の全角の空きは、描画で日付を分ける目印なので残す
    return str(v or "").replace("\n", " ").strip()[:60]


# ---------- Claude ----------
class DraftCut(BaseModel):
    media_id: str
    caption: str


class Draft(BaseModel):
    cuts: list[DraftCut]


def ask_claude(trip: Trip, media: list, notes: dict, n: int) -> tuple:
    """→ (選んだ id の集合, {id: 字幕})"""
    import anthropic

    names = {p.key: p for p in trip.places}
    lines = []
    for p in trip.places:
        rows = [m for m in media if m["place_key"] == p.key and m["status"] == "ready"]
        if not rows:
            continue
        lines.append(f"## {p.name}（{trip.days[p.day].label if p.day < len(trip.days) else ''}）" + (f"\nひとこと: {notes[p.key]}" if notes.get(p.key) else ""))
        for m in rows:
            bits = [f"id={m['id']}", "動画" if m["kind"] == "video" else "写真", "縦" if (m["height"] or 0) > (m["width"] or 0) else "横", (m["taken_at"] or "")[11:16]]
            lines.append("- " + " / ".join(b for b in bits if b) + (" / 本人が選んだ" if m["favorite"] else "") + (f" / 説明: {m['caption']}" if m["caption"] else ""))
    user = f"""# 旅
{trip.title}（{trip.dates}）
{"旅全体の感想: " + notes["trip"] if notes.get("trip") else ""}

# 写真の一覧（中身は見えない。分かるのは場所・時刻・説明だけ）
{chr(10).join(lines)}

# 頼みたいこと
縦の短い動画に使う {n} 枚を選び、字幕を付ける。
- 「本人が選んだ」ものは必ず入れる。場所が偏らないようにし、続けて撮った似た写真は1枚にする
- 字幕は18文字まで。説明・ひとことに書いてあることだけを、旅した本人の言葉づかいで短くする
- 書かれていない出来事・味・天気・気持ちを作らない。書くことがなければ空文字にする
- 地名は画面に別に出るので、字幕に入れない
"""
    response = anthropic.Anthropic().messages.parse(model=ai.MODEL, max_tokens=8000, messages=[{"role": "user", "content": user}], output_format=Draft)
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise RuntimeError("構成を取得できませんでした")
    ok = {m["id"] for m in media if m["place_key"] in names and m["status"] == "ready"}
    cuts = [c for c in response.parsed_output.cuts if c.media_id in ok][:n + 3]
    if not cuts:
        raise RuntimeError("使える写真が選ばれませんでした")
    return {c.media_id for c in cuts}, {c.media_id: _text(c.caption, CAPTION_MAX) for c in cuts if c.caption.strip()}


def make(trip: Trip, media: list, notes: dict, seconds: int, sound: str, use_ai: bool) -> tuple:
    """→ (outline, "claude" | "rules", 画面に出す注意)"""
    base = build(trip, media, notes, seconds, sound)
    if not use_ai or not base["scenes"]:
        return base, "rules", None
    if not ai.ai_configured():
        return base, "rules", "Claude の API キーがないため、決まったルールで作りました"
    n = sum(1 for s in base["scenes"] if s["type"] == "photo")
    try:
        chosen, captions = ask_claude(trip, media, notes, n)
        return build(trip, media, notes, seconds, sound, list(chosen), captions), "claude", None
    except Exception as e:  # noqa: BLE001 - 理由を画面に出してルールへ倒す
        return base, "rules", f"Claude を呼び出せなかったため、決まったルールで作りました（{type(e).__name__}）"
