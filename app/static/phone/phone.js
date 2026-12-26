"use strict";
// Phone mode page. Works over plain http on the LAN: photos come from <input capture="environment"> (opens the camera app).
// Live preview (getUserMedia) is only offered where the browser allows it (secure context: https / localhost).
const $ = s => document.querySelector(s);
const csrf = () => (document.cookie.match(/(?:^|; )gac_phone_csrf=([^;]+)/) || [])[1] || "";
const shots = {front: null, back: null};
const sent = [];
let target = "front",
  stream = null,
  expires = 0,
  sending = false,
  cards = 0, // sent from this page, over all its codes
  named = ""; // the batch name this page's code got on the computer
const taking = {front: 0, back: 0}, // number of the newest photo of each side, and whether it is still being made ready
  wait = {front: false, back: false};
// 2026-12: the photos exist only in this page, so it stays open when the code has ended. The new code opens in a page of its own,
// and both pages share its cookies.
const AGAIN = "then come back to this page and press Send again.",
  ENDED = "This code has ended. Scan a new code, " + AGAIN,
  UNREACHABLE = "Can't reach the computer. Check the Wi-Fi. If the code has ended, scan a new one, " + AGAIN;
const plain = e => (e instanceof TypeError ? UNREACHABLE : e.message); // fetch: "Failed to fetch", "Load failed"
function isPdf(f) {
  return /\.pdf$/i.test(f.name || "") || f.type === "application/pdf";
}
function msg(t, err) {
  $("#msg").textContent = t;
  $("#msg").className = err ? "err" : "";
}
async function shrink(file, max = 2400) {
  // smaller upload, faster on Wi-Fi; the computer reads up to this size anyway
  if (isPdf(file)) return file; // round 18: PDFs go as they are
  try {
    const bm = await createImageBitmap(file, {imageOrientation: "from-image"});
    const s = Math.min(1, max / Math.max(bm.width, bm.height));
    if (s === 1 && file.size < 4e6) return file;
    const c = document.createElement("canvas");
    c.width = Math.round(bm.width * s);
    c.height = Math.round(bm.height * s);
    c.getContext("2d").drawImage(bm, 0, 0, c.width, c.height);
    return await new Promise(r => c.toBlob(b => r(b || file), "image/jpeg", 0.9));
  } catch {
    return file;
  }
}
// 2026-12: Send could still be pressed while a retaken photo was being made ready, and sent the old one
async function take(side, photo) {
  const n = ++taking[side];
  wait[side] = true;
  setShot(side, null);
  const blob = await photo;
  if (n !== taking[side]) return; // taken once more meanwhile
  wait[side] = false;
  setShot(side, blob);
}
// no new photo while a card is on its way: when that fails, Send must find the same front and back again, not one of the next card
function sendOff() {
  for (const b of ["#bFront", "#bBack", "#bFile", "#snap", "#camApp"]) $(b).disabled = sending;
  return ($("#send").disabled = sending || wait.front || wait.back || !shots.front);
}
function setShot(side, blob) {
  shots[side] = blob;
  const img = side === "front" ? $("#pFront") : $("#pBack");
  if (img.dataset.url) URL.revokeObjectURL(img.dataset.url);
  if (blob) {
    img.dataset.url = URL.createObjectURL(blob);
    img.src = img.dataset.url;
  } else img.removeAttribute("src");
  sendOff();
  const b = $(side === "front" ? "#bFront" : "#bBack");
  if (blob) b.textContent = "Retake";
  else b.textContent = side === "front" ? "📷 Front" : "📷 Back";
}
function pick(side) {
  target = side;
  if (stream) {
    $("#live").hidden = false;
    $("#live").scrollIntoView({behavior: "smooth"});
    return;
  }
  $(side === "front" ? "#fFront" : "#fBack").click();
}
$("#bFront").onclick = () => pick("front");
$("#bBack").onclick = () => pick("back");
// audit 2026-10: the phone's camera app takes a sharper photo than a 1920x1080 preview frame (better for reading), so it is
// offered even while the live preview is on
$("#camApp").onclick = () => $(target === "back" ? "#fBack" : "#fFront").click();
$("#fFront").onchange = async e => {
  const f = e.target.files[0];
  e.target.value = "";
  if (f) await take("front", shrink(f));
};
$("#bFile").onclick = () => $("#fFile").click(); // round 18: saved photo / HEIC / PDF (no camera)
$("#fFile").onchange = async e => {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  await take("front", shrink(f));
  if (isPdf(f)) msg(`PDF “${f.name}” chosen. Each card in it becomes a card. Tap Send.`);
};
$("#fBack").onchange = async e => {
  const f = e.target.files[0];
  e.target.value = "";
  if (f) await take("back", shrink(f));
};

