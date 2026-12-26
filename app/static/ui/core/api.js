// Talking to the server: call()/post(), the shared sign-in handling and downloads.
import {S} from "./state.js";
import {$, $$} from "./dom.js";
import {dropDraft, saveDraft} from "./store.js";

// the app version this page was loaded with (main.js?v=…, set by the server); modules have no document.currentScript
const ASSET_V =
  ((document.querySelector('script[type="module"][src*="/static/ui/main.js"]') || {}).src || "").match(
    /[?&]v=([0-9a-f]+)/,
  )?.[1] || "";
const csrf = () => (document.cookie.match(/(?:^|; )gac_csrf=([^;]*)/) || [])[1] || "";
// v0.4.3 #2: GETs made within a minute of a click/key say so; timed polling doesn't, so it never keeps a session alive
let LAST_INPUT = Date.now();
["pointerdown", "keydown", "wheel", "touchstart"].forEach(e =>
  addEventListener(
    e,
    () => {
      LAST_INPUT = Date.now();
    },
    {passive: true, capture: true},
  ),
);
async function call(u, o = {}) {
  if (o.method && o.method !== "GET") o.headers = {...(o.headers || {}), "X-CSRF-Token": csrf()};
  else if (Date.now() - LAST_INPUT < 60000) o.headers = {...(o.headers || {}), "X-User-Active": "1"};
  const r = await fetch(u, o);
  let j = null;
  try {
    j = await r.json();
  } catch {}
  const av = r.headers.get("X-GAC-Asset"); // round 9: the app was updated while this tab was open
  if (av && ASSET_V && av !== ASSET_V && !$("#verWarn")) {
    // photos waiting to upload exist only in this page (gacBusy is set by views/upload.js, which core must not import)
    const photos = window.gacBusy && window.gacBusy();
    if (!photos && !S.dirty && !S.setDirty && !S.SAVING && !$("#dlg").open && !$$('[aria-busy="true"]').length) {
      saveDraft();
      location.reload();
    } // round 11 (newcomer r10): never mid-action
    else {
      document.body.insertAdjacentHTML(
        "afterbegin",
        `<div id="verWarn" class="alert" role="alert">The scanner was updated. Save your work, then <button type="button" class="link" id="verReload">reload the page</button>.</div>`,
      );
      $("#verReload").onclick = () => location.reload();
    } // audit 2026-10: a javascript: URL is blocked by the CSP
  }
  const uid = r.headers.get("X-GAC-User");
  if (S.ME && uid && uid !== String(S.ME.id) && !$("#swapWarn")) {
    // another tab signed this browser in as someone else
    document.body.insertAdjacentHTML(
      "afterbegin",
      `<div id="swapWarn" class="alert bad" role="alert">Someone else signed in on this browser in another tab, so your actions would be saved under <b>their name</b>. <a href="/ui">Reload</a> or sign in again.</div>`,
    );
  }
  if (r.status === 304 && o.meta && o.headers?.["If-None-Match"]) {
    o.meta.unchanged = true;
    return null;
  }
  if (!r.ok) throw httpError(handleAuth(r.status, j) || "Server error " + r.status, r.status, j || {});
  if (o.meta) o.meta.headers = r.headers; // audit 2026-10: paged lists read X-Total
  const sm = o.method === "POST" && u.match(/^\/api\/cards\/(\d+)$/);
  if (sm) dropDraft(+sm[1]); // saved: the draft is no longer needed
  return j;
}
// audit 2026-10: ONE place for an expired session, used by call(), the downloads (fetchOk) and the uploads. While photos are
// still waiting to upload, a 401 pauses the uploads (the photos stay in this tab) instead of leaving the page for /login.
// The Scan page registers that pause (core must not import a page: views/upload.js imports this module).
let uploadsHeld = () => false;
const onSignInLost = fn => {
  uploadsHeld = fn;
};
// 2026-12: with a temporary password the server answers nothing else; header.js registers the box that asks for a new one
let askNewPw = () => {};
const onTemporaryPw = fn => {
  askNewPw = fn;
};
function handleAuth(status, j) {
  if (j && j.need === "change_password") askNewPw();
  if (status !== 401) return (j && (j.error || j.detail)) || null;
  if (uploadsHeld()) return "Your sign-in expired. Sign in again: the waiting photos upload after that.";
  saveDraft();
  S.dirty = S.setDirty = false; // nothing can be saved any more, so the browser must not ask to stay
  location.href = "/login?out=expired&next=" + encodeURIComponent("/ui" + location.hash);
  return "Please sign in.";
}
async function fetchOk(u, method = "GET") {
  // audit 2026-10: downloads need the raw Response (a Blob), but errors are handled like call()'s
  const headers = method === "GET" ? {} : {"X-CSRF-Token": csrf()};
  const r = await fetch(u, {credentials: "same-origin", method, headers});
  if (r.ok) return r;
  let j = {};
  try {
    j = await r.json();
  } catch {}
  throw httpError(handleAuth(r.status, j) || r.statusText || "Server error " + r.status, r.status, j);
}
function httpError(msg, status, data) {
  const e = new Error(msg);
  e.status = status;
  e.data = data;
  return e;
}
const post = (u, b) =>
  call(u, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(b)});
export {call, csrf, fetchOk, onSignInLost, onTemporaryPw, post};
