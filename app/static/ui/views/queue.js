// Review queue: batch picker, filters, paged All batches, selection and bulk approve/reject.
import {S} from "../core/state.js";
import {$, $$, LABEL, SS, esc, plural, when} from "../core/dom.js";
import {call, post} from "../core/api.js";
import {toast} from "../ui/toast.js";
import {ask, busy} from "../ui/dialog.js";
import {refreshCounts, refreshUndo, who} from "../header.js";

/* ---------- queue ---------- */
const Q = {
  s: "pending",
  batch: "",
  att: false,
  dup: false,
  nx: false,
  na: false,
  text: "",
  arch: false,
  cards: [],
  sel: new Set(),
};
function applyQueueState(q) {
  if (q.has("s")) Q.s = q.get("s") === "all" ? "" : q.get("s");
  // round 8 (newcomer r8 N1): the batch filter is kept when coming back (menu link, ↩ Queue, back button); 'all' = All batches.
  // With no batch remembered yet, the queue opens on YOUR most recent batch (chosen in loadQueue), not on everyone's cards.
  // round 11 (newcomer r10 N2): a remembered batch counts only for the person who chose it, and only until they start a newer batch
  // round 12 (newcomer r10 N2): only a batch the person CHOSE in the batch dropdown this session is remembered. Opening a
  // card of another batch, its ↩ Queue link or a look-alike link no longer changes what the top-bar "Review queue" shows.
  const remembered =
    SS.batchChosen !== undefined && S.ME && SS.batchChosenUid === String(S.ME.id) ? SS.batchChosen : null;
  if (!q.has("batch")) Q.batch = remembered;
  else if (q.get("batch") === "all") Q.batch = "";
  else Q.batch = q.get("batch");
  Q.batchFromMemory = !q.has("batch") && remembered !== null; // round 24 (newcomer/datamanager r23): the queue always opens on your newest batch
  Q.att = q.get("att") === "1";
  Q.na = q.get("na") === "1";
  Q.nx = q.get("nx") === "1";
  Q.dup = q.get("dup") === "1";
  Q.text = q.get("q") || "";
  Q.arch = q.get("arch") === "1" && !!S.ME && S.ME.role === "admin"; // only an admin has the box
  $$("#statusTabs button").forEach(x => x.setAttribute("aria-pressed", x.dataset.s === Q.s));
  $("#fAtt").checked = Q.att;
  if ($("#fNa")) $("#fNa").checked = Q.na;
  $("#fNew").checked = Q.nx;
  $("#fDup").checked = Q.dup;
  $("#fText").value = Q.text;
  $("#fArch").checked = Q.arch;
}
function pushQueueState() {
  const p = new URLSearchParams();
  p.set("s", Q.s);
  p.set("batch", Q.batch || "all");
  SS.lastBatch = Q.batch || "";
  SS.lastBatchUid = S.ME ? String(S.ME.id) : "";
  SS.lastBatchAt = String(Date.now() / 1000);
  if (Q.att) p.set("att", "1");
  if (Q.na) p.set("na", "1");
  if (Q.nx) p.set("nx", "1");
  if (Q.dup) p.set("dup", "1");
  if (Q.text) p.set("q", Q.text);
  if (Q.arch) p.set("arch", "1");
  SS.queueHash = "#queue?" + p;
  if (location.hash.startsWith("#queue") && !$("#dlg").open) history.replaceState(null, "", "#queue?" + p); // round 15: never rewrite the URL of another page or under an open question
}
$$("#statusTabs button").forEach(
  b =>
    (b.onclick = () => {
      Q.s = b.dataset.s;
      $$("#statusTabs button").forEach(x => x.setAttribute("aria-pressed", x === b)); // audit 2026-10: aria-pressed buttons, not tabs without tabpanels
      Q.sel.clear();
      pushQueueState();
      loadQueue();
    }),
);
$("#fAtt").onchange = e => {
  Q.att = e.target.checked;
  pushQueueState();
  renderQueue();
};
$("#fNa").onchange = e => {
  Q.na = e.target.checked;
  refilter();
}; // v0.4.6 #3: admins: cards a reviewer flagged
$("#fNew").onchange = e => {
  Q.nx = e.target.checked;
  pushQueueState();
  renderQueue();
};
$("#fDup").onchange = e => {
  Q.dup = e.target.checked;
  pushQueueState();
  renderQueue();
};
// archiving can be taken back at any time, one batch at a time (Undo reaches back two hours only)
async function archivedList() {
  const el = $("#archBack");
  if (!Q.arch || !S.ME || S.ME.role !== "admin") {
    el.hidden = true;
    return;
  }
  try {
    const bs = await call("/api/batches?archived=1");
    el.hidden = !Q.arch;
    el.innerHTML = bs.length
      ? `<b>Archived batches</b><ul class="small">${bs.map(b => `<li>${esc(b.batch === "__none__" ? "(no batch)" : b.batch_label || b.batch)} · ${plural(b.n, "card")} <button type="button" class="btn small" data-back="${esc(b.batch)}">Bring back</button></li>`).join("")}</ul>`
      : "No archived batches.";
  } catch (e) {
    el.hidden = false;
    el.textContent = "Couldn't list the archived batches: " + e.message;
  }
}
$("#archBack").onclick = async e => {
  const btn = e.target.closest("[data-back]");
  if (!btn) return;
  await busy(btn, "Bringing back…", async () => {
    const x = await post("/api/batches/unarchive", {batch: btn.dataset.back});
    toast(`${plural(x.brought_back, "card")} brought back to the queue and exports.`, 4500, true);
    await loadQueue();
  });
};
$("#fArch").onchange = e => {
  Q.arch = e.target.checked;
  Q.sel.clear();
  pushQueueState();
  loadQueue();
};
// Search and "Needs admin": one batch is here whole. Of "All batches" the page has the first cards only, so the server looks
// through every card (queueQs)
function refilter() {
  pushQueueState();
  if (Q.batch === "") loadQueue();
  else renderQueue();
}
let fTextT = null; // audit 2026-10: no full re-render on every keystroke
$("#fText").oninput = e => {
  Q.text = e.target.value;
  clearTimeout(fTextT);
  fTextT = setTimeout(refilter, Q.batch ? 150 : 400);
};
// round 21 (part-timer/reviewer r20): ~130 batches in the drop-down. Recent ones (and the one in use) are listed; old and test batches behind "Show all"
let SHOWALLB = false;
function trimB(list, keep) {
  if (SHOWALLB) return list; // round 23 (r22 coordinator/skeptic): only the current batch until "More batches…"
  return list.filter(b => b.batch === keep);
}
$("#fBatch").addEventListener(
  "change",
  e => {
    if (e.target.value === "__showall__") {
      e.stopImmediatePropagation();
      SHOWALLB = true;
      e.target.value = Q.batch || "";
      loadQueue();
    }
  },
  true,
);
$("#fBatch").onchange = e => {
  Q.batch = e.target.value;
  SS.batchChosen = Q.batch;
  SS.batchChosenUid = S.ME ? String(S.ME.id) : "";
  SS.lastBatch = Q.batch;
  SS.lastBatchUid = S.ME ? String(S.ME.id) : "";
  SS.lastBatchAt = String(Date.now() / 1000);
  Q.sel.clear();
  pushQueueState();
  loadQueue();
};
function filterBatchOptions() {
  // the batch list gets long: type to narrow it
  const t = (($("#fBatchQ") && $("#fBatchQ").value) || "").toLowerCase().trim();
  $$("#fBatch option").forEach(
    o =>
      (o.hidden =
        (!!t && o.value !== "" && o.value !== Q.batch && !o.textContent.toLowerCase().includes(t)) ||
        (!t && o.dataset.old === "1" && !SHOWALLB && o.value !== Q.batch)),
  );
}
$("#fBatchQ") && ($("#fBatchQ").oninput = filterBatchOptions);
let qSeq = 0,
  MINE = new Set();