/* ---- live preview with a light "card in frame" detector (secure context only) ---- */
async function startLive() {
  if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    $("#camNote").textContent =
      "Live preview needs a secure (https) connection, which the office network doesn't have, so the phone's own camera app opens instead. That works the same.";
    return;
  }
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: {facingMode: {ideal: "environment"}, width: {ideal: 1920}, height: {ideal: 1080}},
      audio: false,
    });
    if (document.hidden) {
      stopLive(true);
      return;
    } // hidden while the permission prompt was open
    const v = $("#video");
    v.srcObject = stream;
    await v.play();
    $("#live").hidden = false;
    detect();
    $("#camNote").textContent =
      "Live preview on. The frame turns green when a card fills it. For the sharpest photo, tap “Use camera app”.";
  } catch {
    stream = null;
    $("#camNote").textContent = "Camera permission was not given, so the camera app is used instead.";
  }
}
// audit 2026-10: the camera (and the 4 Hz detect loop) kept running while the page was hidden. Stop the tracks when the page
// is hidden and start the preview again when it comes back.
let liveWanted = false,
  detGen = 0;
function stopLive(keep) {
  liveWanted = !!keep && (liveWanted || !!stream);
  detGen++;
  if (stream) stream.getTracks().forEach(t => t.stop());
  stream = null;
  const v = $("#video");
  if (v) v.srcObject = null;
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    if (stream) stopLive(true);
  } else if (liveWanted && !stream) {
    liveWanted = false;
    startLive();
  }
});
addEventListener("pagehide", () => stopLive(false));
function detect() {
  // compares edge strength along the guide's border vs. the middle: cheap, no library needed
  const v = $("#video"),
    c = document.createElement("canvas"),
    W = 160,
    H = 90;
  c.width = W;
  c.height = H;
  const g = c.getContext("2d", {willReadFrequently: true});
  const gen = ++detGen;
  const tick = () => {
    if (!stream || gen !== detGen || document.hidden) return;
    if (v.videoWidth) {
      g.drawImage(v, 0, 0, W, H);
      const d = g.getImageData(0, 0, W, H).data,
        L = (x, y) => {
          const i = (y * W + x) * 4;
          return d[i] * 0.3 + d[i + 1] * 0.59 + d[i + 2] * 0.11;
        };
      const x0 = Math.round(W * 0.06),
        x1 = Math.round(W * 0.94),
        y0 = Math.round(H * 0.14),
        y1 = Math.round(H * 0.86);
      let e = 0,
        n = 0;
      for (let x = x0; x < x1; x += 2) {
        e += Math.abs(L(x, y0 - 2) - L(x, y0 + 2)) + Math.abs(L(x, y1 - 2) - L(x, y1 + 2));
        n += 2;
      }
      for (let y = y0; y < y1; y += 2) {
        e += Math.abs(L(x0 - 2, y) - L(x0 + 2, y)) + Math.abs(L(x1 - 2, y) - L(x1 + 2, y));
        n += 2;
      }
      $(".guide").classList.toggle("ok", e / n > 18);
    }
    setTimeout(tick, 250);
  };
  tick();
}
$("#snap").onclick = async () => {
  const v = $("#video");
  if (!stream || !v.videoWidth) return; // audit 2026-10: the preview is restarting (page was hidden)
  const c = document.createElement("canvas");
  c.width = v.videoWidth;
  c.height = v.videoHeight;
  c.getContext("2d").drawImage(v, 0, 0);
  const side = target;
  await take(side, new Promise(r => c.toBlob(r, "image/jpeg", 0.9)));
  if (side === "front" && !shots.back) {
    target = "back";
    msg("Front captured. Turn the card over for the back, or tap Send.");
  }
};

