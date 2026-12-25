// ============================================================
// 思い出（旅のあと）
//  - 写真と動画をまとめて入れると、撮影場所と時刻を日程と照らして、立ち寄り先ごとに振り分ける
//  - 振り分けは「候補」。ちがう写真は、路線図の駅へドラッグするか、選んで移す
//  - 見出しの路線図は電車の扉の上にある図の見立て：1つの駅が1つの立ち寄り先で、縦書きの駅名を押すとそこへ飛ぶ
//  - 前半は画面に触らない計算だけ（tests/smoke_test.js で検証）、後半が描画
// どこの写真かは placeKey で表す："i-…"＝日程項目の itemId ／ "hotel:0"＝1日目の宿 ／ "day:0"＝1日目の移動中など ／ null＝不明
// ============================================================
const Memories = (() => {
  const DAY = 1440;
  const NEAR_KM = 1.0;      // 撮影場所がこの距離までなら、その場所の写真とみなす
  const TIME_SLACK = 20;    // 場所が分からない写真で、予定の前後に許すずれ（分）
  const DAWN = 4 * 60;      // 午前4時までは前の日の続き

  // ---------- 立ち寄り先 ----------
  // [{ key, day, kind: "spot"|"hotel", order, name, lat, lng, arrive, depart, spotId }]（訪れる順。時刻は初日0:00からの分）
  function placesOf(s) {
    const stops = TripNow.buildStops(s);
    const out = [];
    s.days.forEach((d, di) => {
      stops.filter((x) => x.dayIdx === di && x.kind === "spot").forEach((x) => {
        const it = d.items[x.order - 1];
        out.push({ key: it.itemId, day: di, kind: "spot", order: x.order, name: x.name, lat: x.lat, lng: x.lng, arrive: x.arrive, depart: x.depart, spotId: x.spotId });
      });
      if (di < s.days.length - 1 && d.hotel) {
        // 宿は、着いてから翌朝の出発まで
        const h = stops.find((x) => x.dayIdx === di && x.kind === "hotel");
        const next = stops.find((x) => x.dayIdx === di + 1);
        const leave = next ? next.leave : (di + 1) * DAY + timeToMin(s.days[di + 1].startTime);
        out.push({ key: `hotel:${di}`, day: di, kind: "hotel", order: null, name: d.hotel.name, lat: d.hotel.lat, lng: d.hotel.lng, arrive: h ? h.arrive : (di * DAY) + 18 * 60, depart: leave });
      }
    });
    return out;
  }

  // ---------- 振り分け ----------
  // 撮影日時（日本時間）→ 初日0:00からの分
  function photoMinute(s, takenAt) {
    return takenAt ? TripNow.tripMinute(s.startDate, Date.parse(takenAt + "+09:00")) : null;
  }
  function gapMin(p, t) {
    return t < p.arrive ? p.arrive - t : t > p.depart ? t - p.depart : 0;
  }
  // → { placeKey, sortBy: "gps"|"time"|"day"|"none" }
  function guess(photo, places, s) {
    const t = photoMinute(s, photo.takenAt);
    if (photo.lat != null && photo.lng != null) {
      // 近い場所が2つ以上あるときは、距離と時刻のずれの両方が小さいほう
      const near = places.filter((p) => p.lat != null)
        .map((p) => ({ p, km: distanceKm(photo, p) })).filter((x) => x.km <= NEAR_KM)
        .map((x) => ({ p: x.p, cost: x.km / 0.3 + (t == null ? 0 : Math.min(gapMin(x.p, t), 360) / 60) }))
        .sort((a, b) => a.cost - b.cost);
      if (near.length) return { placeKey: near[0].p.key, sortBy: "gps" };
    } else if (t != null) {
      const hit = places.map((p) => ({ p, gap: gapMin(p, t) })).filter((x) => x.gap <= TIME_SLACK).sort((a, b) => a.gap - b.gap)[0];
      if (hit) return { placeKey: hit.p.key, sortBy: "time" };
    }
    // どの場所とも合わない：その日の「移動中など」。旅の期間の外なら不明のまま
    const day = t == null ? -1 : Math.floor((t - DAWN) / DAY);
    if (t != null && t >= 0 && day < s.days.length) return { placeKey: `day:${Math.max(day, 0)}`, sortBy: "day" };
    return { placeKey: null, sortBy: "none" };
  }

  // ---------- 並べ方 ----------
  // 日ごと → 場所ごとにまとめる。日程から消えた場所の写真は「不明」に戻して見せる（保存データは変えない）
  function groupByPlace(list, places, s) {
    const known = new Set(places.map((p) => p.key).concat(s.days.map((_, i) => `day:${i}`)));
    const at = (key) => list.filter((m) => m.placeKey === key);
    return {
      unknown: list.filter((m) => !m.placeKey || !known.has(m.placeKey)),
      days: s.days.map((_, di) => ({
        day: di,
        places: places.filter((p) => p.day === di).map((p) => Object.assign({}, p, { media: at(p.key) })),
        moving: at(`day:${di}`)
      }))
    };
  }

  function dayLabel(s, di) {
    const d = new Date(Date.parse(s.startDate + "T00:00:00Z") + di * DAY * 60000);
    if (isNaN(d)) return `${di + 1}日目`;
    return `${di + 1}日目　${d.getUTCMonth() + 1}/${d.getUTCDate()}（${"日月火水木金土"[d.getUTCDay()]}）`;
  }
  function dateSpan(s) {
    const f = (ds, year) => `${year ? `${ds.slice(0, 4)}年` : ""}${Number(ds.slice(5, 7))}月${Number(ds.slice(8, 10))}日`;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(s.startDate || "")) return "";
    const end = new Date(Date.parse(s.startDate + "T00:00:00Z") + (s.days.length - 1) * DAY * 60000).toISOString().slice(0, 10);
    return s.days.length === 1 ? f(s.startDate, true) : `${f(s.startDate, true)} – ${f(end, end.slice(0, 4) !== s.startDate.slice(0, 4))}`;
  }

  // ============================================================
  // ここから描画
  // ============================================================
  let pid = null;
  let data = null;              // { media, notes, can }
  let visible = false;
  let error = "";
  let up = null;                // 追加中：{ done, total, failed: [{name, why}] }
  const sel = new Set();        // 選んでいる写真
  let picking = false;          // スマホ：押すと選ぶ状態
  let openId = null;            // 大きく見ている写真
  let map = null, mapLayer = null, pollTimer = null;
  let stale = false;            // 入力中で描き直しを見送った

  const $ = (id) => document.getElementById(id);
  const esc = (v) => escapeHtml(v == null ? "" : String(v));
  const icon = (name) => `<span class="material-symbols-outlined" aria-hidden="true">${name}</span>`;
  const toast = (msg, action) => showSnackbar(msg, action);
  const root = () => $("memories-view");
  const byId = (id) => data.media.find((m) => m.id === id);
  const places = () => placesOf(state);

  async function show() {
    visible = true;
    const p = Projects.current();
    if (!p) return;
    if (pid !== p.id) { pid = p.id; data = null; sel.clear(); picking = false; openId = null; up = null; }
    render();
    await load();
  }
  function hide() {
    visible = false;
    clearTimeout(pollTimer);
    closeBox();
    if (typeof Movie !== "undefined") Movie.leave();
  }

  async function load() {
    const id = pid;
    try {
      const r = await Api.get(`/api/projects/${id}/memories`);
      if (id !== pid) return;
      data = r;
      error = "";
      await sortNew();
    } catch (e) { error = e.message; }
    if (!visible || id !== pid) return;
    render();
    clearTimeout(pollTimer); // 動画の変換が終わるまで見に行く
    if (data && data.media.some((m) => m.status === "processing")) pollTimer = setTimeout(load, 3000);
  }

  // まだ振り分けていないものに候補を付けて保存する
  async function sortNew() {
    const fresh = data.media.filter((m) => m.status === "ready" && !m.sortBy);
    if (!fresh.length) return;
    const ps = places();
    await saveSort(fresh.map((m) => Object.assign({ id: m.id, confirmed: false }, guess(m, ps, state))));
  }
  async function saveSort(items) {
    if (Projects.flushSave) await Projects.flushSave(); // 写真の目印（itemId）を計画のほうにも必ず残す
    data.media = await Api.put(`/api/projects/${pid}/media/sort`, { items });
  }

  // ---------- 写真の追加 ----------
  async function addFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length || up) return;
    if (!data || !data.can.photos) { toast("写真の処理に必要な Pillow が入っていません。READMEの「依存パッケージ」を見てください"); return; }
    const id = pid;
    const job = up = { done: 0, total: files.length, failed: [], same: 0 };
    render();
    const queue = files.slice();
    const worker = async () => {
      for (let f = queue.shift(); f; f = queue.shift()) {
        try {
          const res = await fetch(`/api/projects/${id}/media?name=${encodeURIComponent(f.name)}`, { method: "POST", body: f, headers: { "Content-Type": "application/octet-stream" } });
          const j = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(typeof j.detail === "string" ? j.detail : `HTTP ${res.status}`);
          if (j.duplicate) job.same++;
        } catch (e) { job.failed.push({ name: f.name, why: e.message === "Failed to fetch" ? "サーバーに届きませんでした" : e.message }); }
        job.done++;
        drawProgress();
      }
    };
    await Promise.all([worker(), worker(), worker()]);
    up = null;
    if (id !== pid) return;
    await load();
    const added = job.total - job.failed.length - job.same;
    toast([added ? `${added}件を追加しました` : "", job.same ? `${job.same}件はすでに入っています` : "", job.failed.length ? `${job.failed.length}件は追加できませんでした` : ""].filter(Boolean).join("。"));
    if (job.failed.length) showFailed(job.failed);
  }
  function drawProgress() {
    const el = $("mem-progress");
    if (!el || !up) return;
    el.querySelector("i").style.width = `${Math.round(up.done / up.total * 100)}%`;
    el.querySelector("span").textContent = `${up.done} / ${up.total}件`;
  }
  function showFailed(list) {
    const el = $("mem-failed");
    if (!el) return;
    el.hidden = false;
    el.innerHTML = `<p>追加できなかったファイル</p><ul>${list.slice(0, 8).map((f) => `<li><b>${esc(f.name)}</b>${esc(f.why)}</li>`).join("")}${list.length > 8 ? `<li>ほか${list.length - 8}件</li>` : ""}</ul>`;
  }

  // ---------- 画面全体 ----------
  function render() {
    const el = root();
    if (!el || !visible || (typeof Movie !== "undefined" && Movie.active())) return; // 動画の編集中は、その画面を上書きしない
    const view = el.querySelector(".mem");
    const keep = document.activeElement && el.contains(document.activeElement) && document.activeElement.matches("textarea, input") ? document.activeElement : null;
    if (keep && view) { stale = true; return; } // 書いている途中の文字を消さない（書き終わったら描き直す）
    stale = false;
    if (error && !data) { el.innerHTML = `<div class="mem"><p class="mem-empty">思い出を読み込めませんでした。${esc(error)}</p></div>`; return; }
    if (!data) { el.innerHTML = '<div class="mem"><p class="mem-empty">読み込んでいます…</p></div>'; return; }
    const ps = places();
    const g = groupByPlace(data.media, ps, state);
    el.innerHTML = `
      <div class="mem${picking || sel.size ? " is-picking" : ""}">
        ${headHtml(ps)}
        ${ps.length ? lineHtml(g) : ""}
        ${reviewHtml()}
        <div class="mem-body">
          <div class="mem-album">${albumHtml(g)}</div>
          <aside class="mem-side"><div id="mem-map" class="mem-map" aria-label="写真の地図"></div></aside>
        </div>
        ${pickBarHtml()}
      </div>`;
    wire(el);
    drawMap(g);
  }

  function headHtml(ps) {
    const p = Projects.current();
    const n = data.media.length;
    const spots = ps.filter((x) => x.kind === "spot").length;
    const facts = [dateSpan(state), `${spots}か所`, n ? `写真と動画 ${n}` : ""].filter(Boolean);
    return `
      <header class="mem-head">
        ${stampSvg(state.region, state.startDate)}
        <div class="mem-title">
          <h2>${esc(p.name)}</h2>
          <p class="mem-facts">${facts.map((f) => `<span>${esc(f)}</span>`).join("")}</p>
        </div>
        <div class="mem-actions">
          ${p.status === "done" ? "" : `<button type="button" class="btn btn-outline" data-act="finish">${icon("verified")}旅を完了して記録</button>`}
          ${n && typeof Movie !== "undefined" ? `<button type="button" class="btn btn-outline" data-act="movie">${icon("movie")}動画をつくる</button>` : ""}
          <button type="button" class="btn btn-filled" data-act="add"${up ? " disabled" : ""}>${icon("add_photo_alternate")}写真を追加</button>
          <input type="file" id="mem-file" multiple accept="image/*,video/*,.heic,.heif" hidden>
        </div>
        ${up ? `<div id="mem-progress" class="mem-progress" role="status"><i style="width:${Math.round(up.done / up.total * 100)}%"></i><span>${up.done} / ${up.total}件</span></div>` : ""}
        <textarea class="mem-note mem-trip-note" data-note="trip" rows="1" maxlength="1000" aria-label="旅の感想" placeholder="どんな旅だった？">${esc(data.notes.trip)}</textarea>
      </header>
      <div id="mem-failed" class="mem-failed" hidden></div>`;
  }

  // 記念スタンプ：行き先と初日の日付
  function stampSvg(region, date) {
    const name = Array.from(region || "旅").slice(0, 6).join("");
    const size = name.length <= 2 ? 34 : name.length <= 4 ? 25 : 18;
    const d = /^\d{4}-\d{2}-\d{2}$/.test(date || "") ? date.replace(/-0?/g, ".") : "";
    return `
      <div class="mem-stamp"><svg viewBox="0 0 120 120" role="img" aria-label="${esc(name)} ${esc(d)} の記念スタンプ">
        <g fill="none" stroke="currentColor"><circle cx="60" cy="60" r="55" stroke-width="3.5"/><circle cx="60" cy="60" r="48.5" stroke-width="1.2"/><path d="M14.5 77h91" stroke-width="1.2"/></g>
        <path d="M22 45l16-15 9 8 14-16 14 17 8-7 15 13z" fill="currentColor" opacity=".92"/>
        <text x="60" y="${68 + (size > 30 ? 3 : 0)}" font-size="${size}" text-anchor="middle" class="mem-stamp-name">${esc(name)}</text>
        <text x="60" y="92" font-size="12.5" text-anchor="middle" class="mem-stamp-date">${esc(d)}</text>
      </svg></div>`;
  }

  // 路線図：1駅＝1か所。写真がある駅は塗り、ない駅は白丸
  function lineHtml(g) {
    const stop = (p) => `
      <li><button type="button" class="ml-stop${p.media.length ? " has" : ""}" data-go="${esc(p.key)}" data-drop="${esc(p.key)}">
        <i class="ml-dot">${p.kind === "hotel" ? icon("hotel") : p.order}</i>
        <span class="ml-name">${esc(shorten(p.name))}</span>
        <span class="ml-count">${p.media.length || ""}</span>
      </button></li>`;
    return `
      <nav class="mem-line" aria-label="立ち寄り先">
        ${g.days.map((d) => `
          <section><h3>${esc(dayLabel(state, d.day))}</h3>
          <ol>${d.places.map(stop).join("")}${d.moving.length || !d.places.length ? `
            <li><button type="button" class="ml-stop ml-move${d.moving.length ? " has" : ""}" data-go="day:${d.day}" data-drop="day:${d.day}"><i class="ml-dot">${icon("commute")}</i><span class="ml-name">移動中など</span><span class="ml-count">${d.moving.length || ""}</span></button></li>` : ""}</ol></section>`).join("")}
      </nav>`;
  }
  function shorten(name) {
    const ch = Array.from(name);
    return ch.length > 9 ? ch.slice(0, 8).join("") + "…" : name;
  }

  function reviewHtml() {
    const todo = data.media.filter((m) => m.status === "ready" && !m.confirmed && m.placeKey);
    if (!todo.length) return "";
    return `
      <div class="mem-review">
        <p><b>${todo.length}件を仮に振り分けました。</b>ちがう写真は、<span class="pc-only">上の駅へドラッグするか、</span>選んで移せます。</p>
        <button type="button" class="btn btn-outline btn-sm" data-act="confirm">${icon("check")}この振り分けでよい</button>
      </div>`;
  }

  function albumHtml(g) {
    if (!data.media.length) {
      return `
        <button type="button" class="mem-drop" data-act="add">
          <b>旅の写真を、まとめてここへ</b>
          <span>撮影した場所と時刻から、立ち寄り先ごとに並べます。JPEG・PNG・HEIC と動画（60秒まで）。</span>
          <span class="mem-drop-note">アプリに残るのは長辺2048pxの控えです。元の写真は消さずに残してください。</span>
        </button>`;
    }
    const unknown = g.unknown.length ? `
      <section class="mem-place mem-unknown" id="mem-at-unknown">
        <header><h4>場所の分からない写真</h4><p class="mem-when">撮影した日時と場所が、日程と合いませんでした。選んで移してください</p></header>
        ${photosHtml(g.unknown)}
      </section>` : "";
    return unknown + g.days.map((d) => `
      <section class="mem-day">
        <h3>${esc(dayLabel(state, d.day))}</h3>
        ${d.places.map(placeHtml).join("")}
        ${d.moving.length ? placeHtml({ key: `day:${d.day}`, name: "移動中など", media: d.moving, kind: "moving" }) : ""}
      </section>`).join("");
  }
  function placeHtml(p) {
    const when = p.kind === "spot" ? `${minToTime(p.arrive % DAY)}–${minToTime(p.depart % DAY)}` : "";
    const note = data.notes[p.key] || "";
    return `
      <section class="mem-place${p.media.length ? "" : " is-empty"}" id="mem-at-${esc(p.key)}" data-drop="${esc(p.key)}">
        <header>
          <h4>${p.order ? `<i>${p.order}</i>` : p.kind === "hotel" ? `<i class="is-icon">${icon("hotel")}</i>` : ""}${esc(p.name)}</h4>
          ${when ? `<p class="mem-when" title="計画の時刻">${when}</p>` : ""}
          <textarea class="mem-note" data-note="${esc(p.key)}" rows="1" maxlength="1000" aria-label="${esc(p.name)}のひとこと" placeholder="ひとこと">${esc(note)}</textarea>
        </header>
        ${p.media.length ? photosHtml(p.media) : ""}
      </section>`;
  }
  const SORT_LABEL = { gps: "場所から", time: "時刻から", day: "日付だけ" };
  function photosHtml(list) {
    return `<div class="mem-photos">${list.map((m) => {
      if (m.status !== "ready") {
        return `<div class="mem-photo is-wait" style="--r:1"><span>${m.status === "processing" ? "動画を変換しています…" : esc(m.error || "追加できませんでした")}</span>${m.status === "error" ? `<button type="button" class="btn btn-sm btn-outline" data-remove="${esc(m.id)}">消す</button>` : ""}</div>`;
      }
      const r = Math.min(Math.max((m.width || 4) / (m.height || 3), 0.5), 2.4);
      const on = sel.has(m.id);
      const tag = !m.confirmed && SORT_LABEL[m.sortBy] ? `<em>${SORT_LABEL[m.sortBy]}</em>` : "";
      return `
        <figure class="mem-photo${on ? " is-on" : ""}" style="--r:${r.toFixed(3)}" data-id="${esc(m.id)}" draggable="true">
          <a class="mem-open" href="${esc(m.display)}" data-open="${esc(m.id)}" draggable="false" aria-label="${esc(m.caption || m.name || "写真")}を大きく見る"><img src="${esc(m.thumb)}" alt="${esc(m.caption)}" loading="lazy" draggable="false"></a>
          <button type="button" class="mem-check" data-pick="${esc(m.id)}" aria-pressed="${on}" aria-label="この写真を選ぶ">${icon("check")}</button>
          ${m.kind === "video" ? `<span class="mem-clip">${icon("play_arrow")}${Math.round(m.duration || 0)}秒</span>` : ""}
          ${m.favorite ? `<span class="mem-star" title="動画に優先して使う">${icon("star")}</span>` : ""}
          ${tag}
          ${m.caption ? `<figcaption>${esc(m.caption)}</figcaption>` : ""}
        </figure>`;
    }).join("")}</div>`;
  }

  function placeOptions(current) {
    const ps = places();
    return `<option value="">場所が分からない</option>` + state.days.map((_, di) => `
      <optgroup label="${esc(dayLabel(state, di))}">${ps.filter((p) => p.day === di).map((p) => `<option value="${esc(p.key)}"${p.key === current ? " selected" : ""}>${p.order ? `${p.order}. ` : ""}${esc(p.name)}</option>`).join("")}
      <option value="day:${di}"${current === `day:${di}` ? " selected" : ""}>移動中など</option></optgroup>`).join("");
  }
  function pickBarHtml() {
    if (!data.media.length) return "";
    if (!sel.size) return `<button type="button" class="mem-pick-start btn btn-outline btn-sm" data-act="pick">${picking ? "選ぶのをやめる" : "写真を選ぶ"}</button>`;
    return `
      <div class="mem-pickbar" role="toolbar" aria-label="選んだ写真の操作">
        <b>${sel.size}件</b>
        <select id="mem-move" aria-label="移す先">${placeOptions("")}</select>
        <button type="button" class="btn btn-filled btn-sm" data-act="move">移す</button>
        <button type="button" class="btn btn-outline btn-sm" data-act="star">${icon("star")}動画に使う</button>
        <button type="button" class="btn btn-text-danger btn-sm" data-act="remove">消す</button>
        <button type="button" class="icon-btn" data-act="clear" aria-label="選択をやめる">${icon("close")}</button>
      </div>`;
  }

  // ---------- 操作 ----------
  function wire(el) {
    el.onclick = onClick;
    const file = $("mem-file");
    if (file) file.onchange = () => { addFiles(file.files); file.value = ""; };
    el.querySelectorAll("textarea[data-note]").forEach((t) => {
      const fit = () => { t.style.height = "auto"; t.style.height = `${t.scrollHeight}px`; };
      fit();
      t.oninput = fit;
      t.onchange = () => saveNote(t.dataset.note, t.value);
      t.onblur = () => { if (stale) setTimeout(render, 400); }; // すぐ描き直すと、次に押したボタンが消えてしまう
    });
    // 写真のドラッグ（場所の移動）と、ファイルのドロップ（追加）
    el.ondragstart = (e) => {
      const f = e.target.closest && e.target.closest(".mem-photo[data-id]");
      if (!f) return;
      const ids = sel.has(f.dataset.id) ? Array.from(sel) : [f.dataset.id];
      e.dataTransfer.setData("text/x-tabiema", ids.join(","));
      e.dataTransfer.effectAllowed = "move";
      el.firstElementChild.classList.add("is-dragging");
    };
    el.ondragend = () => { el.firstElementChild.classList.remove("is-dragging"); mark(null); };
    el.ondragover = (e) => {
      const files = Array.from(e.dataTransfer.types).includes("Files");
      const target = files ? null : e.target.closest("[data-drop]");
      if (!files && !target) return mark(null);
      e.preventDefault();
      mark(target);
    };
    el.ondrop = (e) => {
      const ids = e.dataTransfer.getData("text/x-tabiema");
      const target = e.target.closest("[data-drop]");
      mark(null);
      if (e.dataTransfer.files && e.dataTransfer.files.length) { e.preventDefault(); addFiles(e.dataTransfer.files); return; }
      if (ids && target) { e.preventDefault(); move(ids.split(","), target.dataset.drop); }
    };
  }
  function mark(target) {
    root().querySelectorAll(".is-over").forEach((x) => { if (x !== target) x.classList.remove("is-over"); });
    if (target) target.classList.add("is-over");
  }

  function onClick(e) {
    const b = e.target.closest("[data-act], [data-go], [data-open], [data-pick], [data-remove]");
    if (!b) return;
    if (b.dataset.open) e.preventDefault();
    if (b.dataset.pick || (b.dataset.open && picking)) { togglePick(b.dataset.pick || b.dataset.open); return; }
    if (b.dataset.open) { openBox(b.dataset.open); return; }
    if (b.dataset.remove) { remove([b.dataset.remove]); return; }
    if (b.dataset.go) {
      const t = $(`mem-at-${b.dataset.go}`);
      if (t) t.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
      return;
    }
    const act = b.dataset.act;
    if (act === "add") $("mem-file").click();
    else if (act === "finish") History.archiveCurrent().then(() => { if (visible) render(); });
    else if (act === "movie") Movie.enter();
    else if (act === "confirm") confirmAll();
    else if (act === "pick") { picking = !picking; render(); }
    else if (act === "clear") { sel.clear(); picking = false; render(); }
    else if (act === "move") move(Array.from(sel), $("mem-move").value || null);
    else if (act === "star") star(Array.from(sel));
    else if (act === "remove") remove(Array.from(sel));
  }
  function togglePick(id) {
    if (sel.has(id)) sel.delete(id); else sel.add(id);
    const y = scroller().scrollTop;
    render();
    scroller().scrollTop = y;
  }
  // PC は画面の中、スマホはページ全体がスクロールする
  function scroller() {
    const el = root();
    return el.scrollHeight > el.clientHeight + 2 && getComputedStyle(el).overflowY === "auto" ? el : document.scrollingElement || document.documentElement;
  }
  async function run(fn, failMsg) {
    const y = scroller().scrollTop;
    try { await fn(); } catch (e) { toast(`${failMsg}：${e.message}`); }
    render();
    scroller().scrollTop = y;
  }
  function move(ids, key) {
    return run(async () => {
      await saveSort(ids.map((id) => ({ id, placeKey: key, sortBy: "manual", confirmed: true })));
      ids.forEach((id) => sel.delete(id));
      const p = places().find((x) => x.key === key);
      toast(`${ids.length}件を「${p ? p.name : key ? "移動中など" : "場所の分からない写真"}」へ移しました`);
    }, "移せませんでした");
  }
  function confirmAll() {
    return run(async () => {
      await saveSort(data.media.filter((m) => m.status === "ready" && !m.confirmed && m.placeKey).map((m) => ({ id: m.id, placeKey: m.placeKey, sortBy: m.sortBy, confirmed: true })));
    }, "保存できませんでした");
  }
  function star(ids) {
    const on = ids.some((id) => !byId(id).favorite); // 1つでも付いていなければ全部に付ける
    return run(async () => {
      for (const id of ids) Object.assign(byId(id), await Api.patch(`/api/media/${id}`, { favorite: on }));
      sel.clear();
      toast(on ? "動画に優先して使います" : "優先をはずしました");
    }, "保存できませんでした");
  }
  function remove(ids) {
    if (!confirm(`${ids.length}件をアプリから消します。元に戻せません。よろしいですか？`)) return null;
    return run(async () => {
      for (const id of ids) {
        await Api.del(`/api/media/${id}`);
        data.media = data.media.filter((m) => m.id !== id);
        sel.delete(id);
      }
      closeBox();
    }, "消せませんでした");
  }
  async function saveNote(key, text) {
    try {
      const r = await Api.put(`/api/projects/${pid}/notes`, { placeKey: key, text });
      if (r.text) data.notes[key] = r.text; else delete data.notes[key];
    } catch (e) { toast(`ひとことを保存できませんでした：${e.message}`); }
  }

  // ---------- 大きく見る ----------
  function box() {
    let d = $("mem-box");
    if (d) return d;
    d = document.createElement("dialog");
    d.id = "mem-box";
    d.className = "mem-box";
    document.body.appendChild(d);
    d.addEventListener("close", () => { openId = null; d.innerHTML = ""; if (visible) render(); });
    d.addEventListener("click", (e) => { if (e.target === d) d.close(); });
    d.addEventListener("keydown", (e) => {
      if (e.target.matches("input, select, video")) return;
      if (e.key === "ArrowRight") step(1);
      if (e.key === "ArrowLeft") step(-1);
    });
    return d;
  }
  function openBox(id) {
    const m = byId(id);
    if (!m) return;
    openId = id;
    const d = box();
    const when = m.takenAt ? m.takenAt.replace(/^(\d+)-0?(\d+)-0?(\d+)T0?(\d+):(\d+).*/, "$1年$2月$3日 $4:$5") : "撮影日時なし";
    d.innerHTML = `
      <div class="mb-photo">
        ${m.kind === "video" ? `<video src="${esc(m.clip)}" poster="${esc(m.display)}" controls playsinline></video>` : `<img src="${esc(m.display)}" alt="${esc(m.caption)}">`}
        <button type="button" class="icon-btn mb-prev" data-step="-1" aria-label="前の写真">${icon("chevron_left")}</button>
        <button type="button" class="icon-btn mb-next" data-step="1" aria-label="次の写真">${icon("chevron_right")}</button>
      </div>
      <form method="dialog" class="mb-side">
        <button class="icon-btn mb-close" aria-label="閉じる">${icon("close")}</button>
        <p class="mem-when">${esc(when)}</p>
        <label class="field"><span>場所</span><select id="mb-place">${placeOptions(m.placeKey)}</select></label>
        <label class="field"><span>説明<small>動画の字幕にも使います</small></span><input type="text" id="mb-caption" maxlength="200" value="${esc(m.caption)}"></label>
        <label class="mb-star"><input type="checkbox" id="mb-star"${m.favorite ? " checked" : ""}>動画に優先して使う</label>
        <button type="button" class="btn btn-text-danger btn-sm" id="mb-remove">${icon("delete")}アプリから消す</button>
      </form>`;
    const save = async (patch) => {
      try { Object.assign(m, await Api.patch(`/api/media/${m.id}`, patch)); } catch (e) { toast(`保存できませんでした：${e.message}`); }
    };
    $("mb-place").onchange = (e) => save({ placeKey: e.target.value });
    $("mb-caption").onchange = (e) => save({ caption: e.target.value });
    $("mb-caption").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); e.target.blur(); } };
    $("mb-star").onchange = (e) => save({ favorite: e.target.checked });
    $("mb-remove").onclick = () => remove([m.id]);
    d.querySelectorAll("[data-step]").forEach((b) => { b.onclick = () => step(Number(b.dataset.step)); });
    if (!d.open) d.showModal();
  }
  // 画面に並んでいる順（場所ごと）に送る
  function step(n) {
    const g = groupByPlace(data.media, places(), state);
    const order = g.unknown.concat(...g.days.map((d) => d.places.flatMap((p) => p.media).concat(d.moving))).filter((m) => m.status === "ready");
    const i = order.findIndex((m) => m.id === openId);
    if (order.length) openBox(order[(i + n + order.length) % order.length].id);
  }
  function closeBox() {
    const d = $("mem-box");
    if (d && d.open) d.close();
  }

  // ---------- 地図 ----------
  function drawMap(g) {
    const el = $("mem-map");
    const spots = g.days.flatMap((d) => d.places).filter((p) => p.lat != null);
    map = null;
    if (!el) return;
    if (typeof L === "undefined" || !spots.length) { el.closest(".mem-body").classList.add("no-map"); return; } // 地図の部品が読めない（オフライン）ときは出さない
    map = L.map(el, { scrollWheelZoom: false, zoomControl: true });
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>' }).addTo(map);
    mapLayer = L.featureGroup().addTo(map);
    g.days.forEach((d) => {
      const pts = d.places.filter((p) => p.lat != null).map((p) => [p.lat, p.lng]);
      if (pts.length > 1) L.polyline(pts, { color: "#1e5f5a", weight: 4, opacity: 0.75 }).addTo(mapLayer);
    });
    spots.forEach((p) => {
      const pic = p.media.find((m) => m.thumb);
      const html = pic ? `<img src="${esc(pic.thumb)}" alt=""><b>${p.media.length}</b>` : `<i>${p.order || ""}</i>`;
      const size = pic ? 46 : 22;
      L.marker([p.lat, p.lng], { icon: L.divIcon({ className: `mem-pin${pic ? " has-photo" : ""}`, html, iconSize: [size, size] }), title: p.name, zIndexOffset: pic ? 500 : 0 })
        .on("click", () => { const t = $(`mem-at-${p.key}`); if (t) t.scrollIntoView({ block: "start", behavior: "smooth" }); }).addTo(mapLayer);
    });
    map.fitBounds(mapLayer.getBounds().pad(0.18), { maxZoom: 15, animate: false });
  }

  return {
    show, hide, placesOf, guess, groupByPlace, photoMinute, dayLabel, dateSpan, stampSvg,
    data: () => data, projectId: () => pid, reload: load, render, icon, esc
  };
})();