const STATUS = {};
function qBlank(msg) {
  // round 15 (newcomer r14 BLOCKER): nothing of another batch is ever on screen while loading
  Q.cards = [];
  Q.cardsFor = undefined;
  Q.sel.clear();
  $("#qBody").innerHTML = "";
  $$("#statusTabs button span").forEach(x => (x.textContent = ""));
  $("#selAll").checked = false;
  $("#selNote").hidden = true;
  syncSel();
  if (msg) {
    $("#qEmpty").hidden = false;
    $("#qEmpty").innerHTML = msg;
  }
}
async function loadQueue(force) {
  // round 15 (newcomer r14 BLOCKER): the queue is STRICTLY scoped to one batch at all times. While loading, the old rows,
  // counts and selection are cleared (or kept ONLY if they already belong to the target), the batch is decided FIRST, and
  // only that batch's cards are asked for. An answer for another batch, or a late one, is dropped. A re-click of Review
  // queue while a load for the same target is already running is ignored (it used to restart forever and leave "Loading…").
  const myB = S.B && S.B.id && (!S.B.uid || (S.ME && S.B.uid === S.ME.id)) ? S.B : null;
  const reading = myB && myB.rows.some(r => ["wait", "up", "queued", "reading"].includes(r.state)) ? myB.id : null;
  const asked = Q.na || Q.text; // the "needs admin" badge and a search are about every batch, also while one is being read
  if (reading && (Q.batch === null || Q.batchFromMemory || (Q.batch === "" && !asked))) Q.batch = reading;
  const target = Q.batch,
    ask0 = queueQs(target).toString(); // another tab or search is another list: it does not wait for the one on its way
  if (Q.loading && Q.loadingFor === target && Q.loadingQs === ask0 && target !== undefined) {
    if (force) Q.again = true;
    return;
  } // round 20: a forced reload runs after the one in flight
  const seq = ++qSeq;
  clearTimeout(qPoll);
  $("#qStale").hidden = true;
  Q.loading = true;
  Q.loadingFor = target;
  Q.loadingQs = ask0;
  $("#qLoading").hidden = false;
  $("#qEmpty").hidden = true;
  if (Q.cardsFor !== target) {
    let lab = "Loading…";
    if (reading && target === reading) lab = (myB.label || "Newest batch") + " (being read…)";
    else if (target) lab = "Loading this batch…";
    $("#fBatch").innerHTML = `<option value="${esc(target || "")}">${esc(lab)}</option>`;
    $("#fBatch").disabled = true;
    qBlank(
      reading && target === reading
        ? `<span class="spin" aria-hidden="true"></span> Reading your newest batch. Cards appear as they finish.`
        : "",
    );
  }
  try {
    const batches = await call("/api/batches");
    if (seq !== qSeq || $("#v-queue").hidden) return;
    // round 20 (coordinator r19): your batches first, newest first; everyone else's under their own heading
    const bOpt = b =>
      `<option value="${esc(b.batch)}">${esc(b.batch_label || b.batch)} · ${b.n}${reading && b.batch === reading ? ", being read…" : ""}</option>`; // v0.4.2 #5: no "(2) (1)"
    const bNew = (a, b) => (b.started || 0) - (a.started || 0),
      bMine = batches.filter(b => b.mine || b.own).sort(bNew),
      bOth = batches.filter(b => !(b.mine || b.own)).sort(bNew);
    const buildB = () => {
      const tM = new Set(trimB(bMine, Q.batch)),
        tO = new Set(trimB(bOth, Q.batch)),
        hid = bMine.length - tM.size + bOth.length - tO.size;
      const hOpt = keep => b => (keep.has(b) ? bOpt(b) : ""); // round 22: old/test batches are really left out (<option hidden> is ignored by some browsers); links and Show all still reach them
      $("#fBatch").innerHTML =
        (tM.size ? `<optgroup label="My batches">${bMine.map(hOpt(tM)).join("")}</optgroup>` : "") +
        (tO.size ? `<optgroup label="Other people's batches">${bOth.map(hOpt(tO)).join("")}</optgroup>` : "") +
        (S.ME && S.ME.role === "admin" && (SHOWALLB || Q.batch === "")
          ? `<option value="">All batches (everyone's)</option>`
          : "") /* v0.4.7 #8: no All batches for reviewers */ +
        (hid ? `<option value="__showall__">More batches…</option>` : "");
    }; // round 16 (coordinator r15 #1); round 21: old/test batches behind "Show all"
    S.BATCHES = batches;
    MINE = new Set(batches.filter(b => b.mine).map(b => b.batch));
    const newest = batches.filter(b => b.own).sort(bNew)[0] || batches.filter(b => b.mine).sort(bNew)[0];
    Q.reading = reading;
    if (Q.reading && (Q.batch === null || Q.batchFromMemory || (Q.batch === "" && !asked)) && Q.batch !== Q.reading)
      Q.batch = Q.reading;
    if (Q.batchFromMemory && newest && newest.batch !== Q.batch) Q.batch = null; // round 22 (part-timer r21): the queue opens on your newest batch
    Q.batchFromMemory = false;
    if (Q.batch === null) Q.batch = newest ? newest.batch : "";
    if (Q.batch === "" && newest && !(S.ME && S.ME.role === "admin")) Q.batch = newest.batch; // v0.4.7 #8: a reviewer always works in one batch
    buildB();
    if (Q.reading && Q.batch === Q.reading && !batches.some(b => b.batch === Q.reading))
      $("#fBatch").insertAdjacentHTML(
        "beforeend",
        `<option value="${esc(Q.reading)}">${esc(myB.label || "Newest batch")} (being read…)</option>`,
      );
    if (Q.batch && Q.batch !== "__none__" && Q.batch !== Q.reading && !batches.some(b => b.batch === Q.batch))
      $("#fBatch").insertAdjacentHTML("beforeend", `<option value="${esc(Q.batch)}">(selected batch)</option>`);
    $("#fBatch").value = Q.batch || "";
    if (($("#fBatch").value || "") !== (Q.batch || "")) {
      $("#fBatch").insertAdjacentHTML("beforeend", `<option value="${esc(Q.batch)}">(selected batch)</option>`);
      $("#fBatch").value = Q.batch;
    }
    pushQueueState();
    filterBatchOptions();
    const want = Q.batch,
      qs = queueQs(want),
      key = qs.toString();
    // what this load really asks for: the batch was just chosen, or the search text has changed since it started
    Q.loadingFor = want;
    Q.loadingQs = key;
    if (Q.cardsFor !== want) {
      $$("#statusTabs button span").forEach(x => (x.textContent = ""));
      $("#qBody").innerHTML = "";
    } // never show another batch's counts under this name
    // audit 2026-10: All batches is paged (a reload keeps the cards already loaded with "Load more")
    const list = want
      ? await batchCards(qs)
      : await cardsUpTo(qs, Q.cardsFor === want && Q.qsKey === key ? Math.max(QPAGE, Q.cards.length) : QPAGE);
    const cards = list.cs;
    if (seq !== qSeq || $("#v-queue").hidden || want !== Q.batch) return;
    Q.cards = want ? cards.filter(c => inBatch(c, want)) : cards;
    Q.etag = list.etag;
    Q.cardsFor = want;
    Q.qsKey = key;
    Q.total = want ? null : list.total;
    $("#fBatch").disabled = false;
    renderQueue();
    refreshCounts();
    archivedList();
    // round 20 (coordinator r19): the list once showed Pending (0) / All (0) for a batch that has cards, until a reload.
    // If the batch list says it has cards but none came back, load it once more.
    const bn = (batches.find(b => b.batch === want) || {}).n || 0;
    if (want && !Q.cards.length && bn > 0 && Q.retryFor !== want) {
      Q.retryFor = want;
      Q.cardsFor = undefined;
      setTimeout(() => {
        if (Q.batch === want) loadQueue();
      }, 600);
    } else if (Q.cards.length) Q.retryFor = null;
  } catch (e) {
    if (seq === qSeq) {
      if (e.status !== 401 && e.status !== 403 && Q.cardsFor === target && Q.qsKey === ask0 && hasWaitingCards()) {
        $("#qStale").hidden = false;
        scheduleQueuePoll();
      } else {
        $("#qEmpty").hidden = false;
        $("#qEmpty").textContent = "Couldn't load cards: " + e.message + ". Is the scanner window still open?";
      }
    }
  } finally {
    if (seq === qSeq) {
      $("#qLoading").hidden = true;
      Q.loading = false;
      if (Q.again) {
        Q.again = false;
        setTimeout(() => loadQueue(), 0);
      }
    }
  }
}
// audit 2026-10: "All batches" asked for every card (limit=0: ~9 s at 2,000 cards, each enriched by the server). It is
// paged now (the server's 200-card page; X-Total/X-Offset/X-Limit) with "Load more"; one-batch views stay unpaged.
const QPAGE = 200;
async function batchCards(qs, etag) {
  const meta = {},
    headers = {"X-GAC-Queue": "1"};
  if (etag) headers["If-None-Match"] = etag;
  const cs = await call("/api/cards?" + qs, {headers, meta});
  if (meta.unchanged) return null;
  if (!Array.isArray(cs)) throw new Error("The scanner didn't return a list of cards.");
  return {cs, etag: meta.headers?.get("ETag")};
}
async function cardsPage(qs, off, lim) {
  const m = {},
    p = new URLSearchParams(qs);
  p.set("limit", String(lim));
  p.set("offset", String(off));
  const cs = await call("/api/cards?" + p, {meta: m});
  const t = m.headers && m.headers.get("X-Total");
  return {cs, total: t ? +t : off + cs.length};
}
async function cardsUpTo(qs, n) {
  // the first n cards of a paged list (the server sends at most 500 per request)
  let out = [],
    total = 0;
  do {
    const r = await cardsPage(qs, out.length, Math.min(500, n - out.length));
    out = out.concat(r.cs);
    total = r.total;
    if (!r.cs.length) break;
  } while (out.length < Math.min(n, total));
  return {cs: out, total};
}
const queueQs = want => {
  const qs = new URLSearchParams();
  if (want) qs.set("batch", want);
  else {
    if (Q.s) qs.set("status", Q.s);
    if (Q.na) qs.set("needs_admin", "1");
    if (Q.text.trim()) qs.set("q", Q.text.trim());
  }
  if (Q.arch) qs.set("archived", "true");
  return qs;
};
$("#qMoreBtn").onclick = async e => {
  const b = e.currentTarget,
    want = Q.batch,
    s0 = qSeq,
    key = Q.qsKey;
  if (want !== "" || b.getAttribute("aria-busy") === "true") return;
  b.setAttribute("aria-busy", "true"); // not disabled: that would drop keyboard focus
  try {
    const r = await cardsPage(new URLSearchParams(key), Q.cards.length, QPAGE);
    if (s0 !== qSeq || Q.batch !== want || Q.qsKey !== key) return;
    const have = new Set(Q.cards.map(c => c.id));
    Q.cards = Q.cards.concat(r.cs.filter(c => !have.has(c.id)));
    Q.total = r.total;
    renderQueue();
  } catch (x) {
    toast("Couldn't load more cards: " + x.message, 5000);
  } finally {
    b.removeAttribute("aria-busy");
  }
};
const inBatch = (c, b) => !b || (b === "__none__" ? !c.batch : c.batch === b);
// The search typed, as the server writes the text of a card (_search in ui.py, name_key in mctrade_sync.py), for the search
// inside one batch
const PLAIN = {ł: "l", ø: "o", đ: "d", ð: "d", þ: "th", æ: "ae", œ: "oe", ı: "i", ħ: "h", ß: "ss", ς: "σ"};
const plain = s =>
  s
    .normalize("NFKD")
    .toLowerCase()
    .replace(/[łøđðþæœıħßς]/g, x => PLAIN[x])
    .replace(/[^\p{L}\p{N}]/gu, "");