/* ---- upload ---- */
$("#batch").value = localStorage.getItem("gacBatch") || "";
$("#batch").onchange = () => {
  localStorage.setItem("gacBatch", $("#batch").value.trim());
  localStorage.setItem("gacBatchOf", named);
};
$("#send").onclick = async () => {
  if (sendOff()) return;
  sending = true;
  sendOff();
  msg("Sending…");
  const {front, back} = shots;
  const fd = new FormData();
  fd.append("image", front, "front.jpg");
  if (back) fd.append("back", back, "back.jpg");
  fd.append("batch_label", $("#batch").value.trim());
  try {
    const r = await fetch("/m/api/upload", {
      method: "POST",
      body: fd,
      headers: {"X-CSRF-Token": csrf()},
      credentials: "same-origin",
    });
    const j = await r.json().catch(() => ({}));
    if (r.status === 401) ended();
    if (!r.ok) throw new Error(r.status === 401 ? ENDED : j.error || `Upload failed (${r.status}).`);
    expires = j.expires; // each photo keeps the code working for longer
    left();
    cards = Math.max(cards + 1, j.uploads); // a new code counts from 1 again
    const ids = j.jobs && j.jobs.length ? j.jobs : [j.job]; // round 18: a PDF or a sheet of cards is several cards
    ids.forEach((id, k) =>
      sent.unshift({
        id,
        state: "queued",
        n: ids.length > 1 ? `${cards}.${k + 1}` : cards,
        back: ids.length === 1 && !!back && !j.back_skipped,
      }),
    );
    setShot("front", null);
    setShot("back", null);
    target = "front";
    // a back can only go with ONE card: with several on the front photo (or a PDF) nobody knows whose it is
    const noBack = j.back_skipped ? " The back photo was not used: send a card with a back on its own." : "";
    msg(
      ids.length > 1
        ? `Upload ${cards} sent: ${ids.length} cards found.${noBack} Ready for the next one.`
        : `Card ${cards} sent${j.ahead ? ` (${j.ahead} ahead in the queue)` : ""}.${noBack} Ready for the next card.`,
    );
    render();
    poll();
  } catch (e) {
    msg(plain(e), true);
  } finally {
    sending = false;
    sendOff();
  }
};
const WORDS = {
  queued: "waiting",
  reading: "reading…",
  done: "✓ in review queue",
  error: "⚠ not added",
  splitting: "reading PDF…",
  split: "✓ PDF read",
  cancelled: "stopped",
  sent: "✓ sent to the computer",
};
function render() {
  $("#count").textContent = sent.length;
  $("#list").innerHTML = sent
    .map(
      (s, i) =>
        `<li><span>Card ${s.n}${s.back ? " (front + back)" : ""}</span><span>${WORDS[s.state] || s.state}${s.canRetry ? ` <button type="button" class="again" data-i="${i}">Try again</button>` : ""}</span></li>`,
    )
    .join("");
  sent.forEach((s, i) => {
    if (!s.note) return;
    const p = document.createElement("p"); // the server's words: text, never HTML
    p.textContent = s.note;
    $("#list").children[i].append(p);
  });
}
// a photo that couldn't be read: this page no longer has it, the computer keeps it for a day and reads it again
$("#list").onclick = async e => {
  const s = sent[e.target.dataset.i];
  if (!s) return;
  e.target.disabled = true; // the list is drawn anew below
  try {
    const r = await fetch(`/m/api/jobs/${s.id}/retry`, {
      method: "POST",
      headers: {"X-CSRF-Token": csrf()},
      credentials: "same-origin",
    });
    const j = await r.json().catch(() => ({}));
    if (r.status === 401) ended();
    if (!r.ok) throw new Error(r.status === 401 ? ENDED : j.error || `That didn't work (${r.status}).`);
    s.state = "queued";
    s.canRetry = false;
    msg("");
  } catch (x) {
    msg(plain(x), true);
  }
  render();
  poll();
};
let pT = null;
async function poll() {
  clearTimeout(pT);
  const asked = [...sent];
  try {
    const r = await fetch("/m/api/jobs", {credentials: "same-origin"});
    if (r.status === 401) return ended();
    const j = await r.json();
    // a new code knows only its own photos: for the ones before it there is no more news
    for (const s of asked)
      if (!j.jobs.some(x => x.id === s.id)) {
        s.canRetry = false;
        if (["queued", "reading", "splitting"].includes(s.state)) s.state = "sent";
      }
    for (const x of j.jobs) {
      const s = sent.find(y => y.id === x.id);
      if (s) Object.assign(s, {state: x.state, canRetry: !!x.can_retry, note: x.note});
    }
    // round 20: a PDF's cards appear one line each as its pages are read (the PDF line goes once it is read)
    for (const x of j.jobs)
      if (x.parent && !sent.some(y => y.id === x.id)) {
        const p = sent.find(y => y.id === x.parent);
        if (p) {
          p.kids = (p.kids || 0) + 1;
          sent.splice(sent.indexOf(p), 0, {id: x.id, state: x.state, n: `${p.n}.${p.kids}`, note: x.note});
        }
      }
    for (let i = sent.length - 1; i >= 0; i--) if (sent[i].state === "split") sent.splice(i, 1);
    render();
    if (sent.some(s => s.state === "queued" || s.state === "reading" || s.state === "splitting"))
      pT = setTimeout(poll, document.hidden ? 10000 : 3000); // audit 2026-10: slower while hidden
  } catch {
    pT = setTimeout(poll, 5000);
  }
}
async function state() {
  const r = await fetch("/m/api/state", {credentials: "same-origin"});
  if (r.status === 401) {
    location.href = "/m";
    return;
  }
  const j = await r.json();
  expires = j.expires;
  $("#who").textContent = `Connected to ${j.by}'s scanner. Cards go into their review queue.`;
  named = j.named;
  // 2026-12: a name typed here is remembered for the next codes, but not for one that has another name on the computer: that is
  // another event, and its cards went into the batch of the one before
  if (named && localStorage.getItem("gacBatch") && localStorage.getItem("gacBatchOf") !== named) {
    localStorage.removeItem("gacBatch");
    $("#batch").value = "";
  }
  if (!$("#batch").value && j.batch_label) $("#batch").value = j.batch_label;
}
function left() {
  const s = expires - Date.now() / 1000,
    m = Math.max(0, Math.round(s / 60));
  let t = "";
  if (expires < 0)
    t = "Code ended"; // the computer said so: the phone's own clock can be wrong
  else if (expires) t = m ? `${m} min left` : "expiring";
  $("#exp").textContent = t;
}
function ended() {
  expires = -1;
  left();
}
setInterval(left, 5000);
if ("serviceWorker" in navigator && window.isSecureContext)
  navigator.serviceWorker.register("/m/sw.js", {scope: "/m"}).catch(() => {});
state().then(() => ($("#exp").textContent = ""));
startLive();
