// ============================================================
// 旅行中ビュー（スマホの計画画面の上に出す「いま／つぎ」の駅名標と、見るだけの日程）
//  - 旅の期間中の、スマホの幅（767px まで）だけで表示する。PC・タブレットは計画用の画面のまま
//  - 時刻は計画（computeSchedule）から計算した予定で、実際の位置は使わない
//  - 国内旅行のアプリなので、端末の時差設定に関係なく日本時間で判定する
//  - 前半は画面に触らない計算だけ（tests/smoke_test.js で検証）、後半が描画
// 時刻はすべて「旅の初日 0:00（日本時間）からの分」で扱う。2日目の 9:00 は 1440 + 540
// ============================================================
const TripNow = (() => {
  const DAY = 1440;
  const JST_OFFSET_MS = 9 * 3600 * 1000;

  // ---------- 時刻 ----------
  // 初日 0:00（日本時間）からの経過分。出発日が未設定・不正なら null
  function tripMinute(startDate, nowMs) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(startDate || "");
    if (!m) return null;
    const day0 = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    return Math.floor((nowMs + JST_OFFSET_MS - day0) / 60000);
  }

  // ---------- 計画 → 立ち寄り先の列 ----------
  // 往路の到着点・スポット・その夜の宿・復路を、訪れる順に1本の列へ並べる。
  // { kind: "spot"|"gateway"|"hotel"|"home", dayIdx, name, lat, lng, placeId, leave, arrive, depart, by: { label, icon, gmode } }
  //   leave … ここへ向けて前の場所を出る時刻　spot のときは spotId, order（訪問順）, stay, cost も持つ
  function buildStops(s) {
    const stops = [];
    const last = s.days.length - 1;
    const { out, ret } = s.transport;
    s.days.forEach((day, di) => {
      const base = di * DAY;
      const outMin = di === 0 && out ? Number(out.durationMin) || 0 : 0;
      let cur = base + timeToMin(day.startTime);
      if (outMin > 0) {
        const at = out.arrive || {};
        stops.push({
          kind: "gateway", dayIdx: di, name: at.name || s.region, lat: at.lat, lng: at.lng,
          leave: cur, arrive: cur + outMin, depart: cur + outMin, by: transportLabel(out)
        });
        cur += outMin;
      }
      computeSchedule(day, outMin).forEach((t, i) => {
        const it = day.items[i];
        const spot = findSpot(it.spotId);
        const mode = (it.travel && it.travel.mode) || "transit";
        const def = TRAVEL_MODES[mode] || TRAVEL_MODES.transit;
        stops.push({
          kind: "spot", dayIdx: di, name: spot ? spot.name : "（削除されたスポット）",
          lat: spot ? spot.lat : null, lng: spot ? spot.lng : null, placeId: spot ? spot.placeId : null,
          spotId: it.spotId, order: i + 1, stay: it.stayMin, cost: it.cost,
          leave: cur, arrive: base + t.arrive, depart: base + t.depart,
          by: { label: def.label, icon: def.icon, gmode: { walk: "walking", car: "driving" }[mode] || "transit",
            price: mode === "walk" || !it.travel ? null : it.travel.price, approx: !it.travel || it.travel.source === "estimate" }
        });
        cur = base + t.depart;
      });
      // その夜の宿：計画には宿までの移動がないので、スポット間と同じ概算で出す（by.approx。費用の合計には入っていないので料金は出さない）
      const prev = stops[stops.length - 1];
      if (di < last && day.hotel && prev && prev.dayIdx === di) {
        const mode = defaultTravelMode(prev, day.hotel);
        const min = estimateModeOption(mode, prev, day.hotel).min;
        stops.push(Object.assign(hotelPlace(day.hotel), {
          dayIdx: di, cost: day.hotel.price, leave: cur, arrive: cur + min, depart: cur + min,
          by: { label: TRAVEL_MODES[mode].label, icon: TRAVEL_MODES[mode].icon, gmode: mode === "walk" ? "walking" : "transit", approx: true }
        }));
        cur += min;
      }
      // 復路：駅・空港へ移動 → 出発地へ（日程タイムラインの復路カードと同じ計算）
      if (di === last && ret && stops.length > 0) {
        const at = ret.arrive || {};
        const from = day.items.length > 0 ? findSpot(day.items[day.items.length - 1].spotId) : null;
        const lead = from && from.lat != null && at.lat != null ? estimateModeOption("transit", from, at).min : 30;
        stops.push({
          kind: "gateway", dayIdx: di, name: at.name || "駅・空港", lat: at.lat, lng: at.lng,
          leave: cur, arrive: cur + lead, depart: cur + lead,
          by: { label: TRAVEL_MODES.transit.label, icon: TRAVEL_MODES.transit.icon, gmode: "transit" }
        });
        cur += lead;
        const retMin = Number(ret.durationMin) || 0;
        if (retMin > 0) {
          const o = s.origin || {};
          stops.push({
            kind: "home", dayIdx: di, name: o.name || "出発地", lat: o.lat, lng: o.lng,
            leave: cur, arrive: cur + retMin, depart: cur + retMin, by: transportLabel(ret, true)
          });
        }
      }
    });
    return stops;
  }
  function hotelPlace(h) {
    return { kind: "hotel", name: h.name, lat: h.lat, lng: h.lng, placeId: h.placeId };
  }
  function transportLabel(t, isReturn) {
    const legs = (t.legs || []).map((l) => l.method);
    if (isReturn) legs.reverse();
    return { via: legs.length > 1 ? legs.join("→") : "", label: t.method, icon: t.icon || "commute", gmode: /車/.test(t.method || "") && !/電車|列車/.test(t.method) ? "driving" : "transit", price: t.price, approx: false };
  }

  // ---------- いまどこにいる予定か ----------
  // 旅の期間外・立ち寄り先が1つもないときは null（何も表示しない）
  // phase: ready  … その日の出発前　　moving … 移動中　　　　　staying … 滞在中
  //        evening … その日の予定が終わった　free … 今日は予定なし　done … 旅の予定がすべて終わった
  function locate(s, now) {
    if (now == null || now < 0) return null;
    const stops = buildStops(s);
    if (stops.length === 0) return null;
    // 最終日の予定が深夜まで延びていたら、帰り着くまでは旅行中とみなす
    const end = Math.max(s.days.length * DAY, stops[stops.length - 1].depart);
    if (now >= end) return null;

    const today = Math.floor(now / DAY);
    const i = stops.findIndex((x) => now < x.depart);
    const base = { now, today, dayIdx: Math.min(today, s.days.length - 1), progress: 0 };
    // その日の予定のあと：宿に着いたら、宿の手前にいた場所を last にする（宿までの経路の出発点）
    const tonight = (s.days[base.dayIdx] || {}).hotel;
    const night = (k) => {
      const planned = stops.some((x) => x.dayIdx === today) || (k >= 0 && stops[k].depart > today * DAY);
      return Object.assign(base, {
        phase: planned ? "evening" : "free",
        here: tonight ? hotelPlace(tonight) : null,
        last: planned ? stops[k >= 0 && stops[k].kind === "hotel" ? k - 1 : k] : null,
        next: i === -1 ? null : stops[i]
      });
    };
    // この先に予定がなくても、泊まる夜は宿を出す
    if (i === -1 && today < s.days.length - 1 && tonight) return night(stops.length - 1);
    if (i === -1) return Object.assign(base, { phase: "done", here: stops[stops.length - 1], next: null, progress: 1 });

    const stop = stops[i];
    const prev = i > 0 ? stops[i - 1] : null;
    if (now >= stop.arrive) {
      return Object.assign(base, { phase: "staying", dayIdx: stop.dayIdx, here: stop, next: stops[i + 1] || null });
    }
    const firstOfDay = !prev || prev.dayIdx !== stop.dayIdx;
    const from = firstOfDay ? startPoint(s, stop.dayIdx) : prev;
    if (now >= stop.leave) {
      return Object.assign(base, {
        phase: "moving", dayIdx: stop.dayIdx, here: from, next: stop,
        progress: (now - stop.leave) / (stop.arrive - stop.leave)
      });
    }
    // ここから先は、次の予定が始まるのを待っている時間
    if (stop.dayIdx === today) return Object.assign(base, { phase: "ready", here: from, next: stop });
    return night(i - 1);
  }
  // その日の出発点：初日は出発地（自宅）、2日目からは前夜の宿。分からなければ null
  function startPoint(s, dayIdx) {
    if (dayIdx > 0) {
      const h = s.days[dayIdx - 1].hotel;
      return h ? hotelPlace(h) : null;
    }
    return s.origin ? { kind: "home", name: s.origin.name, lat: s.origin.lat, lng: s.origin.lng } : null;
  }

  // ---------- Googleマップの経路リンク ----------
  // from を省くと、スマホの Googleマップでは現在地が出発点になる
  function routeUrl(from, to, gmode) {
    if (!to || to.lat == null || to.lng == null) return null;
    let url = "https://www.google.com/maps/dir/?api=1";
    if (from) {
      if (from.lat == null || from.lng == null) return null;
      url += `&origin=${from.lat},${from.lng}`;
    }
    url += `&destination=${to.lat},${to.lng}`;
    if (to.placeId) url += `&destination_place_id=${encodeURIComponent(to.placeId)}`;
    return url + `&travelmode=${gmode || "transit"}`;
  }

  // ---------- 文言 ----------
  // 今日から見た時刻：今日なら「9:30」、翌日なら「明日 9:30」、それより先は「10/12 9:30」
  function clock(s, min, today) {
    const d = Math.floor(min / DAY);
    const hm = minToTime(((min % DAY) + DAY) % DAY);
    if (d === today) return hm;
    if (d === today + 1) return `明日 ${hm}`;
    return `${dateLabel(s, d, false)} ${hm}`;
  }
  function dateLabel(s, dayIdx, withWeekday) {
    const d = new Date(Date.parse(s.startDate + "T00:00:00Z") + dayIdx * DAY * 60000);
    const md = `${d.getUTCMonth() + 1}/${d.getUTCDate()}`;
    return withWeekday ? `${md}（${"日月火水木金土"[d.getUTCDay()]}）` : md;
  }
  function remain(min) {
    return min > 0 ? `あと${fmtDuration(min)}` : "まもなく";
  }

  // 移動の所要時間。宿までは計画にない概算なので「約」を付ける
  function moveTime(stop) {
    return (stop.kind === "hotel" ? "約" : "") + fmtDuration(stop.arrive - stop.leave);
  }

  // 表示する文字とリンクを決める（描画はこの結果を並べるだけ）
  // bar は細いバーに出す1行分：{ label, time, verb, name, suffix, left }
  // { phase, focus: "here"|"next", day, here: {label,name,time,text,left}, next: {…,by,icon,dur}|null, progress, go, alt }
  function describe(s, now) {
    const at = locate(s, now);
    if (!at) return null;
    const { phase, here, next, today } = at;
    const v = {
      phase, focus: "here", dayIdx: at.dayIdx, progress: at.progress,
      day: `${at.dayIdx + 1}日目 ${dateLabel(s, at.dayIdx, true)}`,
      here: { label: "いまの予定", name: here ? here.name : "", time: "", text: "" },
      next: null, go: null, alt: null, bar: {}
    };
    if (next) {
      v.next = {
        label: next.kind === "home" ? "帰り先" : next.kind === "hotel" ? "つぎ・今夜の宿" : "つぎ", name: next.name,
        time: clock(s, next.arrive, today), text: next.kind === "hotel" ? "ごろ着" : "着",
        by: next.by.label, icon: next.by.icon, dur: moveTime(next)
      };
    }
    if (phase === "evening" || phase === "free") {
      // 次の予定は明日以降（この先に予定がなければ next は null）
      v.here = here
        ? { label: phase === "evening" ? "今日の予定は終わり・今夜の宿" : "今日は予定なし・今夜の宿", name: here.name, time: "", text: "" }
        : { label: "", message: true, name: phase === "evening" ? "今日の予定は終わりです" : "今日の予定は入っていません", time: "", text: "" };
      if (next) {
        v.here.time = clock(s, next.leave, today);
        v.here.text = "に出発";
        if (Math.floor(next.arrive / DAY) !== today) v.next.label = "つぎの予定";
      }
      v.bar = phase === "free" ? Object.assign({ label: "今日は予定なし" }, next && { time: v.here.time, verb: "発" })
        : here ? { label: "今夜の宿", name: here.name }
        : { time: v.here.time, verb: "発", name: next.name, suffix: "へ" };
    } else if (next && phase === "moving") {
      v.focus = "next";
      v.next.left = remain(next.arrive - now);
      v.bar = { time: v.next.time, verb: v.next.text, name: next.name, left: v.next.left };
      v.here = { label: "", name: here ? here.name : "", time: "", text: here ? "から移動中" : "移動中" };
    } else if (next && phase === "staying") {
      v.here.time = clock(s, here.depart, today);
      v.here.text = "に出発";
      v.here.left = remain(here.depart - now);
      v.bar = { time: v.here.time, verb: "発", name: next.name, suffix: "へ", left: v.here.left };
    } else if (next) { // ready
      v.here = { label: here ? "出発前" : "", name: here ? here.name : "出発前", message: !here, time: clock(s, next.leave, today), text: "に出発", left: remain(next.leave - now) };
      v.bar = { time: v.here.time, verb: "発", name: next.name, suffix: "へ", left: v.here.left };
    } else if (phase === "staying") {
      v.here.time = clock(s, here.depart, today);
      v.here.text = "まで";
      v.here.left = remain(here.depart - now);
      v.bar = { time: v.here.time, verb: "まで", name: here.name, left: v.here.left };
    } else {
      v.here = { label: `${s.days.length}日間の旅`, message: true, name: "予定はすべて終わりました", time: "", text: "" };
      v.bar = { label: "予定はすべて終わりました" };
    }
    // 経路：夜は宿まで、それ以外は次の場所まで。予定のない日と旅の終わりには出さない
    const night = phase === "evening" && here;
    const goal = night ? here : phase === "free" ? null : next;
    if (goal) {
      const from = phase === "evening" ? at.last : here;
      const gmode = night ? "transit" : next.by.gmode;
      const go = routeUrl(null, goal, gmode);
      if (go) v.go = { href: go, name: goal.name };
      const alt = from && routeUrl(from, goal, gmode);
      if (alt) v.alt = { href: alt, name: from.name };
    }
    return v;
  }

  // ---------- 1日分の一覧（スマホの「見るだけ」の日程） ----------
  // 行の並び：{ type: "start"|"move"|"stop"|"hotel", … , when: "past"|"now"|"" }。now が旅の期間外なら when は空
  function dayRows(s, dayIdx, now) {
    const stops = buildStops(s).filter((x) => x.dayIdx === dayIdx);
    const when = (from, to) => (now == null || now < 0 ? "" : now >= to ? "past" : now >= from ? "now" : "");
    const time = (min) => minToTime(min - dayIdx * DAY);
    const rows = [];
    if (stops.length > 0) {
      const from = startPoint(s, dayIdx);
      rows.push({ type: "start", time: time(stops[0].leave), name: from ? `${from.name}を出発` : "出発", when: when(stops[0].leave, stops[0].leave) });
    }
    stops.forEach((x) => {
      rows.push({
        type: "move", icon: x.by.icon, label: x.by.via || x.by.label, dur: moveTime(x),
        price: x.by.price ? `${x.by.approx ? "約" : ""}${yen(Number(x.by.price))}` : "", when: when(x.leave, x.arrive)
      });
      if (x.kind === "hotel") { rows.push(hotelRow(x, time(x.arrive), when(x.arrive, Math.max(x.arrive, (dayIdx + 1) * DAY)))); return; }
      rows.push({
        type: "stop", kind: x.kind, time: time(x.arrive), name: x.name, spotId: x.spotId || null, order: x.order || null,
        stay: x.kind === "spot" ? `${Number(x.stay) || 0}分` : "",
        cost: x.kind !== "spot" ? "" : x.cost === "" || x.cost == null || isNaN(x.cost) ? "未定" : yen(Number(x.cost)),
        when: when(x.arrive, x.depart)
      });
    });
    const hotel = dayIdx < s.days.length - 1 ? s.days[dayIdx].hotel : null;
    if (hotel && stops.length === 0) rows.push(hotelRow({ name: hotel.name, cost: hotel.price }, "", ""));
    return rows;
  }
  // 済んだ予定は畳む。先頭から続く「済み」の行と、残りの行に分ける
  // count は畳んだ中のスポットの数（駅・空港は数えない。残りの先頭の番号と合う）。まだ1つも済んでいなければ畳まない
  function foldPast(rows) {
    const i = rows.findIndex((r) => r.when !== "past");
    const past = i === -1 ? rows : rows.slice(0, i);
    const count = past.filter((r) => r.order).length;
    return count > 0 ? { past, rest: rows.slice(past.length), count } : { past: [], rest: rows, count: 0 };
  }
  function hotelRow(h, time, when) {
    return { type: "hotel", time, name: h.name, cost: h.cost == null ? "未定" : yen(Number(h.cost) || 0), when };
  }

  // ---------- 現在時刻 ----------
  // 動作確認用：URL に ?now=2026-10-10T13:20 を付けると、その日本時間から始まったものとして表示する
  let shiftMs = null;
  function nowMs() {
    if (shiftMs === null) {
      shiftMs = 0;
      const q = typeof location !== "undefined" ? /[?&]now=(\d{4}-\d{2}-\d{2})T(\d{2})(?::|%3A)(\d{2})/i.exec(location.search || "") : null;
      const t = q ? Date.parse(`${q[1]}T${q[2]}:${q[3]}:00+09:00`) : NaN;
      if (!isNaN(t)) shiftMs = t - Date.now();
    }
    return Date.now() + shiftMs;
  }

  // ---------- 描画 ----------
  let drawn = "";
  let timer = null;
  // いま使わないものを閉じておく
  //   sign … いま／つぎの詳しい表示　menu … 保存・画面の切り替え・行き先と日付　spots … 候補リスト　edit … 日程の編集
  const open = { sign: false, menu: false, spots: false, edit: false };
  let pastDay = null;   // 済んだ予定を開いている日（1日分だけ。日を切り替えると畳んだ状態に戻る）
  let seenState = null; // 直前に描いた旅。別の旅を開いたら、また閉じた状態から始める
  let wasOn = false;    // 直前に旅行中だったか（画面の幅は問わない）
  let toToday = false;  // 旅を開いてから、まだスマホの幅で描いていない（描くときに今日の日程を出す）
  let shownDay = null;  // スマホの幅で直前に「今日」として出した日。旅行中でなければ null

  function render(fromTimer) {
    const root = document.getElementById("trip-now");
    if (!root) return;
    if (!timer && typeof setInterval === "function") {
      timer = setInterval(() => render(true), 15000);
      // スマホを開き直したときは、次の更新を待たずに合わせる
      document.addEventListener("visibilitychange", () => { if (!document.hidden) render(true); });
      // 幅が変わったとき（スマホの向き・ウィンドウの大きさ）
      const mq = phoneQuery();
      if (mq && mq.addEventListener) mq.addEventListener("change", () => render(true));
    }
    const p = typeof Projects !== "undefined" && Projects.current ? Projects.current() : null;
    const finished = !!p && p.status === "done"; // 「旅を完了して記録」した旅には出さない
    const now = tripMinute(state.startDate, nowMs());
    const v = finished ? null : describe(state, now);
    const phone = isPhone();

    if (state !== seenState) {
      seenState = state;
      shownDay = null;
      toToday = true;
      pastDay = null;
      open.sign = open.menu = open.spots = open.edit = false;
    } else if (v && !wasOn && fromTimer !== true) {
      // 計画している途中で旅行中になった（当日の旅にスポットを足した等）：作業中の欄は閉じない
      open.menu = open.spots = open.edit = true;
      toToday = false;
    }
    wasOn = !!v;
    // 開いたとき・日付が変わったときは今日の日程を出す（別の日を見ているときは動かさない）
    const followToday = v && phone && state.activeDay !== v.dayIdx
      && (toToday || (shownDay !== null && shownDay !== v.dayIdx && state.activeDay === shownDay));
    if (!v) shownDay = null;
    else if (phone) shownDay = v.dayIdx;
    if (phone) toToday = false;

    draw(root, phone ? v : null);
    drawTable(phone && v ? now : null);
    if (followToday) { state.activeDay = v.dayIdx; renderAll(); }
  }
  function phoneQuery() {
    return typeof matchMedia === "function" ? matchMedia("(max-width: 767px)") : null;
  }
  function isPhone() {
    const mq = phoneQuery();
    return !!mq && mq.matches;
  }

  function draw(root, v) {
    const key = v ? JSON.stringify([v, open]) : "";
    if (key === drawn) return; // 変わらなければ触らない（操作中のフォーカスを保つ）
    drawn = key;
    if (document.body) {
      document.body.classList.toggle("trip-on", !!v);
      document.body.classList.toggle("trip-menu-open", !!v && open.menu);
      document.body.classList.toggle("trip-spots-open", !!v && open.spots);
      document.body.classList.toggle("trip-edit-open", !!v && open.edit);
    }
    setupToggle("trip-menu-btn", "menu", open.menu ? "close" : "tune", open.menu ? "閉じる" : "計画メニュー");
    setupToggle("trip-add-btn", "spots", open.spots ? "close" : "add_location_alt", open.spots ? "候補リストを閉じる" : "スポット・ホテル・交通を追加");
    setupToggle("trip-edit-btn", "edit", open.edit ? "check" : "edit", open.edit ? "編集を終える" : "編集");
    root.hidden = !v;
    if (!v) { root.innerHTML = ""; return; }
    const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.tn : null;
    root.dataset.phase = v.phase;
    root.dataset.focus = v.focus;
    root.dataset.open = String(open.sign);
    root.innerHTML = html(v);
    const toggle = root.querySelector(".tn-toggle");
    if (toggle) toggle.onclick = () => { open.sign = !open.sign; render(); };
    if (focused) { // 毎分の更新で、キーボードの位置を失わないようにする
      const el = root.querySelector(`[data-tn="${focused}"]`);
      if (el) el.focus({ preventScroll: true });
    }
  }
  function setupToggle(id, name, iconName, label) {
    const btn = document.getElementById(id);
    if (!btn) return;
    btn.innerHTML = `${icon(iconName)}${escapeHtml(label)}`;
    btn.setAttribute("aria-expanded", String(open[name]));
    btn.onclick = () => {
      open[name] = !open[name];
      render();
      const panel = name === "spots" && open.spots ? document.querySelector(".panel-spots") : null;
      if (panel && panel.scrollIntoView) panel.scrollIntoView({ block: "start", behavior: "smooth" });
    };
  }

  let drawnTable = "";
  function drawTable(now) {
    const table = document.getElementById("trip-table");
    if (!table) return;
    if (pastDay !== state.activeDay) pastDay = null;
    const markup = now == null ? "" : tableHtml(dayRows(state, state.activeDay, now));
    if (markup !== drawnTable) {
      drawnTable = markup;
      const focused = table.contains && table.contains(document.activeElement) ? document.activeElement.dataset.tt : null;
      table.hidden = !markup;
      table.innerHTML = markup;
      table.querySelectorAll("button[data-spot]").forEach((b) => { b.onclick = () => openSpotDetail(b.dataset.spot); });
      const hotel = table.querySelector("button[data-hotel]");
      if (hotel) hotel.onclick = () => openHotelDetail(state.days[state.activeDay].hotel);
      const fold = table.querySelector(".tt-fold-btn");
      if (fold) fold.onclick = () => { pastDay = pastDay === null ? state.activeDay : null; showPast(table); };
      showPast(table);
      if (focused) { // 時間が進んで行が作り直されても、キーボードの位置を失わない。畳まれた行にいたら開くボタンへ
        const same = Array.from(table.querySelectorAll("button")).find((b) => b.dataset.tt === focused);
        const to = same && !same.closest("[hidden]") ? same : fold;
        if (to) to.focus({ preventScroll: true });
      }
    } else showPast(table);
  }
  // 開閉は行を作り直さずに切り替える（読み上げソフトに、同じボタンの状態の変化として伝わる）
  function showPast(table) {
    const fold = table.querySelector(".tt-fold");
    if (!fold) return;
    const on = pastDay !== null;
    fold.classList.toggle("is-open", on);
    fold.querySelector("button").setAttribute("aria-expanded", String(on));
    table.querySelector("#trip-past").hidden = !on;
  }
  function tableHtml(rows) {
    const { past, rest, count } = foldPast(rows);
    const label = rest.length ? "済んだ予定" : "この日の予定はすべて済みました";
    return `<thead><tr><th scope="col">到着</th><th></th><th scope="col">行き先</th><th scope="col" class="tt-num">滞在</th><th scope="col" class="tt-num">費用</th></tr></thead>`
      + (count ? `<tbody><tr class="tt-fold${rest.length ? " has-next" : ""}"><td></td><td class="tt-rail">${icon("check")}</td><td colspan="3"><button type="button" class="tt-fold-btn" data-tt="past" aria-expanded="false" aria-controls="trip-past"><span>${label} <b>${count}件</b></span>${icon("expand_more")}</button></td></tr></tbody>`
        + `<tbody id="trip-past" hidden>${rowsHtml(past)}</tbody>` : "")
      + (rest.length || !count ? `<tbody>${rowsHtml(rest) || '<tr><td colspan="5" class="tt-empty">この日の予定はまだありません</td></tr>'}</tbody>` : "");
  }
  function rowsHtml(rows) {
    return rows.map((r) => {
      const cls = `tt-${r.type}${r.when ? ` is-${r.when}` : ""}`;
      if (r.type === "move") {
        const note = [r.label, r.dur, r.price].filter(Boolean).map(escapeHtml).join("　");
        return `<tr class="${cls}"><td></td><td class="tt-rail"></td><td colspan="3">${icon(r.icon)}${note}${r.when === "now" ? '<b class="tt-now">いま移動中</b>' : ""}</td></tr>`;
      }
      const mark = r.order ? `<span class="tt-order">${r.order}</span>` : r.type === "hotel" ? icon("hotel") : '<span class="tt-dot"></span>';
      const name = r.spotId
        ? `<button type="button" class="tt-name" data-spot="${escapeHtml(r.spotId)}" data-tt="${r.order}"><span>${escapeHtml(r.name)}</span></button>`
        : r.type === "hotel" ? `<button type="button" class="tt-name" data-hotel data-tt="hotel"><span>${escapeHtml(r.name)}</span></button>`
        : `<span class="tt-name">${escapeHtml(r.name)}</span>`;
      return `<tr class="${cls}"><td class="tt-time">${escapeHtml(r.time || "")}</td><td class="tt-rail">${mark}</td>`
        + (r.stay ? `<td>${name}</td><td class="tt-num">${escapeHtml(r.stay)}</td>` : `<td colspan="2">${name}</td>`)
        + `<td class="tt-num">${escapeHtml(r.cost || "")}</td></tr>`;
    }).join("");
  }

  // リンクの中の長い地名は途中で切る（正式な名前は「いま／つぎ」に出ている）
  function shorten(name) {
    const ch = Array.from(name);
    return ch.length > 13 ? ch.slice(0, 12).join("") + "…" : name;
  }
  function icon(name) {
    return `<span class="material-symbols-outlined" aria-hidden="true">${escapeHtml(name)}</span>`;
  }
  function html(v) {
    const { here, next } = v;
    const place = (cls, o) => {
      const parts = [
        o.time || o.text ? `<span>${o.time ? `<b class="tn-time">${escapeHtml(o.time)}</b>` : ""}${escapeHtml(o.text)}</span>` : "",
        o.left ? `<span>${escapeHtml(o.left)}</span>` : "",
        o.by ? `<span class="tn-by">${icon(o.icon)}${escapeHtml(o.by)} ${escapeHtml(o.dur)}</span>` : ""
      ].filter(Boolean).join(" ");
      return `
      <div class="tn-place ${cls}">
        ${o.label ? `<p class="tn-label">${escapeHtml(o.label)}</p>` : ""}
        ${o.name ? `<p class="tn-name${o.message ? " is-message" : o.name.length > 14 ? " is-long" : ""}">${escapeHtml(o.name)}</p>` : ""}
        ${parts ? `<p class="tn-when">${parts}</p>` : ""}
      </div>`;
    };
    const pct = Math.round(Math.min(Math.max(v.progress, 0), 1) * 1000) / 10;
    return `
      ${barHtml(v)}
      <div id="tn-detail" class="tn-detail">
      <div class="tn-sign">
        ${place("tn-here", here)}
        <div class="tn-line" aria-hidden="true"><span class="tn-track"><i class="tn-seal" style="left:${pct}%">今</i></span></div>
        ${next ? place("tn-next", next) : ""}
      </div>
      ${v.go || v.alt ? `<div class="tn-actions">
        ${v.go ? `<a class="tn-go" href="${escapeHtml(v.go.href)}" target="_blank" rel="noopener"><span>${escapeHtml(shorten(v.go.name))}への経路</span>${icon("directions")}</a>` : ""}
        ${v.alt ? `<a class="tn-alt" href="${escapeHtml(v.alt.href)}" target="_blank" rel="noopener">${escapeHtml(shorten(v.alt.name))}からの経路で見る</a>` : ""}
      </div>` : ""}
      </div>`;
  }
  // スマホの細いバー。押すと詳しい表示が開く。経路だけは開かなくても押せる
  function barHtml(v) {
    const b = v.bar;
    const text = open.sign
      ? `<span class="tn-bar-name">${escapeHtml(v.day)}</span>`
      : [
        b.label ? `<span class="tn-bar-label">${escapeHtml(b.label)}</span>` : "",
        b.time ? `<span class="tn-bar-when"><b>${escapeHtml(b.time)}</b>${escapeHtml(b.verb)}</span>` : "",
        b.name ? `<span class="tn-bar-place"><span class="tn-bar-name">${escapeHtml(b.name)}</span>${b.suffix || ""}</span>` : "",
        b.left ? `<span class="tn-bar-left">${escapeHtml(b.left)}</span>` : ""
      ].filter(Boolean).join(" ");
    return `
      <div class="tn-bar">
        <button type="button" class="tn-toggle" data-tn="toggle" aria-expanded="${open.sign}" aria-controls="tn-detail">
          <i class="tn-seal" aria-hidden="true">今</i>
          <span class="tn-bar-text">${text}</span>
          ${icon(open.sign ? "expand_less" : "expand_more")}
        </button>
        ${v.go && !open.sign ? `<a class="tn-bar-go" data-tn="go" href="${escapeHtml(v.go.href)}" target="_blank" rel="noopener" aria-label="${escapeHtml(v.go.name)}への経路" title="${escapeHtml(v.go.name)}への経路">${icon("directions")}</a>` : ""}
      </div>`;
  }

  return { tripMinute, buildStops, locate, describe, dayRows, foldPast, routeUrl, render };
})();
