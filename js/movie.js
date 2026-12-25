// ============================================================
// 動画をつくる（思い出タブの中の画面）
//  - 構成案はサーバーが作る（ルール、または Claude）。ここでは字幕・順番・秒数・使う写真を直す
//  - 左の枠は「下見」：サーバーが書き出しと同じ描画で作った1コマ。書き出した動画もこの枠で再生する
//  - 書き出しの進み具合は、動画の中と同じ「帯の上を進む朱印」で見せる
// ============================================================
const Movie = (() => {
  let on = false;
  let pid = null;
  let d = null;            // GET /movie の結果
  let at = 0;              // 下見している場面
  let playing = false;     // 枠に、書き出した動画を出している
  let edited = false;      // 案を手で直した（作り直すと消えるので、先に確かめる）
  let busy = "";           // 案を作っているあいだの表示
  let note = "";
  let saveTimer = null, pollTimer = null, saving = Promise.resolve();
  let frameNo = 0;
  let blob = null;         // 共有用に手元へ読み込んだ動画 { id, file }

  const $ = (id) => document.getElementById(id);
  const esc = (v) => escapeHtml(v == null ? "" : String(v));
  const icon = (name) => `<span class="material-symbols-outlined" aria-hidden="true">${name}</span>`;
  const toast = (m) => showSnackbar(m);
  const root = () => $("memories-view");
  const mediaOf = (id) => (Memories.data() || { media: [] }).media.find((m) => m.id === id && m.status === "ready");
  const scenes = () => d.outline.scenes;
  const total = (o) => o.scenes.reduce((a, s) => a + s.sec, 0);
  const jobRunning = () => !!(d && d.job && (d.job.status === "queued" || d.job.status === "running"));

  // サーバーに渡す旅の情報。場所の順番と日付の書き方は、思い出の画面と同じものを使う
  function tripPayload(s, name) {
    const ps = Memories.placesOf(s);
    const spots = ps.filter((p) => p.kind === "spot");
    return {
      title: name, region: s.region || "", dates: Memories.dateSpan(s),
      stampDate: /^\d{4}-\d{2}-\d{2}$/.test(s.startDate || "") ? s.startDate.replace(/-0?/g, ".") : "",
      facts: `${s.days.length}日間　${spots.length}か所`,
      days: s.days.map((_, di) => ({
        label: Memories.dayLabel(s, di),
        points: spots.filter((p) => p.day === di).map((p) => ({ name: p.name, lat: p.lat, lng: p.lng, order: p.order }))
      })),
      places: s.days.flatMap((_, di) => ps.filter((p) => p.day === di).map((p) => ({ key: p.key, name: p.name, day: di })).concat({ key: `day:${di}`, name: "移動中など", day: di }))
    };
  }

  // 前の版で作った構成の結びから「写真と動画◯」を消す（字幕や順番の編集は残す）→ 変えたか
  function dropCount(list) {
    let hit = false;
    list.forEach((s) => {
      const t = s.type === "end" ? (s.facts || "").replace(/　写真と動画\d+$/, "") : s.facts;
      if (t !== s.facts) { s.facts = t; hit = true; }
    });
    return hit;
  }

  // 並べ替え：表紙は先頭、結びは最後のまま動かさない
  function moveScene(list, i, n) {
    const j = i + n;
    if (!list[j] || ["title", "end"].includes(list[i].type) || ["title", "end"].includes(list[j].type)) return i;
    [list[i], list[j]] = [list[j], list[i]];
    return j;
  }
  // 写真を足す位置：同じ場所の写真のあと。なければ結びの前
  function insertAt(list, place) {
    let i = -1;
    list.forEach((s, k) => { if (s.type === "photo" && place && s.place === place) i = k; });
    if (i >= 0) return i + 1;
    return list.length && list[list.length - 1].type === "end" ? list.length - 1 : list.length;
  }

  // ---------- 出入り ----------
  async function enter() {
    on = true;
    pid = Memories.projectId();
    d = null; at = 0; playing = false; edited = false; note = ""; busy = "";
    render();
    const el = root();
    if (el && el.scrollTo) el.scrollTo(0, 0);
    try {
      await reload();
      if (!on) return;
      // 消した写真の場面を外す
      if (d.outline) {
        const keep = scenes().filter((s) => s.type !== "photo" || mediaOf(s.mediaId));
        const cut = keep.length !== scenes().length;
        d.outline.scenes = keep;
        if (dropCount(keep) || cut) { d.movieIsOld = !!d.movie; save(); }
      }
      if (d.outline && scenes().some((s) => s.type === "photo")) { edited = true; playing = !!d.movie && !d.movieIsOld; render(); } else await make(false);
      if (jobRunning()) poll();
    } catch (e) { note = `読み込めませんでした。${e.message}`; render(); }
  }
  function active() { return on; }
  function leave() {
    if (!on) return;
    on = false;
    clearTimeout(pollTimer);
    flush();
    const dlg = $("mv-ai");
    if (dlg && dlg.open) dlg.close();
  }
  function back() { leave(); Memories.reload(); Memories.render(); }

  async function reload() {
    const r = await Api.get(`/api/projects/${pid}/movie`);
    if (on) d = r;
  }

  // ---------- 案を作る・保存する ----------
  async function make(useAi, opt) {
    const cur = d.outline || { seconds: 45, sound: "none" };
    if (edited && !confirm("字幕や順番の変更は消えます。作り直しますか？")) { render(); return; }
    busy = useAi ? "Claudeが写真を選び、字幕を考えています…" : "写真を並べています…";
    note = "";
    render();
    try {
      const r = await Api.post(`/api/projects/${pid}/movie/outline`, {
        trip: tripPayload(state, Projects.current().name),
        seconds: (opt && opt.seconds) || cur.seconds, sound: cur.sound, useAi
      });
      if (!on) return;
      d.outline = r.outline;
      note = r.note || (r.source === "claude" ? "Claudeが選んだ案です。字幕が事実と合っているか、確かめてください" : "");
      at = 0; playing = false; edited = false; d.movieIsOld = !!d.movie;
    } catch (e) { note = e.message; }
    busy = "";
    if (on) render();
  }
  function changed(again) {
    edited = true;
    d.movieIsOld = !!d.movie;
    playing = false;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => { flush().then(showFrame); }, 500);
    if (again) render(); else drawOut();
  }
  function save() {
    const id = pid, body = JSON.parse(JSON.stringify(d.outline));
    saving = saving.then(() => Api.put(`/api/projects/${id}/movie/outline`, { outline: body })).catch((e) => toast(`保存できませんでした：${e.message}`));
    return saving;
  }
  function flush() {
    if (!saveTimer) return saving;
    clearTimeout(saveTimer);
    saveTimer = null;
    return save();
  }

  // ---------- 描画 ----------
  function render() {
    const el = root();
    if (!el || !on) return;
    if (!d || busy || !d.outline) {
      el.innerHTML = `<div class="mem mv">${headHtml()}<p class="mem-empty">${esc(busy || note || "読み込んでいます…")}</p></div>`;
      wire(el);
      return;
    }
    el.innerHTML = `
      <div class="mem mv">
        ${headHtml()}
        <div class="mv-body">
          <div class="mv-stage">
            <div class="mv-frame" id="mv-frame"></div>
            <div id="mv-out" class="mv-out"></div>
          </div>
          <div class="mv-edit">
            ${settingsHtml()}
            ${note ? `<p class="mv-note">${esc(note)}</p>` : ""}
            <ol class="mv-scenes">${scenes().map(sceneHtml).join("")}</ol>
            ${unusedHtml()}
            ${aiHelpHtml()}
          </div>
        </div>
      </div>`;
    wire(el);
    drawOut();
    showFrame();
  }
  function headHtml() {
    return `
      <header class="mv-head">
        <button type="button" class="btn btn-text btn-sm" data-mv="back">${icon("arrow_back")}思い出へ戻る</button>
        <h2>旅の動画</h2>
      </header>`;
  }
  function settingsHtml() {
    const o = d.outline;
    const seg = (name, list, cur) => `<span class="mv-seg" role="group">${list.map(([v, l]) => `<button type="button" data-mv="${name}" data-v="${v}" aria-pressed="${String(v) === String(cur)}">${l}</button>`).join("")}</span>`;
    return `
      <div class="mv-settings">
        <div><span>長さの目安</span>${seg("seconds", [[30, "30秒"], [45, "45秒"], [60, "60秒"]], o.seconds)}</div>
        <div><span>音</span>${seg("sound", [["none", "なし"], ["musicbox", "オルゴール"]], o.sound)}</div>
        ${d.ai ? `<button type="button" class="btn btn-outline btn-sm" data-mv="claude" title="場所・時刻・説明・ひとことの文字だけを送ります。写真は送りません">${icon("edit_note")}写真選びと字幕をClaudeに頼む</button>` : ""}
      </div>`;
  }
  const secInput = (s, i) => `<label class="mv-sec"><input type="number" data-sec="${i}" value="${s.sec}" min="1.2" max="8" step="0.2" inputmode="decimal" aria-label="表示する秒数">秒</label>`;
  function sceneHtml(s, i) {
    const cur = i === at && !playing ? " is-now" : "";
    if (s.type === "day") {
      return `<li class="mv-scene mv-day${cur}" data-i="${i}"><button type="button" class="mv-look" data-mv="look" aria-label="${esc(s.label)}の地図を下見">${icon("route")}</button><p>${esc(s.label)}<small>回った順の地図</small></p>${secInput(s, i)}${tools(i, true)}</li>`;
    }
    if (s.type === "title" || s.type === "end") {
      const m = s.type === "title" ? mediaOf(s.mediaId) : null;
      return `<li class="mv-scene${cur}" data-i="${i}">
        <button type="button" class="mv-look" data-mv="look" aria-label="${s.type === "title" ? "表紙" : "結び"}を下見">${m ? `<img src="${esc(m.thumb)}" alt="">` : icon("approval")}</button>
        <div class="mv-words"><b>${s.type === "title" ? "表紙" : "結び"}</b>${s.type === "title"
          ? `<input type="text" data-top="title" maxlength="40" value="${esc(d.outline.title)}" aria-label="動画の題">`
          : `<input type="text" data-cap="${i}" maxlength="90" value="${esc(s.caption)}" placeholder="旅の感想" aria-label="結びの言葉">`}</div>
        ${secInput(s, i)}</li>`;
    }
    const m = mediaOf(s.mediaId);
    return `<li class="mv-scene${cur}" data-i="${i}">
      <button type="button" class="mv-look" data-mv="look" aria-label="この場面を下見">${m ? `<img src="${esc(m.thumb)}" alt="" loading="lazy">` : ""}${m && m.kind === "video" ? icon("videocam") : ""}</button>
      <div class="mv-words"><b>${esc(s.place || "移動中など")}</b><input type="text" data-cap="${i}" maxlength="40" value="${esc(s.caption)}" placeholder="字幕" aria-label="${esc(s.place)}の字幕"></div>
      ${secInput(s, i)}${tools(i)}${aiCutHtml(s, m)}</li>`;
  }
  function tools(i, day) {
    return `<span class="mv-tools">
      <button type="button" class="icon-btn" data-mv="up" aria-label="前へ">${icon("arrow_upward")}</button>
      <button type="button" class="icon-btn" data-mv="down" aria-label="後ろへ">${icon("arrow_downward")}</button>
      <button type="button" class="icon-btn" data-mv="remove" aria-label="${day ? "地図を外す" : "この写真を外す"}">${icon("close")}</button></span>`;
  }
  function unusedHtml() {
    const used = new Set(scenes().filter((s) => s.type === "photo").map((s) => s.mediaId));
    const rest = Memories.data().media.filter((m) => m.status === "ready" && !used.has(m.id));
    if (!rest.length) return "";
    return `<div class="mv-rest"><h3>使っていない写真</h3><div>${rest.map((m) => `<button type="button" data-mv="add" data-id="${esc(m.id)}" aria-label="動画に足す"><img src="${esc(m.thumb)}" alt="${esc(m.caption)}" loading="lazy">${icon("add")}</button>`).join("")}</div></div>`;
  }

  // ---------- 枠：下見と再生 ----------
  function showFrame() {
    const el = $("mv-frame");
    if (!el || !d || !d.outline) return;
    if (playing && d.movie) {
      if (!el.querySelector(`video[data-id="${d.movie.id}"]`)) el.innerHTML = `<video data-id="${esc(d.movie.id)}" src="${esc(d.movie.url)}" controls playsinline preload="metadata"></video>`;
      return;
    }
    const no = ++frameNo;
    const img = new Image();
    img.alt = "場面の下見";
    img.onload = () => { if (no === frameNo && !playing && $("mv-frame")) $("mv-frame").replaceChildren(img); };
    img.onerror = async () => {
      if (no !== frameNo || !$("mv-frame")) return;
      let why = "下見を作れませんでした";
      try { const r = await fetch(img.src); const j = await r.json(); if (typeof j.detail === "string") why = j.detail; } catch (e) { /* 理由が読めなければ、そのまま */ }
      if (no === frameNo && $("mv-frame")) $("mv-frame").innerHTML = `<p>${esc(why)}</p>`;
    };
    img.src = `/api/projects/${encodeURIComponent(pid)}/movie/frame/${at}.jpg?v=${Date.now()}`;
  }
  function look(i) {
    at = Math.max(0, Math.min(i, scenes().length - 1));
    playing = false;
    document.querySelectorAll(".mv-scene").forEach((li) => li.classList.toggle("is-now", Number(li.dataset.i) === at));
    drawOut();
    flush().then(showFrame);
  }

  // ---------- 書き出し ----------
  const canShare = () => {
    try { return !!(navigator.canShare && typeof File === "function" && navigator.canShare({ files: [new File([""], "a.mp4", { type: "video/mp4" })] })); } catch (e) { return false; }
  };
  const mb = (n) => `${(n / 1048576).toFixed(1)}MB`;
  function drawOut() {
    const el = $("mv-out");
    if (!el || !d || !d.outline) return;
    if (jobRunning()) {
      const p = Math.round(d.job.progress * 100);
      if (!el.querySelector(".mv-run")) el.innerHTML = `<div class="mv-run" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-label="書き出し"><i></i><b>今</b></div><p class="mv-run-text"><span></span><button type="button" class="btn btn-text btn-sm" data-mv="cancel">やめる</button></p>`;
      el.querySelector(".mv-run").style.setProperty("--p", String(p));
      el.querySelector(".mv-run").setAttribute("aria-valuenow", String(p));
      el.querySelector(".mv-run-text span").textContent = d.job.status === "queued" ? "順番を待っています" : `書き出しています　${p}%`;
      return;
    }
    const m = d.movie, fresh = m && !d.movieIsOld;
    el.innerHTML = `
      ${d.job && d.job.status === "error" ? `<p class="mv-error">${esc(d.job.error)}</p>` : ""}
      ${d.ffmpeg ? "" : `<p class="mv-error">${esc(d.ffmpegHelp)}</p>`}
      ${m ? `
        <div class="mv-done">
          ${playing ? "" : `<button type="button" class="btn btn-outline btn-sm" data-mv="play">${icon("play_arrow")}できた動画を見る</button>`}
          <a class="btn ${fresh ? "btn-filled" : "btn-outline"} btn-sm" href="${esc(m.url)}?download=true" download>${icon("download")}ダウンロード</a>
          ${canShare() ? `<button type="button" class="btn btn-outline btn-sm" data-mv="share">${icon("ios_share")}共有</button>` : ""}
        </div>
        <p class="mv-sub">${m.duration.toFixed(0)}秒　${mb(m.bytes)}${d.movieIsOld ? "　変更する前の動画です" : ""}</p>` : ""}
      ${fresh ? "" : `<button type="button" class="btn btn-filled mv-go" data-mv="render"${d.ffmpeg ? "" : " disabled"}>${icon("movie")}${total(d.outline).toFixed(0)}秒の動画を書き出す</button>`}`;
  }
  async function startRender() {
    await flush();
    try {
      d.job = await Api.post(`/api/projects/${pid}/movie/render`);
      playing = false;
      drawOut();
      poll();
    } catch (e) { toast(e.message); }
  }
  function poll() {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(async () => {
      if (!on) return;
      const was = d.job && d.job.id;
      const keep = d.outline;
      try { await reload(); } catch (e) { poll(); return; } // 一時的に届かないだけなら、続きを見に行く
      if (!on) return;
      if (saveTimer) { d.outline = keep; d.movieIsOld = !!d.movie; } // 書き出しのあいだに直している字幕を、古い内容で戻さない
      if (jobRunning()) { drawOut(); poll(); return; }
      if (d.movie && d.movie.id === was) {
        playing = !d.movieIsOld;
        toast("動画ができました");
      }
      drawOut();
      showFrame();
    }, 1000);
  }
  async function share() {
    const m = d.movie;
    try {
      if (!blob || blob.id !== m.id) {
        const r = await fetch(m.url);
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        blob = { id: m.id, file: new File([await r.blob()], `${Projects.current().name.replace(/[\\/:*?"<>|]/g, "")}.mp4`, { type: "video/mp4" }) };
      }
      await navigator.share({ files: [blob.file] });
    } catch (e) {
      if (e.name === "AbortError") return; // 共有先を選ばずに閉じた
      toast(e.name === "NotAllowedError" ? "準備ができました。もう一度「共有」を押してください" : "共有できませんでした。ダウンロードしてから送ってください");
    }
  }

  // ---------- 写真をAIで動かす（任意・有料） ----------
  function aiCutHtml(s, m) {
    const c = d.cuts[s.mediaId];
    if (!m || m.kind !== "photo" || (!d.i2v.enabled && !c)) return "";
    if (c && c.status === "running") return `<p class="mv-ai">${icon("hourglass_top")}Runwayで動かしています。数分かかることがあります</p>`;
    return `<p class="mv-ai">
      ${c && c.status === "done" ? `<label><input type="checkbox" data-useai${s.useAi ? " checked" : ""}>AIで動かした映像を使う</label>` : ""}
      ${c && c.status === "error" ? `<span class="mv-error">${esc(c.error)}</span>` : ""}
      ${d.i2v.enabled ? `<button type="button" class="btn btn-text btn-sm" data-mv="ai">${icon("animation")}${c ? "もう一度動かす" : "AIで動かす"}</button>` : ""}</p>`;
  }
  function aiHelpHtml() {
    if (d.i2v.enabled) return "";
    const why = !d.i2v.switchedOn ? "いまは無効です。" : "有効にする設定はありますが、APIキーがありません。";
    return `
      <details class="mv-help"><summary>写真をAIで動かす（有料・任意）</summary>
        <p>${why}外部サービスRunwayに写真を1枚ずつ送り、5秒か10秒の映像にします。1枚5秒で約$${d.i2v.prices["5"].toFixed(2)}かかり、動かす前に毎回、料金の承認を求めます。</p>
        <p>使うには、Runwayの開発者サイトでAPIキーを作り、<code>server/.env</code>に次の2行を書いて、サーバーを起動し直します。</p>
        <pre>PLANNER_I2V=on
RUNWAYML_API_SECRET=（作ったキー）</pre>
      </details>`;
  }
  function openAi(i) {
    const s = scenes()[i], m = mediaOf(s.mediaId), c = d.i2v;
    let dlg = $("mv-ai");
    if (!dlg) {
      dlg = document.createElement("dialog");
      dlg.id = "mv-ai";
      dlg.className = "mv-dialog";
      document.body.appendChild(dlg);
    }
    dlg.innerHTML = `
      <form method="dialog">
        <h3>この写真をAIで動かす</h3>
        <img src="${esc(m.display)}" alt="">
        <fieldset><legend>動かし方</legend>${c.motions.map((x, k) => `<label><input type="radio" name="motion" value="${esc(x.id)}"${k ? "" : " checked"}>${esc(x.label)}</label>`).join("")}</fieldset>
        <fieldset><legend>長さ</legend>${c.seconds.map((x, k) => `<label><input type="radio" name="sec" value="${x}"${k ? "" : " checked"}>${x}秒（約$${c.prices[x].toFixed(2)}）</label>`).join("")}</fieldset>
        <p>この写真1枚を、アメリカのRunwayに送ります。人の顔や看板の文字が、実物と変わることがあります。うまくいかなくても料金は戻らないことがあります。</p>
        <div class="mv-dialog-actions"><button class="btn btn-text" value="no">やめる</button><button class="btn btn-filled" value="yes" id="mv-ai-ok"></button></div>
      </form>`;
    const f = dlg.querySelector("form");
    const label = () => { $("mv-ai-ok").textContent = `約$${c.prices[f.elements.sec.value].toFixed(2)}を承認して動かす`; };
    f.onchange = label;
    label();
    dlg.onclose = async () => {
      if (dlg.returnValue !== "yes") return;
      dlg.returnValue = "";
      const seconds = Number(f.elements.sec.value);
      try {
        d.cuts[m.id] = await Api.post(`/api/media/${m.id}/ai-cut`, { seconds, motion: f.elements.motion.value, approvedUsd: c.prices[seconds] });
        if (!on) return;
        render();
        watchCut(m.id);
      } catch (e) { toast(e.message); }
    };
    dlg.showModal();
  }
  function watchCut(id) {
    setTimeout(async () => {
      if (!on || !d.cuts[id] || d.cuts[id].status !== "running") return;
      let r;
      try { r = await Api.get(`/api/projects/${pid}/movie`); } catch (e) { watchCut(id); return; }
      if (!on) return;
      d.cuts = r.cuts;
      if (d.cuts[id] && d.cuts[id].status === "running") { watchCut(id); return; }
      if (d.cuts[id] && d.cuts[id].status === "done") {
        scenes().forEach((s) => { if (s.mediaId === id && s.type === "photo") { s.useAi = true; s.sec = Math.max(s.sec, 3.6); } });
        changed(true);
      } else render();
    }, 5000);
  }

  // ---------- 操作 ----------
  function wire(el) {
    const box = el.querySelector(".mv");
    box.addEventListener("click", onClick);
    box.addEventListener("change", (e) => {
      const t = e.target;
      if (t.dataset.sec !== undefined) {
        const v = Math.min(8, Math.max(1.2, Number(t.value) || 2.8));
        t.value = v;
        scenes()[Number(t.dataset.sec)].sec = v;
        changed(false);
      } else if (t.dataset.useai !== undefined) {
        scenes()[Number(t.closest("[data-i]").dataset.i)].useAi = t.checked;
        changed(false);
      }
    });
    box.addEventListener("input", (e) => {
      const t = e.target;
      if (t.dataset.cap !== undefined) scenes()[Number(t.dataset.cap)].caption = t.value;
      else if (t.dataset.top) d.outline[t.dataset.top] = t.value;
      else return;
      changed(false);
    });
    box.addEventListener("focusin", (e) => { // 字幕を直すとき、その場面を枠に出す
      const li = e.target.matches("input") && e.target.closest("[data-i]");
      if (li && (Number(li.dataset.i) !== at || playing)) look(Number(li.dataset.i));
    });
  }
  function onClick(e) {
    const b = e.target.closest("[data-mv]");
    if (!b) return;
    const act = b.dataset.mv;
    const li = b.closest("[data-i]");
    const i = li ? Number(li.dataset.i) : -1;
    if (act === "back") back();
    else if (act === "look") look(i);
    else if (act === "seconds") { if (Number(b.dataset.v) !== d.outline.seconds) make(false, { seconds: Number(b.dataset.v) }); }
    else if (act === "sound") { if (b.dataset.v !== d.outline.sound) { const was = edited; d.outline.sound = b.dataset.v; changed(true); edited = was; } }
    else if (act === "claude") make(true);
    else if (act === "up" || act === "down") {
      const j = moveScene(scenes(), i, act === "up" ? -1 : 1);
      if (j !== i) {
        at = j;
        changed(true);
        const again = document.querySelector(`.mv-scene[data-i="${j}"] [data-mv="${act}"]`); // 続けて押せるように
        if (again) again.focus();
      }
    }
    else if (act === "remove") {
      if (scenes()[i].type === "photo" && scenes().filter((s) => s.type === "photo").length === 1) { toast("写真は1枚以上要ります"); return; }
      scenes().splice(i, 1);
      at = Math.min(at > i ? at - 1 : at, scenes().length - 1);
      changed(true);
    } else if (act === "add") addPhoto(b.dataset.id);
    else if (act === "render") startRender();
    else if (act === "cancel") { Api.post(`/api/movies/${d.job.id}/cancel`).catch(() => {}); }
    else if (act === "play") { playing = true; drawOut(); showFrame(); }
    else if (act === "share") share();
    else if (act === "ai") openAi(i);
  }
  function addPhoto(id) {
    const m = mediaOf(id);
    if (!m) return;
    const p = Memories.placesOf(state).find((x) => x.key === m.placeKey);
    const day = p ? p.day : /^day:\d+$/.test(m.placeKey || "") ? Number(m.placeKey.slice(4)) : null;
    const place = p ? p.name : "";
    const i = insertAt(scenes(), place);
    scenes().splice(i, 0, {
      type: "photo", mediaId: id, place, caption: Array.from(m.caption || "").slice(0, 40).join(""), dayLabel: day != null && state.days[day] ? Memories.dayLabel(state, day) : "",
      sec: m.kind === "video" ? Math.min(Math.max(m.duration || 3, 1.2), 4) : 2.8, useAi: false
    });
    at = i;
    changed(true);
  }

  return { enter, leave, active, tripPayload, dropCount, moveScene, insertAt, state: () => d };
})();