function searcher() {
  if (Q.batch === "") return () => true; // the server has searched
  const n = /^(#?)\s*(\d+)$/.exec(Q.text.trim()),
    words = Q.text.split(/\s+/).map(plain).filter(Boolean);
  if (n && n[1]) return c => String(c.id) === n[2];
  return c => (n && String(c.id) === n[2]) || words.every(w => c.search.includes(w));
}
function filtered() {
  const hit = searcher();
  if (Q.cardsFor !== Q.batch) return []; // round 15: rows are only shown for the batch they were loaded for
  return Q.cards.filter(
    c =>
      (!Q.s || c.status === Q.s) &&
      inBatch(c, Q.batch) &&
      (!Q.att || c.needs_attention) &&
      (!Q.na || c.needs_admin) &&
      (!Q.nx || (!c.in_mctrade_file && !c.business_only)) &&
      (!Q.dup || c.dup) &&
      hit(c),
  );
}
function confBar(v, blocked) {
  if (blocked) return `<span class="chip bad" title="Fix before approving">Blocked</span>`;
  if (v == null) return "–";
  const p = Math.round(v * 100);
  if (v < 0.6) return `<span class="chip low" title="${p}%">Unclear</span>`;
  if (v < 0.8) return `<span class="chip mid" title="${p}%">OK</span>`;
  return `<span class="chip ok" title="${p}%">Clear</span>`;
}
function flagCls(code) {
  if (code.startsWith("dup")) return "dup";
  if (code === "invalid") return "bad";
  return "low";
}
function aiBadge(c) {
  const s = c.ai_status,
    d = c.ai_detail || {};
  if (s === "queued" || s === "checking") return ' <span class="pill ai busy">AI checking…</span>';
  if (s === "checked" && d.not_applied !== "bad_answer") {
    let title = "AI found nothing to change";
    if (d.changed && d.changed.length) title = "AI corrected: " + esc(d.changed.map(k => LABEL[k] || k).join(", "));
    else if (Object.keys(d.diff || {}).length) title = "AI made suggestions; all were decided";
    return ` <span class="pill ai" title="${title}">AI-checked${d.changed && d.changed.length ? " ✎" + d.changed.length : ""}</span>`;
  }
  if (s === "suggested") return ' <span class="pill ai">AI suggestions</span>';
  // "Looks good" next to "AI check: on" sounded as if the AI had read the card. "Failed" is the last try: an earlier check may
  // have read it. "unavailable" (the AI was off when the card came in) is on every card of a scanner without the AI, so the
  // page shows it only while the AI answers (body.ai-on).
  const last = {
    failed: "AI check failed",
    busy: "AI check failed",
    checked: "AI check failed",
    skipped: "AI check skipped",
  }[s];
  if (c.status === "pending" && (last || s === "unavailable"))
    return ` <span class="pill ai${last ? "" : " ai-was-off"}" title="${d.retrying ? "The AI tries this card again by itself" : "Compare every field with the photo, or open the card: More, Check with AI"}">${last || "Not read by the AI"}</span>`;
  return "";
}
let qPoll = null;
const hasWaitingCards = () =>
  Q.cards.some(
    c =>
      c.ai_status === "queued" ||
      c.ai_status === "checking" ||
      (c.status === "pending" && c.ai_status === "failed" && c.ai_detail?.retrying),
  );
function scheduleQueuePoll(delay = 5000) {
  clearTimeout(qPoll);
  if (!hasWaitingCards()) return;
  const want = Q.batch,
    qs = queueQs(want),
    key = qs.toString(),
    seq = qSeq,
    user = S.ME?.id;
  // A newer load or render can supersede a request even after its timer fired.
  const current = () =>
    timer === qPoll &&
    seq === qSeq &&
    want === Q.batch &&
    key === Q.qsKey &&
    !$("#v-queue").hidden &&
    user === S.ME?.id &&
    !$("#swapWarn");
  const timer = setTimeout(async () => {
    if (!current()) return;
    if (document.hidden) return scheduleQueuePoll(delay);
    let list;
    try {
      // Preserve all the pages already loaded in All batches.
      list = want ? await batchCards(qs, Q.etag) : await cardsUpTo(qs, Math.max(QPAGE, Q.cards.length));
    } catch (e) {
      if (!current() || e.status === 401 || e.status === 403) return;
      $("#qStale").hidden = false;
      return scheduleQueuePoll(Math.min(delay * 2, 30000));
    }
    if (!current()) return;
    $("#qStale").hidden = true;
    if (!list) return scheduleQueuePoll(); // 304: the rows already on screen are current
    Q.etag = list.etag;
    const fresh = list.cs.filter(c => inBatch(c, want)),
      total = want ? null : list.total;
    if (Q.cardsFor === want && total === Q.total && JSON.stringify(fresh) === JSON.stringify(Q.cards))
      return scheduleQueuePoll();
    Q.cards = fresh;
    Q.cardsFor = want;
    Q.total = total;
    renderQueue();
  }, delay);
  qPoll = timer;
}
function renderQueue() {
  const ae = document.activeElement,
    fTr = ae && ae !== document.body && $("#qBody").contains(ae) ? ae.closest("tr") : null; // audit 2026-10: focus survives a re-render
  const fId = fTr && fTr.dataset.id,
    fSel = ae && ae.classList && ae.classList.contains("sel") ? ".sel" : "a";
  const rows = filtered();
  Q.cards.forEach(c => {
    STATUS[c.id] = c.status;
  });
  SS.order = JSON.stringify(rows.map(c => c.id));
  SS.queueHash = location.hash.startsWith("#queue") ? location.hash : SS.queueHash || "#queue";
  $("#qBody").innerHTML = rows
    .map(
      c => `<tr data-id="${c.id}">
    <td><input type="checkbox" class="sel" aria-label="Select card #${c.id} ${esc(c.name)}" ${Q.sel.has(c.id) ? "checked" : ""}></td>
    <td><img src="/img/${esc(c.image)}?w=160" alt="" loading="lazy" decoding="async"></td>
    <td><a href="#review/${c.id}">${esc(c.name) || "<em>(no name)</em>"}</a><div class="sub">#${c.id}${c.qr ? ' <span class="src qr">QR</span>' : ""}${c.batch_label ? " · " + esc(c.batch_label) : ""}</div></td>
    <td>${esc(c.company)}</td><td class="em">${esc(c.email)}</td><td>${confBar(c.conf, c.blocked)}</td>
    <td class="att">${c.attention.length ? `<ul class="reasons">${c.attention.map(a => `<li><span class="flag ${flagCls(a.code)}">${esc(a.text)}</span></li>`).join("")}</ul>` : `<span class="flag ok">Looks good</span>`}</td>
    <td class="st"><span class="pill ${c.status}">${c.status}</span>${c.archived ? ' <span class="pill archived">archived</span>' : ""}${c.needs_admin && c.status === "pending" ? ` <span class="pill needsadm" title="${esc("Needs admin: " + (c.needs_admin.reason || "") + (c.needs_admin.by ? " (" + c.needs_admin.by + ")" : ""))}">needs admin</span>` : ""}${c.exported ? ` <span class="pill archived" title="First exported ${esc(when(c.exported))}">exported</span>` : ""}${aiBadge(c)}${c.reviewer ? `<div class="sub">by ${esc(c.reviewer)}</div>` : ""}</td></tr>`,
    )
    .join("");
  if (fId) {
    const tr = $(`#qBody tr[data-id="${+fId}"]`),
      el = tr && (tr.querySelector(fSel) || tr.querySelector("a"));
    if (el) el.focus({preventScroll: true});
  }
  // cards waiting in the person's other batches: the queue opens on the newest one only, and nothing else named the others
  const more =
    Q.s === "pending"
      ? S.BATCHES.filter(
          b => b.pending && b.batch !== Q.batch && (b.own || (b.batch === "__none__" && S.ME && S.ME.role !== "admin")),
        )
      : [];
  $("#qOther").hidden = !Q.batch || !more.length;
  if (more.length)
    $("#qOther").innerHTML =
      `${more.reduce((n, b) => n + b.pending, 0)} more to review in your other batches: ` +
      more
        .slice(0, 5)
        .map(
          b =>
            `<a href="#queue?s=pending&batch=${esc(encodeURIComponent(b.batch))}">${esc(b.batch_label || b.batch)}</a> (${b.pending})`,
        )
        .join(", ") +
      (more.length > 5 ? ` and ${more.length - 5} more under “More batches…”` : "") +
      ".";
  const anyFilter = Q.na || Q.att || Q.nx || Q.dup || Q.text,
    // audit 2026-10: a paged All batches list only knows the total of the status shown (X-Total)
    paged = Q.batch === "" && Q.cardsFor === "" && Q.total != null,
    kind = `${Q.arch ? "archived " : ""}${Q.s ? Q.s + " " : ""}cards${Q.batch ? " in this batch" : ""}`;
  $("#qEmpty").hidden = rows.length > 0;
  if (paged && Q.total > Q.cards.length)
    $("#qEmpty").textContent =
      `No match in the first ${Q.cards.length} of ${Q.total} cards. Load more to look further.`;
  else if (!Q.cards.length && !Q.arch && (Q.batch ? !anyFilter : !S.BATCHES.length))
    $("#qEmpty").textContent = "No cards yet. Go to “Scan cards” to add some.";
  else if (anyFilter)
    $("#qEmpty").textContent = `No ${kind} match. ${Q.s ? "Try “All”, or clear" : "Clear"} the filters or search.`;
  else
    $("#qEmpty").textContent =
      `No ${kind}. ` + (Q.s === "pending" ? "See “All”, or go to Export." : "See “Pending” or “All”.");
  if (
    !rows.length &&
    Q.batch &&
    Q.s === "pending" &&
    !anyFilter &&
    Q.cards.length &&
    Q.cardsFor === Q.batch &&
    !(Q.reading && Q.batch === Q.reading)
  )
    $("#qEmpty").innerHTML =
      `<b>✓ ${more.length ? "This batch is done" : "All done"}:</b> no pending cards in ${esc(($("#fBatch").selectedOptions[0] || {}).textContent || "this batch")}.` +
      (Q.cards.some(c => c.status === "approved")
        ? ` <a href="#export" data-export-from="${esc(Q.batch || "")}">Export it</a>`
        : " Nothing to export: no card was approved."); // round 20   // round 15 (part-timer r14)
  if (!rows.length && Q.reading && Q.batch === Q.reading)
    $("#qEmpty").innerHTML =
      `<span class="spin" aria-hidden="true"></span> Reading your newest batch. Cards appear as they finish.`;
  $("#archiveBatch").disabled = !Q.batch || Q.arch;
  {
    const vis = new Set(rows.map(c => c.id));
    [...Q.sel].forEach(i => {
      if (!vis.has(i)) Q.sel.delete(i);
    });
    $("#selAll").checked = Q.sel.size > 0;
    if (!Q.sel.size) $("#selNote").hidden = true;
    syncSel();
  }
  scheduleQueuePoll(); // newcomer r9 N3: the header box, the note and the button count always agree; audit 2026-10: a Set, not O(n²) (a shown card always has the shown status)
  const inB = Q.cardsFor === Q.batch ? Q.cards.filter(c => inBatch(c, Q.batch)) : [],
    cnt = {pending: 0, approved: 0, rejected: 0, "": inB.length};
  inB.forEach(c => cnt[c.status]++);
  $$("#statusTabs button").forEach(b => {
    let n;
    if (!paged) n = `(${cnt[b.dataset.s]})`;
    else if (b.dataset.s === Q.s) n = `(${Q.total})`;
    else n = "";
    b.querySelector("span").textContent = n;
  });
  $("#qMore").hidden = !(paged && Q.total > Q.cards.length);
  if (!$("#qMore").hidden) $("#qMoreBtn").textContent = `Load more (${Q.cards.length} of ${Q.total} shown)`;
}
$("#qBody").addEventListener("click", e => {
  const tr = e.target.closest("tr");
  if (!tr) return;
  const id = +tr.dataset.id,
    box = e.target.closest("td")?.querySelector(".sel");
  // the whole cell ticks the box: a click just beside the small square used to open the card
  if (box) {
    if (e.target !== box) box.checked = !box.checked;
    box.checked ? Q.sel.add(id) : Q.sel.delete(id);
    syncSel();
    return;
  }
  if (e.target.tagName !== "A") location.hash = "review/" + id;
});
// audit 2026-10 C9: "Export it" used an inline onclick, which the CSP (script-src 'self') blocks; one delegated listener instead
$("#qEmpty").addEventListener("click", e => {
  const a = e.target.closest("a[data-export-from]");
  if (a) SS.exportFrom = a.dataset.exportFrom;
});
function tickRows() {
  $$("#qBody tr").forEach(tr => {
    const x = tr.querySelector(".sel");
    if (x) x.checked = Q.sel.has(+tr.dataset.id);
  });
}
$("#selAll").closest("th").onclick = e => {
  if (e.target.id !== "selAll") $("#selAll").click(); // its whole cell too
};
// round 8 (newcomer r8 N1): the header box selects YOUR cards (cards in batches you scanned); other people's cards only on request
$("#selAll").onchange = e => {
  const rows = filtered().filter(c => inBatch(c, Q.batch)),
    mine = rows.filter(c => MINE.has(c.batch)),
    others = rows.filter(c => !MINE.has(c.batch));
  Q.sel.clear();
  if (e.target.checked) mine.forEach(c => Q.sel.add(c.id));
  tickRows();
  const n = $("#selNote");
  if (e.target.checked && others.length) {
    n.hidden = false;
    n.innerHTML = `Selected <b>${mine.length}</b> of <b>your</b> cards. ${others.length} from other people were <b>not</b> selected. <button type="button" class="link" id="selOthers">Select theirs too</button>`;
    $("#selOthers").onclick = () => {
      others.forEach(c => Q.sel.add(c.id));
      tickRows();
      n.textContent = `Selected ${plural(Q.sel.size, "card")}, including ${others.length} from other people's batches.`;
      syncSel();
    };
  } else if (e.target.checked) {
    n.hidden = false;
    n.textContent = `${mine.length} selected.`;
  } else n.hidden = true;
  syncSel();
};
function syncSel() {
  const n = Q.sel.size;
  $("#bulkApprove").disabled = $("#bulkReject").disabled = !n;
  // round 12 (newcomer r10 N3): the "Selected N" note is recounted from the real selection every time (it said 29 while the
  // button said 24 once other people's cards changed under "All batches")
  {
    const nt = $("#selNote");
    if (nt && !nt.hidden && !$("#selOthers")) {
      const sc = Q.cards.filter(c => Q.sel.has(c.id)),
        om = sc.filter(c => !MINE.has(c.batch)).length;
      nt.textContent = n ? `${n} selected` + (om ? `, ${om} from other people's batches.` : ".") : "";
      if (!n) nt.hidden = true;
    } else if (nt && !nt.hidden && $("#selOthers")) {
      const b_ = nt.querySelector("b");
      if (b_) b_.textContent = String(n);
    }
  }
  $("#bulkApprove").textContent = n ? `Approve ${n} selected card${n > 1 ? "s" : ""}` : "Approve selected";
  $("#bulkReject").textContent = n ? `Reject ${n} selected card${n > 1 ? "s" : ""}` : "Reject selected";
}
async function bulk(status, btn) {
  const ids = [...Q.sel];
  if (!ids.length) return;
  $("#bulkApprove").disabled = $("#bulkReject").disabled = true; // round 15 (reviewer r14): both off while one runs
  try {
    return await bulk_(status, btn, ids);
  } finally {
    syncSel();
  }
}
// round 17 (newcomer r16 #2): "Approve all 1" read oddly: natural wording for 1 and 2
function cardLink(id) {
  return `<a href="#review/${id}" aria-label="Open card #${id}">#${id}</a>`;
}
const allN17 = n => `Approve ${n}`; // round 21 (newcomer r20): one approve label
const cap17 = (xs, f, n = 10) =>
  xs.slice(0, n).map(f).join("") +
  (xs.length > n ? `<li>…and ${xs.length - n} more (open the cards from the queue)</li>` : "");
async function bulk_(status, btn, ids) {
  const sel = Q.cards.filter(c => Q.sel.has(c.id)),
    decided = sel.filter(c => c.status !== "pending" && c.status !== status);
  const verb = status === "approved" ? "Approve" : "Reject";
  const mineSel = sel.filter(c => MINE.has(c.batch)),
    oth = sel.filter(c => !MINE.has(c.batch));
  const byB = {};
  oth.forEach(c => {
    const k = c.batch_label || c.batch || "no batch";
    byB[k] = (byB[k] || 0) + 1;
  });
  const whose =
    `<p>Whose cards: <b>${mineSel.length}</b> from your batches` +
    (oth.length
      ? `, <b>${oth.length}</b> from <b>other people's</b> batches (${esc(
          Object.entries(byB)
            .map(([k, n]) => `${k}: ${n}`)
            .join("; "),
        )})`
      : "") +
    ".</p>";
  // round 14 (coordinator r6): ONE question for an approve: the server's dry run lists what would be skipped (with the
  // field), the cross-batch look-alikes and the cards whose AI check hasn't finished, before anything changes
  let pre = null;
  if (status === "approved") {
    await busy(btn, "Checking…", async () => {
      try {
        pre = await post("/api/cards-bulk", {
          ids,
          status,
          confirm_redecide: true,
          dry_run: true,
          batch: Q.batch || "all",
          versions: Object.fromEntries(sel.map(c => [c.id, c.version])),
        });
      } catch (e) {
        toast("Couldn't check the cards: " + e.message, 6000);
      }
    });
    if (!pre) {
      syncSel();
      return;
    }
  }
  const lk0 = pre ? pre.lookalikes || [] : [],
    ai0 = pre ? pre.ai_pending || [] : [],
    sk0 = pre ? pre.skipped || [] : [],
    chk0 = pre ? pre.to_check || [] : [],
    new0 = pre ? pre.crm_new || [] : [];
  // round 16 (reviewer r15 N2, coordinator r15 #6): words instead of raw scores, and long lists are capped
  const why16 = w =>
    String(w || "")
      .replace(/\bname~[\d.]+/g, "similar name")
      .replace(/\borg~[\d.]+/g, "similar company")
      .replace(/\bemail exact\b/g, "same email")
      .replace(/\bphone exact\b/g, "same phone");
  // round 21 (r20 bots): about 5 short lines; ids and reasons behind "Show" / More
  const show = (n, inner) => `<details class="more small"><summary>Show ${n}</summary><ul>${inner}</ul></details>`;
  const line = [];
  if (sk0.length)
    line.push(
      `<li><b>${plural(sk0.length, "card")}</b> can't be approved yet. ${show(
        sk0.length,
        cap17(sk0, x => `<li>${cardLink(x.id)}: ${esc(why16(x.why))}</li>`),
      )}</li>`,
    );
  if (chk0.length) {
    const byAi = chk0.filter(x => x.ai);
    line.push(
      `<li><b>${plural(chk0.length, "card")}</b> ${chk0.length === 1 ? "has" : "have"} something to check${byAi.length ? ` (${byAi.length} filled by the AI)` : ""}. ${show(
        chk0.length,
        cap17(
          byAi.concat(chk0.filter(x => !x.ai)),
          x => `<li>${cardLink(x.id)}: ${esc(x.fields.map(k => LABEL[k] || k).join(", "))}</li>`,
          50,
        ),
      )}</li>`,
    );
  }
  if (ai0.length) line.push(`<li>${plural(ai0.length, "card")}: AI check not finished (approving cancels it).</li>`);
  if (lk0.length)
    line.push(
      `<li>${plural(lk0.length, "card")} may be approved in another batch already. ${show(
        lk0.length,
        cap17(lk0, w => `<li>${cardLink(w.id)}: ${esc(why16(w.why))}</li>`),
      )}</li>`,
    );
  for (const held of [true, false]) {
    const xs = new0.filter(x => !!x.held === held),
      it = xs.length === 1 ? "it" : "them",
      then = held
        ? `The MC Trade file leaves ${it} out until you say on the card who it is`
        : `Approve adds ${it} as new`;
    if (xs.length)
      line.push(
        `<li>${plural(xs.length, "card")} may already be in MC Trade. ${then}. ${show(
          xs.length,
          cap17(xs, x => `<li>${cardLink(x.id)}: ${esc(x.name)}${x.sample ? " (practice contacts)" : ""}</li>`),
        )}</li>`,
      );
  }
  if (decided.length) line.push(`<li>${plural(decided.length, "card")} already decided.</li>`);
  const preHtml = line.length ? `<ul>${line.join("")}</ul>` : "";
  const alike = new Set(lk0.map(w => w.id)),
    open = new Set(chk0.map(x => x.id)),
    noAlike = pre ? (pre.would_approve || []).filter(i => !alike.has(i)).length : 0,
    restN = pre ? (pre.would_approve || []).filter(i => !alike.has(i) && !open.has(i)).length : 0;
  const goN = pre ? (pre.would_approve || []).length : ids.length; // round 16 (newcomer r15 #1): the button counts what really happens
  let goBtns = [];
  if (lk0.length || chk0.length)
    goBtns = [
      ...(restN
        ? [
            {
              label: `Approve the other ${restN}` + (chk0.length ? "" : ", leave the look-alikes pending"),
              cls: "ok",
              value: "rest",
            },
          ]
        : []),
      ...(lk0.length && noAlike > restN
        ? [{label: `Approve ${noAlike}, leave the look-alikes pending`, value: "noalike"}]
        : []),
      {label: allN17(goN), value: lk0.length ? "goxb" : "go"},
    ];
  else if (goN) goBtns = [{label: `${verb} ${goN}`, cls: status === "approved" ? "ok" : "danger", value: "go"}];
  const r = await ask({
    title:
      pre && !goN
        ? `None of the ${plural(ids.length, "card")} can be approved yet`
        : `${verb} ${plural(pre ? goN : ids.length, "card")}?`,
    html:
      preHtml +
      `<details class="more small"><summary>More</summary><p>As reviewer <b>${esc(who())}</b>.</p>${whose}</details>`,
    buttons: [
      ...goBtns,
      ...(oth.length && mineSel.length ? [{label: `${verb} only my ${mineSel.length}`, value: "mine"}] : []),
      ...(decided.length ? [{label: `${verb}, but leave already-decided cards alone`, value: "pendingonly"}] : []),
      {label: "Cancel", value: null, primary: true, focus: true},
    ],
  });
  if (!r.value) {
    syncSel();
    return;
  }
  if (r.value === "mine") {
    ids.splice(0, ids.length, ...mineSel.map(c => c.id));
    sel.splice(0, sel.length, ...mineSel);
  }
  let res = null,
    xbOk = r.value === "goxb",
    ids_ = ids;
  if (r.value === "rest" || r.value === "noalike")
    ids_ = ids.filter(i => !alike.has(i) && !(r.value === "rest" && open.has(i)));
  if (["goxb", "rest", "noalike"].includes(r.value)) r.value = "go";
  for (let round = 0; round < 3; round++) {
    // round 9 (coordinator N7): cross-batch look-alikes are asked about BEFORE approving
    let ask_ = null;
    await busy(btn, "Working…", async () => {
      try {
        const versions = Object.fromEntries(sel.filter(c => ids_.includes(c.id)).map(c => [c.id, c.version]));
        res = await post("/api/cards-bulk", {
          ids: ids_,
          status,
          confirm_redecide: r.value !== "pendingonly",
          confirm_cross_batch: xbOk,
          versions,
          batch: Q.batch || "all",
        });
        // round 20 (datamanager r19): the list shows the new status at once (it showed Pending until a reload)
        const upd_ = new Set((res.updated || []).map(x => +(x.id ?? x)));
        Q.cards.forEach(c => {
          if (upd_.has(c.id)) c.status = status;
        });
        renderQueue();
        Q.sel.clear();
        $("#selNote").hidden = true;
        await loadQueue(true);
      } catch (e) {
        if (e.data?.need === "confirm_cross_batch") ask_ = e.data;
        else toast("Not saved: " + e.message, 5000);
      }
    });
    if (!ask_) break;
    const lk = ask_.lookalikes || [],
      rest = ids_.filter(i => !lk.some(w => w.id === i));
    const a = await ask({
      title: "Same person already approved in another batch?",
      html: `<p>${esc(ask_.error)}</p><ul>${cap17(lk, w => `<li>${cardLink(w.id)}: ${esc(w.why)}</li>`)}</ul><p class="small">The same person may go to MC Trade twice. Approving anyway is noted in history.</p>`,
      buttons: [
        ...(rest.length
          ? [{label: `Approve the other ${rest.length}, leave these pending`, cls: "ok", value: "rest"}]
          : []),
        {label: allN17(ids_.length), value: "all"},
        {label: "Cancel (nothing changes)", value: null, primary: true, focus: true},
      ],
    });
    if (!a.value) {
      res = null;
      break;
    }
    if (a.value === "all") xbOk = true;
    else ids_ = rest;
  }
  syncSel(); // newcomer r8 N7: the result dialog no longer sits inside busy(), so no stale "(3)" label behind it
  if (res) {
    const warn = res.warnings || [];
    const msg =
      `Done: ${plural(res.updated.length, "card")} ${status}.` +
      (res.skipped.length ? ` ${res.skipped.length} skipped (still pending: open them from the queue).` : "") +
      (warn.length ? ` ${plural(warn.length, "card")} may be approved in another batch already.` : ""); // round 21: no second dialog repeating the list
    toast(msg, res.skipped.length || warn.length ? 7000 : 4500, res.updated.length > 0);
    refreshUndo();
    refreshCounts(); // round 12 (reviewer r10): nav badge follows a bulk decision
  }
  syncSel();
  setTimeout(syncSel, 0); // busy() restored the old label ("… (3)"); show the real count
}
$("#bulkApprove").onclick = e => bulk("approved", e.currentTarget);
$("#bulkReject").onclick = e => bulk("rejected", e.currentTarget);
// what an archive would hide from the exports, from the server; false = it could not be asked (nothing is archived then)
async function archiveWarn(body) {
  let d;
  try {
    d = await post("/api/batches/archive", {...body, dry_run: true});
  } catch (e) {
    toast("Not archived: " + e.message, 6000);
    return false;
  }
  const w = [
    d.not_exported && `${plural(d.not_exported, "approved card")} not exported yet`,
    d.pending && `${plural(d.pending, "card")} still pending`,
  ].filter(Boolean);
  return w.length
    ? `<p class="alert bad"><b>${w.join(", ")}.</b> Archived cards can't be exported until you bring them back.</p>`
    : "";
}
$("#archiveBatch").onclick = async e => {
  const btn = e.currentTarget;
  const opt = $("#fBatch").selectedOptions[0];
  if (!Q.batch) return;
  const warn = await archiveWarn({batch: Q.batch});
  if (warn === false) return;
  const r = await ask({
    title: "Archive this batch?",
    html: `<p><b>${esc(opt.textContent)}</b> will be hidden from the queue and exports. Nothing is deleted. Tick “Show archived” to see it or bring it back.</p>${warn}`,
    buttons: [
      {label: "Archive batch", cls: "primary", value: 1, primary: true},
      {label: "Cancel", value: null},
    ],
  });
  if (!r.value) return;
  await busy(btn, "Archiving…", async () => {
    const x = await post("/api/batches/archive", {batch: Q.batch});
    Q.batch = "";
    pushQueueState();
    toast(`${plural(x.archived, "card")} archived.`, 4500, x.archived > 0);
    await loadQueue();
  });
};
$("#archiveAll").onclick = async e => {
  const btn = e.currentTarget;
  const warn = await archiveWarn({batch: "__all__"});
  if (warn === false) return;
  const r = await ask({
    title: "Archive all test data?",
    html: `<p>Hides every card in the queue from the queue and exports. Nothing is deleted. Undo brings them back; later, tick “Show archived” in the Review queue.</p>${warn}`,
    input: {label: "Type CLEAR to confirm", required: "Type CLEAR to confirm."},
    buttons: [
      {label: "Archive everything", cls: "danger", value: 1, needInput: true, primary: true},
      {label: "Cancel", value: null},
    ],
  });
  if (!r.value) return;
  if (r.input.trim() !== "CLEAR") {
    toast("Not cleared: you didn't type CLEAR.");
    return;
  }
  await busy(btn, "Clearing…", async () => {
    const x = await post("/api/batches/archive", {batch: "__all__", confirm: "CLEAR"});
    toast(`${plural(x.archived, "card")} archived. The review queue is now empty.`, 4500, x.archived > 0);
    await loadQueue();
  });
};
export {Q, STATUS, applyQueueState, confBar, loadQueue, renderQueue};
