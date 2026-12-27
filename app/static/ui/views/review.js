// Review card: the form, drafts, AI suggestions, duplicates, approve/reject/save, prev/next.
import {S} from "../core/state.js";
import {$, $$, LABEL, SS, aiEstimate, esc, plural, when} from "../core/dom.js";
import {call, post} from "../core/api.js";
import {draftKey, dropDraft, keepDraft, onDraftVals, saveDraft} from "../core/store.js";
import {hideToast, toast} from "../ui/toast.js";
import {ask, busy} from "../ui/dialog.js";
import {doUndo, refreshCounts, refreshUndo, refreshView} from "../header.js";
import {STATUS, confBar} from "./queue.js";
import {setBoxes, wireZoom, zoomReset} from "./zoom.js";

/* ---------- review ---------- */
const order = () => {
  try {
    return JSON.parse(SS.order || "[]");
  } catch {
    return [];
  }
};
// round 16 (newcomer r15 #6): on a PENDING card, the counter and Prev/Next go through the cards still pending (decided ones are skipped)
const navOrder = id => {
  const o = order();
  if ((S.cur && S.cur.id === id ? S.cur.status : (STATUS[id] ?? "pending")) !== "pending") return o;
  return o.filter(x => x === id || (STATUS[x] ?? "pending") === "pending");
};
// AIFILL: unsaved typing is mirrored to the server shortly after it happens (it used to leave this browser only at an idle
// sign-out), because the server fills a card from the AI's reading ONLY when nobody has an unsaved draft of it. Cleared again when
// the typing is gone; a save deletes it on the server.
// 2026-12: one that reached the server after the save stayed there, and came back later as an old, unsaved edit. So a save waits
// for the draft on its way (draftSent), and no new one is sent while a save is running.
let mirrored = null,
  draftSent = null;
function mirrorDraft(id, retried) {
  if (S.SAVING) {
    setTimeout(() => {
      if (S.cur && S.cur.id === id) mirrorDraft(id, retried);
    }, 400);
    return;
  }
  const vals = S.dirty ? dirtyVals() : {},
    has = Object.keys(vals).length > 0;
  if (!has && mirrored !== id) return;
  draftSent = post(`/api/cards/${id}/draft`, {vals, version: S.cur.version})
    .then(() => {
      mirrored = has ? id : null;
    })
    .catch(() => {
      if (!retried)
        setTimeout(() => {
          if (S.cur && S.cur.id === id) mirrorDraft(id, true);
        }, 2000);
    }); // a failed mirror, or a failed clear, is tried once more with the values of that moment
}
// a field as text, for "changed?" and the drafts: the Business only tick has no text of its own ("on", ticked or not)
const fieldVal = el => (el.id === "no_person" ? (el.checked ? "yes" : "") : el.value);
function setField(el, v) {
  if (el.id === "no_person") el.checked = v === "yes";
  else el.value = v;
}
function dirtyVals() {
  const o = {};
  dirtyIds.forEach(i => {
    const el = document.getElementById(i);
    if (el) o[i] = fieldVal(el);
  });
  return o;
}
onDraftVals(dirtyVals); // drafts saved by core (a 401, a reload) read these fields
let openSeq = 0;
let visitId = null,
  visibleSince = null,
  visibleMs = 0;
function endReviewVisit() {
  visitId = null;
  visibleSince = null;
  visibleMs = 0;
}
function syncVisibility() {
  const now = performance.now();
  if (visibleSince !== null) visibleMs += now - visibleSince;
  visibleSince = visitId !== null && !document.hidden ? now : null;
}
document.addEventListener("visibilitychange", syncVisibility);

function showEmailEvidence(evidence, image, deleted) {
  const panel = $("#emailEvidence");
  panel.replaceChildren();
  panel.hidden = !evidence?.length;
  if (panel.hidden) return;
  const label = document.createElement("strong");
  label.textContent = "Check the email against the photo";
  panel.append(label);
  for (const line of evidence) {
    const caption = document.createElement("p");
    caption.textContent = line.readings.join(" / ");
    panel.append(caption);
    if (!deleted && line.box?.length === 4) {
      const crop = document.createElement("canvas");
      crop.setAttribute("aria-label", "Email line on the original card");
      crop.setAttribute("role", "img");
      crop.hidden = true;
      panel.append(crop);
      const draw = () => {
        if (!crop.isConnected || !image.naturalWidth || !image.naturalHeight) return;
        const [x, y, w, h] = line.box;
        const width = w * image.naturalWidth,
          height = h * image.naturalHeight;
        if (!(width > 0 && height > 0)) return;
        crop.width = Math.min(1000, Math.max(1, Math.round(width)));
        crop.height = Math.min(200, Math.max(1, Math.round((height * crop.width) / width)));
        crop
          .getContext("2d")
          .drawImage(
            image,
            x * image.naturalWidth,
            y * image.naturalHeight,
            width,
            height,
            0,
            0,
            crop.width,
            crop.height,
          );
        crop.hidden = false;
      };
      if (image.complete) draw();
      else image.addEventListener("load", draw, {once: true});
    }
  }
}
function srcTag(kind, by) {
  switch (kind) {
    case "qr":
      return ' <span class="src qr" title="Read from the QR code on the card: very reliable">from QR code</span>';
    case "ai":
      return ' <span class="chg src" title="Corrected by the AI check. Check the photo.">changed</span>';
    case "back":
      return ' <span class="src ocr">from the back of the card</span>';
    case "edited":
      return ` <span class="src edited">edited by ${esc(by)}</span>`;
    default:
      return "";
  }
}
// round 15 (part-timer): Save/Approve stay off until the card has finished loading (a blank form must never be saved)
async function openCard(id, opts = {}) {
  const tok = ++openSeq,
    switching = !S.cur || S.cur.id !== id;
  if (switching) {
    // round 6 (newcomer F1): never show the previous card's values under the new card's number
    endReviewVisit();
    $("#emailEvidence").hidden = true;
    if (S.WAIT_AI && S.WAIT_AI !== id)
      toast(`Stopped waiting for the AI on card #${S.WAIT_AI}: you opened another card.`, 6000); // v0.4.9 #10: always a word
    S.CARD_READY = false;
    S.cur = null;
    S.WAIT_AI = null;
    ORIG = {}; // the empty form is not "changed" against the card before
    clearTimeout(vT);
    vSeq++;
    $("#aiWait")?.remove();
    $("#rForm").inert = true;
    $("#rForm").classList.add("loading");
    $$("#rForm input, #rForm textarea").forEach(el => {
      if (!el.readOnly) {
        el.readOnly = true;
        el.dataset.ro16 = "1";
      }
    }); // round 16 (part-timer r15): nothing typed into the empty form while it loads
    $$("#rForm input, #rForm textarea").forEach(el => (el.value = ""));
    $("#rDupBox").hidden = true;
    ["#rExported", "#rDupQ", "#rDupC", "#rAI", "#rCons"].forEach(q => {
      const e = $(q);
      if (e) {
        e.hidden = true;
        e.innerHTML = "";
        e._h = null;
      }
    });
    $("#h-r").textContent = `Loading card #${id}…`;
    $$(".decide button, #bApprove, #bReject, #bSave, #bPending").forEach(b => (b.disabled = true));
  }
  // v0.4.12: back to the queue only while this card is still the page shown: a late "not found" (e.g. #review with no card
  // number) used to pull the person off the page they had already moved to (Export, Scan...)
  let d;
  try {
    d = await call("/api/cards/" + id);
  } catch {
    if (tok === openSeq && /^#review(\/|$)/.test(location.hash)) {
      toast("Card not found.");
      location.hash = SS.queueHash || "queue";
    }
    return;
  }
  if (tok !== openSeq) return; // the person already moved on to another card: drop this late answer
  // round 14 (LOST SAVE): what the person typed WHILE the card was loading is kept too (it used to be read before the fetch)
  if (opts.keep && S.cur && S.cur.id === id) recomputeDirty();
  const keep = opts.keep && S.cur && S.cur.id === id && S.dirty ? dirtyVals() : null;
  // 2026-12: filling in the form moves the cursor to the end of the field, in the middle of a word somebody is typing
  const typing = opts.keep && !switching && document.activeElement,
    caret = typing &&
      $("#rForm").contains(typing) &&
      typing.selectionStart != null && [typing.selectionStart, typing.selectionEnd];
  $("#rForm").inert = false;
  $("#rForm").classList.remove("loading");
  $$("#rForm [data-ro16]").forEach(el => {
    el.readOnly = false;
    delete el.dataset.ro16;
  });
  $$(".decide button, #bApprove, #bReject, #bSave, #bPending").forEach(
    b => (b.disabled = b.getAttribute("aria-busy") === "true"),
  );
  S.CARD_READY = true;
  if (switching) S.ENTER_AFTER = Date.now() + ENTER_PAUSE; // round 17 (part-timer r16 #4): never re-enabled while it still reads "Saving…"
  if (!S.cur || S.cur.id !== d.id) {
    scrollTo(0, 0);
    const fm = $("#rForm");
    fm.classList.remove("flip");
    void fm.offsetWidth;
    fm.classList.add("flip");
  }
  S.cur = d;
  syncDecisionButtons();
  const c = d.card,
    f = c.fields,
    k = f.confidence || {};
  $("#rImg").src = $("#zImg").src = "/img/" + c.image;
  $("#rawLink").href = "/img/" + c.image;
  if (visitId !== id && location.hash.split("?")[0] === "#review/" + id) {
    endReviewVisit();
    visitId = id;
    syncVisibility();
  }
  showEmailEvidence(f.email_evidence, $("#rImg"), d.image_deleted);
  $("#rRaw").textContent = c.raw_text || "";
  setBoxes(f.boxes);
  wireZoom();
  $("#rImg").alt = d.image_deleted ? "Photo deleted by the retention policy" : "Photo of the business card";
  $("#rBatch").textContent = [
    d.batch_label ? "Batch: " + d.batch_label : "",
    / \((page \d+ of \d+|card \d+ of \d+|rest of the photo)/.test(d.filename || "") ||
    /\.(hei[cf]|pdf)(\.jpg)?$/i.test(d.filename || "")
      ? "From: " + d.filename.replace(/\.jpg$/i, "")
      : "",
  ]
    .filter(Boolean)
    .join(" · "); // round 18: which file/page
  $("#h-r").textContent = `Review card #${c.id}`;
  {
    const qh = new URLSearchParams((SS.queueHash || "#queue?").split("?")[1] || "");
    qh.set("batch", d.batch || "__none__");
    if (!qh.has("s")) qh.set("s", "pending");
    $$(".pager a.ghost").forEach(a => (a.href = "#queue?" + qh));
  } // reviewer r8: back to THIS card's batch, with the other filters kept
  if (!opts.keep) {
    $("#h-r").tabIndex = -1;
    $("#h-r").focus({preventScroll: true});
  } // keys (J/K/A/R) work right after a link jump
  $("#rStatus").className = "pill " + c.status;
  $("#rStatus").textContent =
    c.status + (d.archived ? " · archived" : "") + (d.needs_admin && c.status === "pending" ? " · needs admin" : "");
  $("#rStatus").title =
    d.needs_admin && c.status === "pending"
      ? `Needs admin: ${d.needs_admin.reason || ""}${d.needs_admin.by ? " (" + d.needs_admin.by + ")" : ""}`
      : "";
  $("#rDecided").textContent =
    c.status !== "pending"
      ? `${c.status[0].toUpperCase() + c.status.slice(1)} by ${c.reviewer || "?"} on ${when(c.decided)}` +
        (c.note ? ` · Note: ${c.note}` : "")
      : "";
  {
    const xe = d.exported_elsewhere || [],
      el = $("#rExported"); // v0.4.9 #5: only when this person really went to MC Trade   // round 11 (part-timer r4): warn before Approve, not only on it
    // round 21 (all r20 bots): ONE duplicate box. 'Already exported' is a line in it, and gone after a decision (an approved
    // card keeps it only while its question is open, or the next export would hold it back with nowhere to answer)
    el.hidden = !xe.length || (c.status !== "pending" && !xe[0].ask);
    // v0.4.6 #6: the same count as the Approve dialog ("Exported before (N)"); other people's cards are a count, never a link
    if (xe.length) el.innerHTML = `<b>${esc(xeLine(xe))}</b> ${xeNext(xe)}`;
  }
  $("#rConf").innerHTML =
    "Scan " + confBar(d.conf ?? f.overall_confidence, d.status === "pending" && Object.keys(d.hard || {}).length > 0); // newcomer r9 N5: same number as the queue
  ["first_name", "last_name", "title", "company", "website", "address"].forEach(x => ($("#" + x).value = f[x] || ""));
  $("#no_person").checked = f.no_person === true && !f.first_name && !f.last_name; // a name wins, as on the server
  $("#emails").value = (f.emails || []).join(", ");
  $("#social").value = (f.social || []).join(" ");
  $("#phones").value = (f.phones || []).map(p => `${p.type}: ${p.number}`).join("\n");
  $("#note").value = c.note || "";
  const KNOWN = [
    "first_name",
    "last_name",
    "title",
    "company",
    "website",
    "address",
    "emails",
    "phones",
    "social",
    "confidence",
    "overall_confidence",
    "ocr_conf",
    "fallback_reason",
    "phone_note",
    "edited",
  ];
  $$("#fields .f.extra").forEach(e => e.remove());
  Object.entries(f)
    .filter(([key, val]) => !KNOWN.includes(key) && typeof val === "string")
    .forEach(([key, val]) => {
      $("#addrBox").insertAdjacentHTML(
        "beforebegin",
        `<div class="f extra"><label for="x_${esc(key)}">${esc(LABEL[key] || key.replace(/_/g, " "))}</label><input id="x_${esc(key)}" data-extra="${esc(key)}" maxlength="1000" data-c="${esc(key)}" value="${esc(val)}"></div>`,
      );
    });
  $$("#fields [data-c]").forEach(el => {
    const box = el.closest(".f");
    box.querySelector(".cf")?.remove();
    const low = d.low.includes(el.dataset.c),
      v = k[el.dataset.c];
    box.classList.toggle("low", low);
    if (low)
      box
        .querySelector("label")
        .insertAdjacentHTML(
          "afterbegin",
          `<span class="cf">Check${v != null ? " · " + Math.round(v * 100) + "%" : ""}</span>`,
        );
  });
  $("#legend").hidden = !d.low.length;
  const SRCK = {
    first_name: "first_name",
    last_name: "last_name",
    title: "title",
    company: "company",
    emails: "emails",
    phones: "phones",
    website: "website",
    address: "address",
    social: "social",
  };
  $$("#fields .src").forEach(x => x.remove());
  $$("#fields input[id], #fields textarea[id]").forEach(el => {
    const key = el.dataset.extra || SRCK[el.id];
    const sv = key && d.sources[key];
    if (!sv) return;
    const [kind, by] = sv.split(":"),
      lab = el.closest(".f")?.querySelector("label");
    if (!lab) return;
    lab.insertAdjacentHTML("beforeend", srcTag(kind, by));
  }); // plain "read from text" is the default: not tagged (see #srcLegend)
  {
    const af = f.auto_fixed || {},
      AFID = {
        first_name: "first_name",
        last_name: "last_name",
        title: "title",
        company: "company",
        emails: "emails",
        phones: "phones",
        website: "website",
        address: "address",
      }; // v0.4 #9: display only, no undo
    Object.keys(af).forEach(k => {
      const el = AFID[k] && document.getElementById(AFID[k]),
        lab = el && el.closest(".f")?.querySelector("label"),
        sv = String(d.sources[k] || "");
      if (!lab || sv.startsWith("edited") || sv.startsWith("ai") || lab.querySelector(".chg")) return;
      let was;
      if (af[k] == null) was = "";
      else if (Array.isArray(af[k])) was = af[k].map(x => (typeof x === "object" ? x.number : x)).join(", ");
      else was = String(af[k]);
      // v0.4.3 #8 / v0.4.4 #5 (data-manager M3 REGRESSION): hide the tag only when the value shown is EXACTLY what was read.
      // A spacing or dot fix (website 'www. x .com', company respacing) is a real change and keeps its 'changed' tag.
      const now_ = String(el.value || "").trim();
      if (!now_ || now_ === String(was).trim()) return;
      lab.insertAdjacentHTML(
        "beforeend",
        ` <span class="chg src" title="${esc("Fixed automatically. Read as: " + (was || "(empty)"))}">changed</span>`,
      );
    });
  }
  Object.entries(d.confirmed || {}).forEach(([k, c_]) => {
    const el = document.getElementById(k) || $(`[data-extra="${k}"]`),
      lab = el && el.closest(".f")?.querySelector("label");
    if (lab)
      lab.insertAdjacentHTML(
        "beforeend",
        ` <span class="src confirmed" title="${esc(c_.reason || "")}">✓ confirmed by ${esc(c_.by || "?")}</span>`,
      );
  }); // round 23 (skeptic r22 L5)
  // v0.4.1 #5: a decided card (merged, rejected or approved) shows no red "Fix before approving" box
  const errs = Object.keys(d.hard || {}).length ? {...(d.errors || {}), ...d.hard} : d.errors;
  showErrors(c.status !== "pending" ? null : errs, false);
  if (c.status === "pending") confirmBtn(d.overridable, d.id); // round 22: blocks + override visible on open
  renderDupes(d);
  {
    const kids = ["#rExported", "#rDupQ", "#rDupC"].map(q => $(q));
    // "left out of the next file" stays readable next to the look-alike question: Different does not change it for a person
    // who was exported under the same name and address. The buttons are there once: in that question, or else on this line.
    if (!kids[0].hidden && (d.exported_elsewhere || [])[0].ask && !sameBtns()) {
      kids[0].insertAdjacentHTML(
        "beforeend",
        ` <div class="btns"><button type="button" class="btn" id="xDiff">Different</button> ${COPY_BTN}</div>`,
      );
      $("#xDiff").onclick = e => act(e.currentTarget, {keep_apart: "all"}, "Marked different.");
    }
    $$("#rDupBox .dCopy").forEach(b => (b.onclick = () => decide("rejected", $("#bReject"))));
    $("#rDupBox").hidden = kids.every(k => k.hidden);
    // v0.4.2 #8: once the question is answered the box is no longer orange (a plain note)
    const ans = kids[0].hidden && !$("#rDupC .btns") && (d.status !== "pending" || !liveDupes(d) || d.dup_decided);
    $("#rDupBox").className = ans ? "dupdone small" : "alert warn";
  }
  $("#rWarn").hidden = !f.fallback_reason;
  $("#rWarn").textContent = f.fallback_reason ? "Note: " + f.fallback_reason : "";
  $("#bPending").hidden = c.status === "pending";
  $("#bPending").className = "btn " + (c.status === "rejected" ? "primary" : "ghost");
  $("#bPending").textContent = c.status === "rejected" ? "↩ Move back to pending (un-reject)" : "Move back to pending";
  $("#bApprove").hidden = c.status !== "pending";
  $("#bDelete").hidden = !S.ME || S.ME.role !== "admin";
  $("#bReject").hidden = c.status === "rejected";
  S.dirty = false;
  dirtyIds.clear();
  ORIG = {};
  $$("#rForm input[id], #rForm textarea[id]").forEach(el => {
    if (el.type !== "file") ORIG[el.id] = fieldVal(el);
  });
  let restore = keep;
  if (!restore) {
    try {
      const ld = JSON.parse(localStorage.getItem(draftKey(c.id)) || "null") || d.my_draft || null; // v0.4.4 #10: or your server-side draft
      // reviewer r8: a draft whose values equal the saved card (e.g. saved just before) is a ghost: drop it, say nothing
      // coordinator r3 #2: compare the way the server stores values (spacing, separators, email/website case), so a save the server tidied isn't "unsaved"
      const real =
        ld && ld.vals
          ? Object.fromEntries(
              Object.entries(ld.vals).filter(([i, v]) => i in ORIG && normV(i, ORIG[i]) !== normV(i, v)),
            )
          : {};
      if (ld && !Object.keys(real).length) dropDraft(c.id);
      if (Object.keys(real).length) {
        restore = real;
        toast(
          `Restored your unsaved edits on card #${c.id}` +
            (ld.version && ld.version !== d.version ? " (the card changed since: check them)" : "") +
            ". Save to keep them.",
          6000,
        );
        vT = setTimeout(async () => {
          const n = ++vSeq;
          try {
            if (S.cur?.id !== c.id) return;
            const r = await post("/api/validate", {fields: collect(), card_id: c.id});
            if (n === vSeq) showErrors({...r.errors, ...r.hard}, true);
          } catch {}
        }, 60);
      }
    } catch {}
  } // round 15 (reviewer r14): inline errors for a restored draft
  if (!restore && SS.draft) {
    try {
      const dr = JSON.parse(SS.draft);
      if (dr.id === c.id && S.ME && dr.uid === S.ME.id) {
        restore = dr.vals;
        toast("Restored your unsaved edits. Check them and save.", 6000);
      }
    } catch {}
    delete SS.draft;
  }
  if (restore)
    Object.entries(restore).forEach(([i, v]) => {
      const el = document.getElementById(i);
      if (el && normV(i, v) !== normV(i, fieldVal(el))) setField(el, v);
    });
  if (caret) typing.setSelectionRange(...caret);
  recomputeDirty();
  renderAI(d);
  markRisks(d);
  const hk_ = Object.keys(d.hard || {}),
    cons = d.attention.filter(
      a =>
        a.code === "consistency" &&
        !(
          a.field &&
          (hk_.includes(a.field) ||
            (["emails", "website"].includes(a.field) && (hk_.includes("emails") || hk_.includes("website"))))
        ),
    );
  $("#rCons").hidden = !cons.length;
  $("#rCons").innerHTML = cons.length
    ? `<b>Details that don't agree with each other:</b><ul>${cons.map(a => `<li>${esc(a.text)}</li>`).join("")}</ul>`
    : "";
  const bi = d.back_image || "";
  $("#backLink").hidden = !bi;
  $("#backLink").href = bi ? "/img/" + bi : "#";
  $("#rHist").innerHTML =
    d.history
      .map(h => `<li>${esc(when(h.ts))} · <b>${esc(h.reviewer || "system")}</b> ${esc(histText(h))}</li>`)
      .join("") || "<li>No history yet.</li>";
  // round 17 (reviewer r16 N2, part-timer r16 #2, newcomer r16 #3): the counter and Prev/Next/J/K use the cards' REAL
  // statuses. STATUS used to hold only decisions made in this tab, so K reached a card rejected in the queue (bulk reject)
  // and "2 of 2 pending" was shown with 1 (or 3) left. The batch's pending list is asked from the server on every open.
  STATUS[c.id] = c.status;
  const showPos = pendN => {
    if (!S.cur || S.cur.id !== c.id) return;
    const o = navOrder(c.id),
      i = o.indexOf(c.id);
    let pos = "";
    if (i >= 0 && c.status === "pending") pos = `${i + 1} of ${o.length} pending`;
    else if (i >= 0) pos = `${i + 1} of ${o.length}` + (pendN != null ? ` · ${pendN} pending left` : "");
    $("#pos").textContent = pos;
    $("#prev").disabled = i <= 0;
    $("#next").disabled = i < 0 || i >= o.length - 1;
  };
  showPos(null);
  {
    const b_ = d.batch || c.batch || "",
      seq_ = openSeq;
    call("/api/cards?status=pending" + (b_ ? "&limit=0&batch=" + encodeURIComponent(b_) : "&limit=500"))
      .then(cs => {
        // audit 2026-10: no batch: capped (only ids for Prev/Next)
        if (seq_ !== openSeq || !S.cur || S.cur.id !== c.id) return;
        const pend = new Set((cs || []).map(x => x.id));
        let o = order();
        o.forEach(x => {
          if (pend.has(x)) STATUS[x] = "pending";
          else if ((STATUS[x] ?? "pending") === "pending" && x !== c.id) STATUS[x] = "decided";
        });
        if (!o.includes(c.id)) {
          o = (cs || []).map(x => x.id).concat(pend.has(c.id) ? [] : [c.id]);
          SS.order = JSON.stringify(o);
        } // opened by link: this batch's pending cards
        showPos(pend.size);
      })
      .catch(() => {});
  }
}
let rPoll = null,
  ORIG = {},
  LASTOK = {};
const dirtyIds = new Set();
// round 10 (coordinator r3 #2): compare values the way the server stores them (spacing, separators, "&" spacing, email/website
// case), so a value the server tidied on save never counts as "unsaved" and never comes back as a "restored edit"
const normV = (i, v) => {
  let x = String(v ?? "").replace(/\s*&\s*/g, " & ");
  // round 15 (part-timer): commas in an address are real punctuation (never stripped for comparison); only runs of spaces collapse
  x = (i === "address" || i === "other_address" ? x.replace(/[ \t\r\n]+/g, " ") : x.replace(/[\s,;]+/g, " ")).trim();
  return ["emails", "website"].includes(i) ? x.toLowerCase() : x;
};
// round 8 (reviewer r8): 'unsaved' = a field differs from the saved card (typing the original value back clears it)
// round 12 (coordinator r4 #2) ROOT CAUSE of the "Unsaved changes" badge after a successful save: after the save answered,
// the form still held the typed values and ORIG the OLD ones until the card was re-read (seconds on a busy machine). Any
// recomputeDirty() in that window (leaving the page = beforeunload, the AI box, a click) compared them again, so the badge
// and the leave prompt came back and a stale draft was written. Now the saved values become the baseline the moment the
// server says "saved".
// v0.4.8 #5: name WHICH earlier export (person + date), never a bare count
// v0.4.9 #5: "Exported Oct 28, 1:56 PM." (+ the file only for your own export, + the card only when it is another one you can open)
const LEFT_OUT = "This person will be left out of the next file.";
// what follows from that line: who may still be let into the next file, and how
function xeNext(xe) {
  if (!xe[0].ask) return LEFT_OUT;
  if (!xe[0].other_name) return LEFT_OUT + " If this is somebody else, press Different.";
  return "If this is somebody else, press Different. Until then this card is left out of the next file.";
}
// for a look-alike that can't be merged here (another batch, or someone else's card): the answer for "it is the same person"
const COPY_BTN = `<button type="button" class="btn dCopy" title="The other card stays. This one is rejected.">Same person: reject this copy</button>`;
function xeLine(xe) {
  const x = xe[0],
    w = x.last_ts ? when(x.last_ts) : "";
  // the same address under another name is not yet the same person
  if (x.other_name)
    return `Same email as ${x.card_id ? "#" + x.card_id + " " + (x.name || "") : "somebody"} (exported ${w || "before"}), but another name.`;
  const who_ = x.this_card || x.hidden || !x.card_id ? "" : ` as #${x.card_id}${x.name ? " " + x.name : ""}`;
  return `Exported ${w || "before"}${x.last_file ? " in " + x.last_file : ""}${who_}.`;
}
function dirtyNames() {
  return [...dirtyIds].map(i => LABEL[i.replace(/^x_/, "")] || i.replace(/^x_/, "")).join(", ");
}
function formSnap() {
  const o = {};
  $$("#rForm input[id], #rForm textarea[id]").forEach(el => {
    if (el.type !== "file") o[el.id] = fieldVal(el);
  });
  return o;
}
function markSaved(sid, sent) {
  // round 14 (LOST SAVE, reviewer r12 #325): the baseline is what was SENT, not what the form holds now. Typing that
  // happened while the save was in flight stays "unsaved" (and is kept by the reload) instead of being silently dropped.
  if (S.cur && S.cur.id === sid) {
    ORIG = sent ? {...sent} : formSnap();
  }
  S.dirty = false;
  dirtyIds.clear();
  recomputeDirty();
  if (!S.dirty) dropDraft(sid);
}
async function waitSaveIdle(ms = 60000) {
  const t0 = Date.now();
  while (S.SAVING && Date.now() - t0 < ms) await new Promise(r => setTimeout(r, 100));
  return !S.SAVING;
}
function recomputeDirty() {
  dirtyIds.clear();
  Object.keys(ORIG).forEach(i => {
    const el = document.getElementById(i);
    if (el && normV(i, fieldVal(el)) !== normV(i, ORIG[i])) dirtyIds.add(i);
  });
  S.dirty = dirtyIds.size > 0;
  $$("#fields .f.unsaved").forEach(x => x.classList.remove("unsaved")); // reviewer r9: mark each unsaved field
  dirtyIds.forEach(i => {
    const f_ = document.getElementById(i)?.closest(".f");
    if (f_) f_.classList.add("unsaved");
  });
  const ab = $("#rAI");
  if (ab) {
    $("#rAIStale")?.remove();
    if (S.dirty && /AI-checked/.test(ab.textContent))
      ab.insertAdjacentHTML(
        "beforeend",
        '<div id="rAIStale" class="small amber"><b>This AI result covers the SAVED values only.</b> You have unsaved changes; save, then run the check again if needed.</div>',
      );
  }
  const b = $("#rDirty");
  if (b) {
    b.hidden = !S.dirty;
    if (!S.dirty) b.textContent = "";
    else if (S.SAVING) b.textContent = "Saving…";
    else
      b.textContent = `Unsaved changes: ${[...dirtyIds].map(i => String(LABEL[i] || LABEL[i.replace(/^x_/, "")] || i.replace(/^x_/, "").replace(/_/g, " ")).toLowerCase()).join(", ")}`;
  }
  const x = $("#bDiscard");
  if (x) x.hidden = !S.dirty;
  if (!S.dirty && S.cur) dropDraft(S.cur.id);
  return S.dirty;
}
// Use the same focus path as a click in the form, including any matching crop on the photo.
function riskField(key) {
  const id = key === "name" ? "first_name" : key;
  return $$("#fields [data-c]").find(el => el.id === id || el.dataset.extra === key);
}
function riskJump(key) {
  const field = riskField(key);
  const label = esc(LABEL[key] || key);
  return field
    ? `<button type="button" class="riskJump" data-jump="${esc(field.id)}" aria-label="Go to ${label}">${label}</button>`
    : label;
}
$("#rRisk").addEventListener("click", event => {
  const id = event.target.closest("button[data-jump]")?.dataset.jump;
  const field = id && document.getElementById(id);
  if (!field || !$("#fields").contains(field)) return;
  field.focus({preventScroll: true});
  field.scrollIntoView({block: "center"});
});

// A grouped reminder should survive editing just one of its fields.
function markRisks(d) {
  $$("#fields .fhint").forEach(x => x.remove());
  $$("#fields .f.hinted").forEach(x => x.classList.remove("hinted"));
  // round 21: duplicates live in the one duplicate box, but only while that box shows them (a rejected card, or a rejected twin, keeps its hint here)
  const rej_ = d.status === "rejected",
    dupQShown =
      !rej_ &&
      (((d.dupes || {}).queue || []).length ||
        (d.status === "pending" && !d.dup_decided && (d.dupes || {}).hidden_open)),
    dupCShown = !rej_ && ((d.dupes || {}).crm || []).length;
  // round 23 (coordinator r22): a field that already has a red block shows no extra soft line about the same thing
  const hk = Object.keys(d.hard || {}).map(k => (k === "name" ? "first_name" : k)),
    hardF = new Set(hk.concat(hk.some(k => k === "emails" || k === "website") ? ["emails", "website"] : []));
  const showField = key =>
    !hardF.has(key === "name" ? "first_name" : key) &&
    !dirtyIds.has(riskField(key)?.id) &&
    !(key === "name" && dirtyIds.has("no_person"));
  const items =
    d.status !== "pending"
      ? []
      : (d.attention || []).filter(
          a =>
            !["invalid", "hard", "dup_queue", "override", "reexport"].includes(a.code) &&
            !(
              a.code === "dup_other" &&
              dupQShown &&
              !/rejected/.test(a.text || "")
            ) /* v0.4.9 #8: "Seen before" once (the box) */ &&
            !(a.code === "dup_crm" && dupCShown),
        );
  const lines = [];
  items.forEach(a => {
    if ((a.code === "low" || a.code === "missing") && a.missing) {
      const low = a.fields.filter(k => !a.missing.includes(k) && showField(k));
      const missing = a.missing.filter(showField);
      const parts = [];
      if (low.length) parts.push("Hard to read: " + low.map(riskJump).join(", "));
      if (missing.length) parts.push("Missing: " + missing.map(riskJump).join(", "));
      if (parts.length) lines.push(parts.join(" · ") + ". Check the photo.");
      return;
    }
    if (a.field && !showField(a.field)) return;
    const el = a.field && riskField(a.field);
    lines.push((el ? riskJump(a.field) + " · " : "") + esc(a.text));
    const box = el && el.closest(".f");
    if (!box) return;
    box.classList.add("hinted");
    const softOk =
      a.code === "hint" && a.field === "company" && d.status === "pending" && S.ME && S.ME.role === "admin";
    box.insertAdjacentHTML(
      "beforeend",
      `<p class="fhint">⚠ ${esc(a.text)}${softOk ? ` <button type="button" class="btn small" data-softconfirm="company">Confirm</button>` : ""}</p>`,
    );
  }); // v0.4.1 #8   // v0.4.9 #8: no stray "Ask an admin." on a suggestion
  $$("#fields [data-softconfirm]").forEach(b => (b.onclick = () => doConfirm(b.dataset.softconfirm, d.id)));
  const r = $("#rRisk");
  r.hidden = !lines.length;
  r.innerHTML = lines.length
    ? `<b>To check (${lines.length}):</b><ul>${lines.map(line => `<li>${line}</li>`).join("")}</ul>`
    : "";
}
$("#bDiscard") &&
  ($("#bDiscard").onclick = async () => {
    if (!S.cur) return;
    const r = await ask({
      title: "Discard your edits?",
      html: `<p>The form goes back to the saved card #${S.cur.id}. Your typed changes (${esc(dirtyNames())}) are thrown away.</p>`,
      buttons: [
        {label: "Discard my edits", cls: "danger", value: 1},
        {label: "Cancel", value: null, primary: true, focus: true},
      ],
    });
    if (!r.value) return;
    clearTimeout(keepDraft.t);
    dropDraft(S.cur.id);
    await draftSent;
    try {
      await post(`/api/cards/${S.cur.id}/draft`, {vals: {}});
    } catch {}
    S.dirty = false;
    dirtyIds.clear();
    delete SS.draft;
    await openCard(S.cur.id);
    toast("Edits discarded.");
  });
addEventListener("beforeunload", e => {
  if (S.SIGNING_OUT) return;
  if (!$("#v-review").hidden && Object.keys(ORIG).length && recomputeDirty()) {
    saveDraft();
    e.preventDefault();
    e.returnValue = "";
  }
});
addEventListener("pageshow", e => {
  if (e.persisted) location.reload();
}); // never show a cached page after sign-out
let vT = null,
  vSeq = 0; // 2026-12: only the answer to the newest check of the form is shown, and only on its card
$("#rForm").addEventListener("input", e => {
  // "Business only" and a name rule each other out, in both directions
  const names = [$("#first_name"), $("#last_name")];
  if (e.target.id === "no_person" && e.target.checked) names.forEach(x => (x.value = ""));
  else if (e.target.id === "no_person")
    names.forEach(x => (x.value = ORIG[x.id] || "")); // ticked by mistake
  else if (names.includes(e.target) && e.target.value.trim()) $("#no_person").checked = false;
  // Hide a hint while its saved value is changed. Restore it if the reviewer types the old value back.
  const wasDirty = dirtyIds.has(e.target.id);
  S.lastInput = Date.now();
  recomputeDirty();
  if (S.cur && (wasDirty !== dirtyIds.has(e.target.id) || e.target.id === "no_person")) markRisks(S.cur);
  clearTimeout(keepDraft.t);
  {
    const id_ = S.cur && S.cur.id;
    keepDraft.t = setTimeout(() => {
      if (S.cur && S.cur.id === id_) {
        keepDraft();
        mirrorDraft(id_);
      }
    }, 400);
  } // v0.4.7 #10: a draft goes to the card it was typed on
  clearTimeout(vT);
  if (S.cur) {
    const b = $("#rAI .flag.bad");
    if (b && !S.dirty) b.remove();
  }
  // v0.4.1 #8 (newcomer #7): typing re-checks the form, so "Morg4n" in Last name warns at once (it only re-checked while a problem showed)
  vT = setTimeout(async () => {
    const n = ++vSeq;
    try {
      const r = await post("/api/validate", {fields: collect(), card_id: S.cur && S.cur.id});
      if (n !== vSeq) return;
      showErrors({...r.errors, ...r.hard}, !$("#rErr").hidden, r.admin_can || r.overridable);
      if (!recomputeDirty()) confirmBtn(r.overridable, S.cur && S.cur.id, r.hard);
    } catch {}
  }, 300);
});
function renderAI(d) {
  const s = d.ai_status,
    x = d.ai_detail || {},
    box = $("#rAI");
  clearTimeout(rPoll);
  const canAsk = d.status === "pending" && !d.image_deleted && s !== "checking"; // reviewer r7: also while waiting in line (moves it up)
  let h = "";
  if ((s === "queued" || s === "checking") && d.status === "pending") {
    const p = d.ai_progress || {};
    const state = s === "checking" ? "AI check running" : "AI check queued";
    h = `<b>${state}.</b> ${aiEstimate(p)} Keep working.`;
    if (s === "checking" && p.eta_seconds && p.typical_seconds) {
      const percent = Math.min(95, Math.round((100 * p.current_running_seconds) / p.typical_seconds));
      h += `<div class="progress mini" aria-hidden="true"><div style="width:${percent}%"></div></div>`;
    }
  }
  const ruleHints = (d.attention || []).filter(a => ["hint", "consistency"].includes(a.code));
  if (s === "checked" && x.not_applied === "bad_answer")
    h = "<b>AI check:</b> the AI gave no usable answer. Check the fields against the photo.";
  else if (
    s === "checked" &&
    !(x.changed && x.changed.length) &&
    !Object.keys(x.decided || {}).length &&
    ruleHints.length
  )
    // reviewer r8 (Rnbber/Mian)
    h = `<b>AI-checked:</b> no AI changes, but ${plural(ruleHints.length, "thing")} still to check: <ul>${ruleHints.map(a => `<li>${esc(a.text)}</li>`).join("")}</ul>Check those fields against the photo.`;
  else if (s === "checked" && x.applied)
    h =
      x.changed && x.changed.length
        ? `<b>The AI read this card and filled in the form:</b> ${esc(x.changed.map(k => LABEL[k] || k).join(", "))}. Fields marked “Check” need a look against the photo. To change a value, edit it.`
        : "<b>The AI read this card</b> and found nothing to change. Fields marked “Check” still need a look."; // AIFILL: the reading is already in the form
  else if (s === "checked") {
    if (x.changed && x.changed.length)
      h = `<b>AI-checked:</b> corrected ${esc(x.changed.map(k => LABEL[k] || k).join(", "))} . Check the photo.`;
    else if (Object.keys(x.decided || {}).length) h = "<b>AI-checked:</b> all suggestions decided.";
    else
      h =
        "<b>AI-checked:</b> no changes needed." +
        ((d.low || []).length ? " Fields marked “Check” still need a look." : ""); // the AI read those differently, or not at all
  } else if (s === "suggested") h = "<b>AI suggestions</b> (nothing changes until you choose):";
  else if (s === "unavailable" && d.status === "pending")
    h = "<b>Not read by the AI:</b> it was off when this card was scanned.";
  else if (s === "skipped")
    h = /skipped at scan/i.test(x.note || "")
      ? "<b>AI check skipped</b> at scan."
      : "<b>AI check skipped:</b> " +
        esc((x.note || "a person reviewed this card first").replace(/^AI check skipped\s*/i, "")) +
        "."; // round 24 (coordinator r23): said "AI check skipped" twice
  else if (s === "failed" && x.offline)
    h = "<b>AI check failed:</b> the AI is off right now. Scanning still works."; // round 20 (a)
  else if (s === "failed")
    h =
      "<b>AI check failed:</b> it didn't finish" +
      (/timeout|timed out/i.test(x.error || "") ? " in time (the computer was busy)" : "") +
      ". Check the fields against the photo, or try again." +
      (x.error && !/errno|urlerror|refused|exception/i.test(x.error)
        ? ` <span class="small">(${esc(x.error)})</span>`
        : "");
  else if (s === "busy") h = "<b>AI check failed:</b> " + esc(x.error || "the AI model didn't answer in time");
  if (canAsk)
    h += ` <button type="button" class="link" id="aiAsk" title="Checks the saved card">${s === "checked" || s === "suggested" ? "Check again with AI" : "Check with AI"}</button>`;
  const diff = x.diff || {},
    dec = x.decided || {},
    open = Object.keys(diff).filter(k => !dec[k]);
  const v = val =>
    esc(
      Array.isArray(val)
        ? val.map(p => (typeof p === "object" ? `${p.type}: ${p.number}` : p)).join(", ")
        : (val ?? ""),
    );
  if (x.applied && s === "checked" && open.length) {
    // AIFILL: the AI filled these in; to change one, edit it. The earlier value is shown as plain text.
    h +=
      `<table class="aidiff"><thead><tr><th scope="col">Field</th><th scope="col">Earlier value</th><th scope="col">AI value</th></tr></thead><tbody>` +
      open
        .map(
          k =>
            `<tr><th scope="row">${esc(LABEL[k] || k)}</th><td>${v(diff[k].from)}</td><td>${v(diff[k].to)}</td></tr>`,
        )
        .join("") +
      "</tbody></table>";
  } else if (open.length && (s === "suggested" || s === "checked")) {
    h +=
      `<table class="aidiff"><thead><tr><th scope="col">Field</th><th scope="col">${x.applied ? "Before AI" : "Now"}</th><th scope="col">${x.applied ? "AI changed it to" : "AI suggests"}</th><th scope="col">Choice</th></tr></thead><tbody>` +
      open
        .map(
          k =>
            `<tr><th scope="row">${esc(LABEL[k] || k)}</th><td>${v(diff[k].from)}</td><td>${v(diff[k].to)}</td><td><button type="button" class="btn small ok" data-aik="${esc(k)}" data-aic="accept" aria-label="Use AI value for ${esc(LABEL[k] || k)}">${x.applied ? "Keep AI value" : "Use AI value"}</button> <button type="button" class="btn small" data-aik="${esc(k)}" data-aic="reject" aria-label="Keep current ${esc(LABEL[k] || k)}">${x.applied ? "Undo AI change" : "Keep current"}</button></td></tr>`,
        )
        .join("") +
      "</tbody></table>";
  }
  if (h && S.dirty && dirtyIds.size)
    h =
      `<p class="flag bad">Not saved yet: ${esc(dirtyNames())}. AI checks the saved card. Save, then check again.</p>` +
      h; // reviewer r7
  // round 11 (reviewer r10 blocker 1): the AI is labelled plainly. It is a spelling/typo double-check, advisory only.
  if (h) h += `<p class="small aiNote">AI suggestions can be wrong. Check the photo.</p>`;
  // audit 2026-10: #rAI is no longer a live region (it was replaced every 4 s and re-announced); a state change is announced
  // once by the toast. Unchanged content is not rewritten, so focus on its buttons survives the poll.
  if (x.applied && open.length && s === "checked" && (box._h !== h || box.dataset.cid !== String(d.id)))
    $("#rMore").open = true; // AIFILL: what the AI filled in (before/after) is shown, not left under a closed "More"
  box.hidden = !h;
  if (box._h !== h || box.dataset.cid !== String(d.id)) {
    box.innerHTML = h;
    box._h = h;
    box.dataset.cid = d.id;
  }
  box.querySelectorAll("[data-aik]").forEach(
    b =>
      (b.onclick = async () => {
        const k = b.dataset.aik,
          ch = b.dataset.aic;
        // round 12 (coordinator r4 #4): a second AI choice clicked while the first one was still reloading the card used the old
        // card version, was refused, and "Keep current" was lost. Now the buttons are locked until the card is re-read, and the
        // choice is sent with the version on screen right now (retried once if the card changed meanwhile).
        if (!S.cur || S.cur.id !== d.id) return;
        box.querySelectorAll("[data-aik]").forEach(x => (x.disabled = true));
        const send = async extra => {
          try {
            return await post(`/api/cards/${d.id}/ai-decide`, {choices: {[k]: ch}, version: S.cur.version, ...extra});
          } catch (e) {
            if (e.data && e.data.need === "stale") {
              const n = await call("/api/cards/" + d.id);
              S.cur.version = n.version;
              return await post(`/api/cards/${d.id}/ai-decide`, {choices: {[k]: ch}, version: n.version, ...extra});
            }
            throw e;
          }
        };
        if (S.dirty) {
          // unsaved typing on the form: merge here in the browser, never on the server
          if (ch === "accept" && !setFormField(k, diff[k].to)) {
            toast("Save your edits first, then choose.", 4000);
            return;
          }
          try {
            await send({record_only: true});
            toast(
              ch === "accept" ? `AI value put in ${LABEL[k] || k}. Save to keep it.` : "Kept the current value.",
              4000,
            );
            refreshUndo();
            await openCard(d.id, {keep: true});
          } catch (e) {
            toast("Not saved: " + e.message, 5000);
            box.querySelectorAll("[data-aik]").forEach(x => (x.disabled = false));
          }
          return;
        }
        try {
          await send({});
          toast(ch === "accept" ? "AI value used." : "Kept the current value.", 4500, true);
          await openCard(d.id);
        } catch (e) {
          toast("Not saved: " + e.message, 5000);
          box.querySelectorAll("[data-aik]").forEach(x => (x.disabled = false));
        }
      }),
  );
  if ($("#aiAsk"))
    $("#aiAsk").onclick = async () => {
      const typed = S.dirty;
      try {
        const r = await post(`/api/cards/${d.id}/ai-check`, {});
        toast(
          "AI double-check started" +
            (r.ahead ? ` (${r.ahead} ahead of it)` : "") +
            (typed ? ". It checks the saved card, not unsaved edits." : "."),
          typed ? 7000 : 3500,
        );
        openCard(d.id, {keep: true});
      } catch (e) {
        toast(e.message, 5000);
      }
    };
  if ((s === "queued" || s === "checking") && S.WAIT_AI !== d.id)
    rPoll = setTimeout(async () => {
      if (document.hidden) {
        renderAI(d);
        return;
      } // audit 2026-10: no polling while the tab is hidden
      if (!$("#v-review").hidden && S.cur && S.cur.id === d.id && ($("#dlg").open || DECIDING)) {
        renderAI(d);
        return;
      } // round 15 (part-timer r14): never reload the card under an open question (the merge dialog vanished); try again later
      if ($("#v-review").hidden || !S.cur || S.cur.id !== d.id || S.SAVING) return; // round 10: root cause of the ghost "unsaved" badge: this
      const n = await call("/api/cards/" + d.id); // poll re-opened the card with the TYPED values while a save was in flight
      if (S.SAVING || !S.cur || S.cur.id !== d.id || S.WAIT_AI === d.id) return;
      if ($("#dlg").open || DECIDING) {
        renderAI(d);
        return;
      } // round 17 (part-timer r16 #1): a question opened while this poll waited stays open; try again later
      if (n.ai_status === s) return renderAI(n);
      const kept = S.dirty;
      await openCard(d.id, {keep: true});
      const rh = (n.attention || []).some(a => ["hint", "consistency"].includes(a.code)) || (n.low || []).length;
      const ad_ = n.ai_detail || {},
        filled_ = ad_.applied && n.ai_status === "checked" ? (ad_.changed || []).map(k => LABEL[k] || k) : null; // AIFILL
      let msg;
      if (filled_ && filled_.length)
        msg = "The AI read this card and filled in: " + filled_.join(", ") + ". Check it against the photo.";
      else if (filled_) msg = "The AI read this card: nothing to change.";
      else if (n.ai_status === "suggested") msg = "AI double-check finished: suggestions below.";
      else if (n.ai_status === "checked" && rh) msg = "AI check done: no changes, but some fields still need a look.";
      else if (n.ai_status === "checked") msg = "AI double-check finished: no changes needed.";
      else msg = "AI double-check: " + n.ai_status;
      toast(msg + (kept ? " Your unsaved edits were kept." : ""), 4000);
    }, 4000);
}
function setFormField(k, val) {
  const list = k === "emails" || k === "phones" || k === "social";
  const el = list ? $("#" + k) : document.getElementById(k) || $(`[data-extra="${k}"]`);
  if (!el) return false;
  if (typeof val === "string" && /address/.test(k)) val = val.replace(/\s*[\r\n]+\s*/g, ", "); // a line break is a separator, never glue
  if (k === "emails") el.value = (val || []).join(", ");
  else if (k === "phones") el.value = (val || []).map(p => `${p.type}: ${p.number}`).join("\n");
  else if (k === "social") el.value = (val || []).join(" ");
  else el.value = val ?? "";
  if (/^(first|last)_name$/.test(k) && el.value.trim()) $("#no_person").checked = false; // no input event here
  recomputeDirty();
  return true;
}
function histText(h) {
  if (h.text) return h.text;
  if (h.action === "decision")
    return (
      `${h.from_status} → ${h.to_status}` +
      (h.detail && h.detail.override ? ` (approved despite problems: "${h.detail.override}")` : "") +
      (h.detail && h.detail.bulk ? " (bulk)" : "")
    );
  if (h.action === "edited")
    return (
      "edited " +
      Object.keys(h.detail || {})
        .map(x => LABEL[x] || x)
        .join(", ")
    );
  if (h.action === "scanned") return "scanned" + (h.detail && h.detail.file ? ` from ${h.detail.file}` : "");
  if (h.action === "merged_from") return `merged details from card #${h.detail.card}`;
  if (h.action === "mc_trade_choice")
    return h.detail === "undecided"
      ? "took the MC Trade choice back"
      : h.detail === "update_existing"
        ? "chose: update existing MC Trade contact"
        : "chose: add as new MC Trade contact";
  if (h.action === "duplicate_kept_both") return "marked as a different person (keep both)";
  if (h.action === "ai_checked")
    return (
      "AI double-check: " +
      (Object.keys((h.detail || {}).changed || {}).length
        ? "corrected " +
          Object.keys(h.detail.changed)
            .map(x => LABEL[x] || x)
            .join(", ")
        : "no changes")
    );
  if (h.action === "undo") return "undid: " + (h.detail && h.detail.undid);
  if (h.action === "photo_deleted") return `photo deleted (retention: ${h.detail && h.detail.after_days} days)`;
  if (h.action === "hard_check_override")
    return (
      `confirmed ${LABEL[(h.detail || {}).field] || "a value"} as correct` +
      ((h.detail || {}).reason ? ` (reason: ${h.detail.reason})` : "")
    );
  if (h.action === "exported") return "exported to " + ((h.detail && h.detail.file) || "file");
  return h.action;
}
function showErrors(errs, loud, ovNow) {
  $$("#fields .f").forEach(b => b.classList.remove("err"));
  $$("#fields [aria-invalid]").forEach(el => {
    el.removeAttribute("aria-invalid");
    el.removeAttribute("aria-describedby");
  });
  // round 22 (reviewer/newcomer r21): every block message shows ONCE, in ONE box (fields get a red border, no second text).
  // The field points at its line in that box, so a screen reader says the reason there too.
  if (errs)
    Object.keys(errs).forEach(k => {
      const el = document.getElementById(k === "name" ? "first_name" : k) || $(`[data-extra="${k}"]`);
      if (!el) return;
      el.closest(".f")?.classList.add("err");
      el.setAttribute("aria-invalid", "true");
      el.setAttribute("aria-describedby", "err_" + k);
    }); // round 15: every problem field
  const n = errs ? Object.keys(errs).length : 0;
  // v0.4.5 #7: for a reviewer, each confirmable problem says what to do, on its own line
  const adm_ = S.ME && S.ME.role === "admin",
    ov_ = [...new Set([...((S.cur && S.cur.overridable) || []), ...(ovNow || [])])]; // v0.4.8 #6: typed (unsaved) misreads get the button too
  // v0.4.6 #8: the "ask an admin" line shows ONCE under the list; #3: a reviewer can flag the card for an admin in one click
  const askN = !adm_ && Object.keys(errs || {}).some(k => k !== "phones" && ov_.includes(k)),
    na_ = S.cur && S.cur.needs_admin;
  // v0.4.7 #4: when an admin could confirm it, a reviewer reads that FIRST
  $("#rErr").hidden = !n;
  $("#rErr").innerHTML = n
    ? (askN
        ? `<p class="askadm1"><b>An admin needs to confirm this.</b> Or fix it:</p><ul>`
        : `<b>Fix before approving:</b><ul>`) +
      `${Object.entries(errs)
        .map(([k, m]) => `<li id="err_${esc(k)}" data-err="${esc(k)}">${esc(m)}</li>`)
        .join("")}</ul>` +
      (askN
        ? `<p class="small askadm">${na_ ? `<span id="naDone">Waiting for an admin.</span>` : `<button type="button" class="btn small" id="bNeedsAdmin">Needs admin</button>`}</p>`
        : "")
    : "";
  if ($("#bNeedsAdmin")) $("#bNeedsAdmin").onclick = () => flagNeedsAdmin(S.cur.id);
}
// round 23 (datamanager/coordinator/newcomer r22): 'This is correct' confirms ONE field at a time, shows the value and needs a
// reason. Phones are never confirmable. v0.4.4 (user decision): email/website/address are admin-only; reviewers see one plain line.
const CONF_ADMIN = [
  "name",
  "first_name",
  "last_name",
  "title",
  "company",
  "department",
  "address",
  "other_address",
  "website",
  "emails",
]; // v0.4.5 #2: every field
function fieldLabel(k) {
  return LABEL[k === "name" ? "first_name" : k] || k;
}
function confirmBtn(ov, sid, hardNow) {
  if (!$("#rErr") || $("#rErr").hidden || $("#rErr .conf")) return;
  const adm = S.ME && S.ME.role === "admin",
    all = (ov || []).filter(k => k !== "phones");
  const mine = all.filter(k => adm || !((S.cur && S.cur.admin_override) || CONF_ADMIN).includes(k));
  // v0.4.5 #7: the "ask an admin" line is now on each problem (showErrors)
  if (!mine.length) return;
  $("#rErr").insertAdjacentHTML(
    "beforeend",
    `<p class="small conf">Photo agrees? ${mine.map((k, i) => `<button type="button" class="btn small" data-confirm="${esc(k)}"${i ? "" : ' id="bConfirmOk"'}>Confirm ${esc(fieldLabel(k))}</button>`).join(" ")}</p>`,
  );
  $$("#rErr [data-confirm]").forEach(b => (b.onclick = () => doConfirm(b.dataset.confirm, sid)));
}
function focusFirstError() {
  const first = $("#fields .f.err input, #fields .f.err textarea");
  first && first.focus();
}
async function flagNeedsAdmin(id) {
  // v0.4.6 #3: one click; the reason is the red list (an admin sees it as a badge and a filter)
  try {
    if (recomputeDirty() && S.cur && S.cur.id === id) {
      // v0.4.8 #6: typed values are saved first, so the admin sees what you see
      const s_ = await post("/api/cards/" + id, {
        fields: collect(),
        note: $("#note").value,
        card_id: id,
        version: S.cur.version,
      });
      if (s_ && s_.version) S.cur.version = s_.version;
      markSaved(id, formSnap());
    }
    await post(`/api/cards/${id}/needs-admin`, {});
    toast("Sent to an admin. An admin will see it.", 3500);
    if (S.cur && S.cur.id === id) await openCard(id, {keep: true});
    refreshCounts();
  } catch (e) {
    toast(e.message, 5000);
  }
}
async function doConfirm(k, sid) {
  if (recomputeDirty()) {
    toast("Save first, then confirm the saved value.", 4000);
    return;
  }
  const fk = k === "name" ? "first_name" : k,
    v = S.cur.card.fields[fk],
    vs = Array.isArray(v) ? v.join(", ") : v || "";
  const r = await ask({
    title: `Confirm ${fieldLabel(k)}?`,
    html: `<p><b>${esc(vs)}</b></p>`,
    input: {
      label: "Why is it correct? (at least 3 letters)",
      placeholder: "e.g. printed like this on the card",
      required: "A reason is needed.",
      max: 300,
    },
    check: t => {
      if ((t.replace(/[\u200b-\u200d\ufeff]/g, "").match(/[\p{L}\p{N}_]/gu) || []).length < 3)
        return "Write a short reason (at least 3 letters).";
      if (/^[=+\-@]/.test(t) || /<\s*[a-z\/!]|&#|javascript:/i.test(t))
        return "The reason can't contain formulas or HTML code.";
      return null;
    },
    buttons: [
      {label: "Confirm", cls: "primary", value: 1, primary: true, needInput: true},
      {label: "Cancel", value: null},
    ],
  });
  if (!r.value) return;
  if (!(r.input || "").trim()) {
    toast("A reason is needed.", 4000);
    return;
  }
  try {
    const r1 = await post(`/api/cards/${sid}/confirm-correct`, {
      field: k,
      value: v,
      version: S.cur.version,
      reason: r.input,
    });
    S.cur.version = r1.version || S.cur.version;
    toast(`${fieldLabel(k)} confirmed.`, 3000, true);
    openCard(sid, {keep: true});
  } catch (x) {
    toast("Not changed: " + x.message, 5000);
  }
}
function cardLink(id) {
  return `<a href="#review/${id}" aria-label="Open card #${id}">#${id}</a>`;
}
// round 14 (parttimer r6): a long look-alike list shows the first 3 and a count you can expand
const capList = (items, n = 3) =>
  items.length <= n + 1
    ? items.join("")
    : items.slice(0, n).join("") +
      `<li class="more"><details><summary>${items.length - n} more look-alike${items.length - n > 1 ? "s" : ""} (click to show)</summary><ul>${items.slice(n).join("")}</ul></details></li>`;
// v0.4 #7: the two cards next to each other; a value that differs is highlighted
const DUPF = [
  ["name", f => [f.first_name, f.last_name].filter(Boolean).join(" ")],
  ["title", f => f.title],
  ["company", f => f.company],
  ["phones", f => (f.phones || []).map(p => p.number).join(", ")],
  ["emails", f => (f.emails || []).join(", ")],
  ["website", f => f.website],
  ["address", f => f.address],
];
async function fillDupGrid(d) {
  const g = $("#dGrid");
  if (!g) return;
  const tid = +g.dataset.with,
    sid = d.id;
  let o;
  try {
    o = (await call("/api/cards/" + tid)).card.fields;
  } catch {
    g.hidden = true;
    return;
  }
  if (!S.cur || S.cur.id !== sid || !g.isConnected) return;
  const me = d.card.fields,
    nz = v =>
      String(v || "")
        .toLowerCase()
        .replace(/[^a-z0-9@]/g, "");
  const col = (f, other) =>
    DUPF.map(([k, get]) => {
      const v = get(f) || "",
        w = get(other) || "";
      return v
        ? `<p${k === "name" ? ' class="nm"' : ""}>${nz(v) !== nz(w) ? `<span class="diff">${esc(v)}</span>` : esc(v)}</p>`
        : "";
    }).join("");
  g.children[0].innerHTML = `<div class="tag">This card</div>` + col(me, o);
  g.children[1].innerHTML = `<div class="tag">#${tid}</div>` + col(o, me);
}
function renderDupes(d) {
  const rejected = d.status === "rejected",
    all = rejected ? [] : d.dupes.queue,
    crm = rejected ? [] : d.dupes.crm;
  const decided = d.dup_decided || d.status !== "pending"; // round 21: after 'Different person' (or a decision) no merge buttons
  const q = decided ? [] : all.filter(x => !x.kept_apart),
    kept = decided ? all : all.filter(x => x.kept_apart),
    res = q.length ? null : "keep_both";
  // v0.4.6 #1: look-alikes in other people's batches are a COUNT only (no ids, names, links or merge options)
  const hid = rejected || decided ? 0 : d.dupes.hidden_open || 0;
  $("#rDupQ").hidden = !all.length && !hid;
  if (!all.length && hid) {
    $("#rDupQ").innerHTML =
      `<b>Looks like ${plural(hid, "card")} in another batch.</b> <div class="btns"><button type="button" class="btn" id="dDiff">Different</button> ${d.dupes.hidden_live ? COPY_BTN : ""}</div>`;
    $("#dDiff").onclick = e => act(e.currentTarget, {keep_apart: "all"}, "Marked different.");
  }
  if (all.length) {
    // round 22 (datamanager r21): a STABLE merge target (no #354/#127 flipping): same tiers, then the lowest card number
    // v0.4.1 #2 (skeptic H2): the BEST match: same scanner and batch first, then scanned twice, then the name/email/phone score; the id only breaks ties
    // a rejected card comes last: nothing can be merged into it, and it must not hide the Same button of a live one
    const rank = x => [
      x.other_status === "rejected" ? 1 : 0,
      x.same_user && x.same_batch ? 0 : 1,
      x.strong ? 0 : 1,
      x.same_user ? 0 : 1,
      -(x.match || 0),
      x.card_id,
    ];
    const cmp = (a, b) => {
      const ra = rank(a),
        rb = rank(b);
      for (let i = 0; i < ra.length; i++) if (ra[i] !== rb[i]) return ra[i] - rb[i];
      return 0;
    };
    const bestQ = [...q].sort(cmp)[0] || [...all].sort(cmp)[0];
    const canSame = !!(bestQ && bestQ.same_user && bestQ.can_same !== false); // the server refuses a merge into another person's card
    const canCopy = !canSame && q.some(x => x.other_status !== "rejected"); // never the last copy that is left
    // v0.4.2 #11 (skeptic L3) / #8: someone else's look-alike gets no "Same person?" headline (only Different is possible); short text
    let head = "";
    if (bestQ && canSame) head = `<b>Same person?</b> ${cardLink(bestQ.card_id)}`;
    else if (bestQ && bestQ.other_status === "rejected")
      head = `<b>Looks like</b> ${cardLink(bestQ.card_id)} <span class="small">(rejected)</span>`;
    else if (bestQ)
      head = `<b>Looks like</b> ${cardLink(bestQ.card_id)} <span class="small">(${bestQ.same_batch ? "someone else's card" : "in another batch"})</span>`; // v0.4.7 #1
    const twice = x => x.strong && x.other_status !== "rejected"; // of a rejected scan there is nothing left to choose
    let qHtml;
    if (res === "keep_both" && d.status !== "pending" && !d.dup_decided)
      qHtml = `<b>Looks like</b> ${plural(all.length, "other card")}.`;
    else if (res === "keep_both" && kept.length > 3) qHtml = "Marked different.";
    else if (res === "keep_both") qHtml = `Marked different: ${kept.map(x => cardLink(x.card_id)).join(", ")}.`;
    else
      qHtml =
        // round 8 (newcomer r8 N5): ONE decision per card instead of two buttons per look-alike (18 buttons for 9 look-alikes)
        // round 20 (reviewer r19): ONE 'Seen before' box: the best match, Same / Different person buttons, the rest under More
        // v0.4 #7: side by side, "Same person?", Same / Different; differences highlighted (Same = the existing merge, Different = keep both)
        head +
        `${twice(bestQ) ? ` <span class="small"><b>Scanned twice</b>: keep one.</span>` : ""}` +
        `<div class="dupgrid" id="dGrid" data-with="${bestQ.card_id}"><div class="mini"><div class="tag">This card</div></div><div class="mini"><div class="tag">#${bestQ.card_id}</div><p class="small" aria-busy="true"></p></div></div>` +
        `<div class="btns">${q.some(x => !x.strong) ? `<button type="button" class="btn" id="dDiff">Different</button> ` : ""}${canSame ? `<button type="button" class="btn" id="dSame" aria-label="Same person: merge into #${bestQ.card_id}" title="Merge into #${bestQ.card_id}. You choose what to keep.">Same</button>` : ""}${canCopy ? COPY_BTN : ""}</div>` +
        `<details class="more small"><summary>Details</summary><ul>${capList(q.map(x => `<li><a href="#review/${x.card_id}">#${x.card_id} ${esc(x.name || "(no name)")}</a>${x.organization ? ", " + esc(x.organization) : ""} (${esc(x.status || "")}): ${esc(x.why_text || x.why.join(", "))}${twice(x) ? ` <span class="small"><b>Scanned twice</b> (${x.why.includes("same photo") ? "same photo" : "same email or phone in this batch"}): keep one.</span>` : ""}</li>`))}</ul>` +
        `<div class="btns"><label for="dDecide" class="small">Decision:</label> <select id="dDecide"><option value="">Choose…</option>` +
        (() => {
          // the server merges only into a live card of the same person's scans in this batch
          const l = q.filter(x => x.same_user && x.can_same !== false);
          // round 20 (reviewer r19): the best few only (duplicate scans first), not 25-38 options
          const best = [...l.filter(x => x.strong), ...l.filter(x => !x.strong)].slice(0, 4);
          const opt = x =>
            `<option value="merge:${x.card_id}">Same as #${x.card_id}${x.name ? " " + esc(x.name) : ""}</option>`;
          return l.length ? `<optgroup label="── In this batch ──">${best.map(opt).join("")}</optgroup>` : "";
        })() +
        (q.some(x => !x.strong)
          ? `<optgroup label="── Not the same person ──"><option value="keep">Different person – keep both${q.filter(x => !x.strong).length > 1 ? ` (${q.filter(x => !x.strong).length} cards${q.some(x => x.strong) ? ", not the ones scanned twice" : ""})` : ""}</option></optgroup>`
          : "") +
        `</select> <button type="button" class="btn small" id="dApply" disabled>Save decision</button></div></details>` +
        // v0.4.5 #10 (newcomer): no second helper line; the Same button says it (tooltip and name)
        (kept.length
          ? `<p class="small">Marked different: ${kept.map(x => cardLink(x.card_id)).join(", ")}.</p>`
          : "") +
        (hid && res !== "keep_both"
          ? `<p class="small">${hid} more in ${hid === 1 ? "another batch" : "other batches"}.</p>`
          : "") +
        `<span id="dMerge" hidden></span>`;
    $("#rDupQ").innerHTML = qHtml;
    fillDupGrid(d);
    const doMerge = async (btn, tid) => {
      // round 7: preview what merging does (no silent drop); round 8: same pick rule as the server
      const sid = S.cur.id;
      if (tid === sid) {
        toast("A card can't be merged into itself.", 5000);
        return;
      }
      let t,
        pv = {rows: []};
      try {
        t = (await call("/api/cards/" + tid)).card.fields;
        pv = await post(`/api/cards/${sid}/merge-preview`, {into: tid, fields: collect()});
      } catch (x) {
        toast("Couldn't open #" + tid + ": " + x.message, 5000);
        return;
      }
      const me = collect();
      const str = v => (Array.isArray(v) ? v.map(p => (typeof p === "object" ? p.number : p)).join(", ") : v || "");
      // v0.4.3 #6 (coordinator): where both cards have a value, the person picks which one to keep; the other goes into the note
      const pick = x => {
        let why = "";
        if (x.why === "fails_check" && x.keep === "src") why = `(#${tid}'s fails a check)`;
        else if (x.why === "fuller" && x.keep === "src") why = "(fuller)";
        return (
          `<select class="mkeep" data-f="${esc(x.field)}" aria-label="Keep for ${esc(LABEL[x.field] || x.field)}"><option value="tgt"${x.keep === "tgt" ? " selected" : ""}>Keep #${tid}'s</option><option value="src"${x.keep === "src" ? " selected" : ""}>Keep this card's</option></select>` +
          `<span class="small"> ${why}</span>` +
          // v0.4.4 #2 (data-manager/coordinator): a live line says exactly which value goes to the note
          `<div class="small mnote" data-t="${esc(x.target)}" data-s="${esc(x.this)}">Goes to note: ${esc(x.keep === "src" ? x.target : x.this)}</div>`
        );
      };
      const after = x => {
        // the server never copies a value that fails its checks: say so here instead of "nothing is lost"
        if (x.why === "not_kept")
          return x.to_note
            ? `<b>kept: #${tid}'s value</b> (this card's fails a check: it goes to the note)`
            : `<b>not copied</b>: it fails a check. If it is right, type it into #${tid}.`;
        if (!x.target) return "added to #" + tid;
        if (x.why === "spacing") return "<b>kept: #" + tid + "'s value</b> (only spacing or capitals differ)";
        return pick(x);
      };
      const rows =
        pv.rows
          .map(
            x =>
              `<tr><th scope="row">${esc(LABEL[x.field] || x.field)}</th><td>${esc(x.target) || "<i>empty</i>"}</td><td>${esc(x.this)}</td><td>${after(x)}</td></tr>`,
          )
          .join("") +
        ["emails", "phones", "social"]
          .map(k => {
            const have = new Set(
              (t[k] || []).map(x =>
                (typeof x === "object" ? x.number : x).replace(/\D/g, k === "phones" ? "" : "$&").toLowerCase(),
              ),
            );
            const whole = x =>
                k !== "phones" ||
                (x.number || "").replace(/\s*(x|ext\.?)\s*\d+$/i, "").replace(/\D/g, "").length >=
                  ((x.number || "").trim().startsWith("+") ? 8 : 10),
              cut = (me[k] || []).filter(
                x => !whole(x) && ![...have].some(h => h.endsWith((x.number || "").replace(/\D/g, ""))),
              );
            const add = (me[k] || [])
              .filter(whole)
              .filter(
                x =>
                  ![...have].some(h => k === "phones" && h.endsWith((x.number || "").replace(/\D/g, ""))) &&
                  !have.has(
                    (typeof x === "object" ? x.number : x).replace(/\D/g, k === "phones" ? "" : "$&").toLowerCase(),
                  ),
              );
            const rep = k === "emails" ? pv.email_replace || [] : []; // round 11 (part-timer r4): a misread email is REPLACED, and the preview says so
            const repNew = new Set(rep.map(x => x.new.toLowerCase()));
            const drop = k === "emails" ? new Set((pv.email_drop || []).map(x => x.toLowerCase())) : new Set();
            const plain = add.filter(x => !repNew.has(String(x).toLowerCase()) && !drop.has(String(x).toLowerCase()));
            const dropRows = [...drop]
              .map(
                x =>
                  `<tr><th scope="row">${LABEL[k] || k}</th><td>${esc(str(t[k]))}</td><td>${esc(x)}</td><td>not added (${(pv.email_drop_why || {})[x] === "misread" ? `looks like a misread copy of #${tid}'s email` : "it fails the email check (misread?): type the right address if needed"})</td></tr>`,
              )
              .join("");
            return (
              rep
                .map(
                  x =>
                    `<tr><th scope="row">${LABEL[k] || k}</th><td>${esc(x.old)}</td><td>${esc(x.new)}</td><td><b>replace:</b> #${tid}'s misread ${esc(x.old)} is replaced by ${esc(x.new)}</td></tr>`,
                )
                .join("") +
              dropRows +
              (cut.length
                ? `<tr><th scope="row">${LABEL[k] || k}</th><td>${esc(str(t[k])) || "<i>empty</i>"}</td><td>${esc(str(cut))}</td><td>not added (the number is too short)</td></tr>`
                : "") +
              (plain.length
                ? `<tr><th scope="row">${LABEL[k] || k}</th><td>${esc(str(t[k])) || "<i>empty</i>"}</td><td>${esc(str(plain))}</td><td>${
                    k === "phones" &&
                    plain.some(x =>
                      [...(t[k] || [])].some(h => {
                        const hd = String(h.number || h).replace(/\D/g, ""),
                          xd = String(x.number || x).replace(/\D/g, "");
                        return hd.length >= 7 && xd !== hd && xd.endsWith(hd);
                      }),
                    )
                      ? "<b>replaces</b> #" + tid + "'s shorter (truncated) number"
                      : "added to #" + tid
                  }</td></tr>`
                : "")
            );
          })
          .join(""); // round 15 (coordinator r14 #5)
      const r = await mergeAsk({
        title: `Merge this card into #${tid}?`,
        html:
          (rows
            ? `<table class="aidiff"><thead><tr><th>Field</th><th>#${tid} has</th><th>This card has</th><th>After merging</th></tr></thead><tbody>${rows}</tbody></table>`
            : "<p>No different values: nothing is lost.</p>") +
          `<p class="small">This card is then rejected as a duplicate. Undo reverses the merge.</p>`,
        wide: true,
        buttons: [
          {label: "Merge", cls: "primary", value: 1, primary: true},
          {label: "Cancel", value: null},
        ],
      });
      if (r.cancelled) {
        await ask({
          title: "Not merged",
          html: `<p>The question closed before you answered. <b>Nothing was merged or saved.</b> Your edits are still on the form.</p>`,
          buttons: [{label: "OK", cls: "primary", value: 1, primary: true}],
        });
        return;
      } // round 15 (part-timer r14)
      const mk = {};
      $$("#dlgBody .mkeep").forEach(el => {
        mk[el.dataset.f] = el.value;
      }); // the closed dialog still holds the picks
      if (r.value)
        act(
          btn,
          {merge_into: tid, merge_keep: mk},
          `Merged #${sid} into #${tid}; #${sid} was rejected as a duplicate.`,
          sid,
        );
    };
    const sel = $("#dDecide"),
      ap = $("#dApply");
    if (sel) {
      sel.onchange = () => (ap.disabled = !sel.value);
      ap.onclick = e => {
        const v = sel.value;
        if (!v) return;
        if (v.startsWith("merge:")) return doMerge(e.currentTarget, +v.slice(6));
        const ids = q.filter(x => !x.strong).map(x => x.card_id);
        // v0.4.4 #4: the exported look-alikes are named HERE, once, so Approve doesn't ask again
        // v0.4.6 #6: a short "Marked different." (the exported-before count is in the box and the Approve dialog)
        // "all" also answers for an earlier exported card that is in no list here (its batch may be archived)
        const xa = ((d.exported_elsewhere || [])[0] || {}).ask;
        act(e.currentTarget, {keep_apart: ids.length === 1 && !hid && !xa ? ids : "all"}, "Marked different.");
      };
      const ds = $("#dSame"),
        dd = $("#dDiff");
      if (ds) ds.onclick = e => doMerge(e.currentTarget, bestQ.card_id);
      if (dd)
        dd.onclick = e => {
          sel.value = "keep";
          ap.disabled = false;
          ap.onclick({currentTarget: e.currentTarget});
        };
    }
  }
  // v0.4.2 #8 (newcomer/reviewer): ONE box. While Same/Different is open, MC Trade is one line in it, not a second question
  const openQ = all.length && !decided && all.some(x => !x.kept_apart);
  $("#rDupC").hidden = !crm.length || openQ;
  if (crm.length && openQ)
    $("#rDupQ").insertAdjacentHTML(
      "beforeend",
      `<p class="small">May already be in MC Trade: <b>${esc(crm[0].name)}</b>${crm[0].sample ? " (practice contacts)" : ""}.</p>`,
    );
  if (!crm.length || openQ) return;
  const m = crm[0],
    ch = d.dupes.crm_chosen,
    now = d.status === "pending" || (d.status === "approved" && !d.exported);
  let btns = "";
  if (m.sample && !d.dupes.updates_enabled && d.status === "pending" && !ch) {
    // only one outcome is possible: say it, no button
    $("#rDupC").innerHTML =
      `<b>May already be in MC Trade:</b> <b>${esc(m.name)}</b> <span class="chip low">Practice contacts</span>. Approve adds it as new.`;
  } else if (m.sample) {
    $("#rDupC").innerHTML =
      `<b>${ch ? "MC Trade:" : "May already be in MC Trade:"}</b> ${crmList(crm)}` +
      (d.status === "pending" ? (ch ? crmDecided(ch) : (btns = crmBtns(d))) : "");
  } else {
    const st = d.dupes.crm_state,
      who = [$("#first_name").value, $("#last_name").value].join(" ").trim();
    btns = crmBtns(d);
    $("#rDupC").innerHTML =
      `<b>${ch ? "MC Trade:" : st === "same" ? "Already in MC Trade:" : "May already be in MC Trade:"}</b> ${crmList(crm)}` +
      (st === "ask" && who ? `<p class="small">The card says <b>${esc(who)}</b>.</p>` : "") +
      (now ? (ch ? crmDecided(ch) : "") + `<p class="small">${crmFate(d)}</p>` + (ch ? "" : btns) : "");
  }
  const set = (v, msg) => e => {
    // the contacts on the page go along: the choice is about them, not about whoever is in the next contacts list
    const seen = crm.map(x => x.profile_id);
    if (v === "update_existing" && m.sample)
      msg += " (Sample data: it will be listed for checking in MC Trade, not exported.)";
    return act(e.currentTarget, {crm_action: v, crm_seen: v === "update_existing" ? seen.slice(0, 1) : seen}, msg);
  };
  const wire = () => {
    $("#cUpd") && ($("#cUpd").onclick = set("update_existing", "Will update the existing MC Trade contact."));
    $("#cNew") &&
      ($("#cNew").onclick = set("create_new", "Will be added as a new contact" + (m.sample ? "." : ", marked Check.")));
    $("#cUndo") && ($("#cUndo").onclick = set("undecided", "The choice was taken back."));
  };
  wire();
  $("#cChange") &&
    ($("#cChange").onclick = () => {
      const back = `<button type="button" class="link" id="cUndo">Take the choice back</button>`;
      $("#cChange").closest("p").outerHTML = crmBtns(d).replace("</div>", (m.sample ? "" : back) + "</div>") || back;
      wire();
    });
}
// who it may be: all of them, "add as new" says the person on the card is none of these
function crmList(crm) {
  const one = x =>
    `<b>${esc(x.name)}</b> (${esc(x.why_text)})${x.sample ? ` <span class="chip low">Practice contacts</span>` : ""}` +
    `<p class="small">${x.organization ? esc(x.organization) + ", " : ""}MC Trade #${esc(x.profile_id)}${x.inactive ? ", <b>inactive there</b>" : ""}.</p>`;
  const more = crm.slice(3);
  return (
    crm.slice(0, 3).map(one).join("") +
    (more.length
      ? `<details class="small"><summary>${more.length} more</summary>${more.map(one).join("")}</details>`
      : "")
  );
}
const crmDecided = ch =>
  `<p>Decision: <b>${ch === "update_existing" ? "update the existing contact" : "add as a new contact"}</b>. <button type="button" class="link" id="cChange">Change</button></p>`;
// what the MC Trade file does with the card as it stands (the server's answer, dupes.crm_state)
function crmFate(d) {
  const {crm_state: st, crm_chosen: ch, crm_sure: sure, updates_enabled: on} = d.dupes;
  if (st === "new") return `${d.status === "pending" ? "Approve adds it as new" : "It is added as new"}, marked Check.`;
  if (st === "update") return `${d.status === "pending" ? "Approve puts it" : "It is"} in the updates file.`;
  const out = "The MC Trade file leaves this card out";
  if (ch) return `${out}: check this contact in MC Trade.`;
  const self = "update the contact in MC Trade yourself";
  if (st === "same") return on && sure ? `${out} until you choose.` : `${out}. For new details, ${self}.`;
  return `${out} until you say who it is.${on && sure ? "" : ` The same person? Then ${self}.`}`;
}
// updating is offered only for a contact the export would really update; "as new" never for the contact itself
function crmBtns(d) {
  const {crm, crm_state: st, crm_sure: sure, crm_same: same, updates_enabled: on} = d.dupes,
    real = !crm[0].sample,
    b = [];
  // v0.3.2: one 'Different person' button on the page (the look-alike box has it)
  // v0.4.1 newcomer-v040 #2: one duplicate question only (Same/Different above)
  if (on && (!real || sure))
    b.push(`<button type="button" class="btn small" id="cUpd">Same person: update their MC Trade contact</button>`);
  if (st === "ask" || !real || (on && !same))
    b.push(
      `<button type="button" class="btn small" id="cNew">${st === "ask" ? "Somebody else: add as new" : "Add as new contact"}</button>`,
    );
  return b.length ? `<div class="btns">${b.join(" ")}</div>` : "";
}
function collect() {
  const v = id => $("#" + id).value.trim();
  const phones = v("phones")
    .split("\n")
    .map(l => l.trim())
    .filter(Boolean)
    .map(l => {
      const m = l.match(/^(work|mobile|cell|fax|office|main|direct|phone|tel)\s*[:.]?\s*(.+)$/i);
      return m
        ? {
            type:
              {cell: "mobile", office: "work", main: "work", direct: "work", phone: "work", tel: "work"}[
                m[1].toLowerCase()
              ] || m[1].toLowerCase(),
            number: m[2].trim(),
          }
        : {type: "work", number: l};
    });
  const extra = {};
  $$("[data-extra]").forEach(e => (extra[e.dataset.extra] = e.value.trim()));
  return {
    ...extra,
    first_name: v("first_name"),
    last_name: v("last_name"),
    no_person: $("#no_person").checked,
    title: v("title"),
    company: v("company"),
    website: v("website"),
    address: v("address"),
    emails: v("emails")
      .split(/[,;\s]+/)
      .filter(Boolean),
    social: v("social").split(/\s+/).filter(Boolean),
    phones,
  };
}
async function act(btn, extra, okMsg, sid = S.cur && S.cur.id) {
  if (!S.CARD_READY || !S.cur) {
    toast("Wait for the card to finish loading before saving.", 4000);
    return;
  }
  if (S.SAVING && !(await waitSaveIdle())) {
    toast("Not saved: the last save is still running. Try again in a moment.", 6000);
    return;
  } // round 14
  // round 11 (part-timer r4 CRITICAL): the card is fixed when the action starts. If the page moved to another card meanwhile
  // (e.g. while the merge dialog was open), nothing is saved: before, the merge was sent for the card now on screen, so the
  // TARGET was merged into itself and rejected.
  if (!S.cur || S.cur.id !== sid) {
    toast(`Not saved: you moved from card #${sid} to another card. Open #${sid} and try again.`, 7000);
    return;
  }
  $$("#rExported button, #rDupQ button, #rDupC button").forEach(b => {
    if (b !== btn) b.disabled = true;
  });
  clearTimeout(rPoll);
  S.SAVING = true;
  try {
    await busy(btn, "Saving…", async () => {
      try {
        await draftSent;
        const sent_ = formSnap();
        const r = await post("/api/cards/" + sid, {
          fields: collect(),
          note: $("#note").value,
          card_id: sid,
          version: S.cur.version,
          ...extra,
        });
        clearTimeout(keepDraft.t);
        markSaved(sid, sent_);
        toast(r.notice || okMsg, r.notice ? 7000 : 4500, true);
        if (S.cur && S.cur.id === sid) await openCard(sid, {keep: true});
        refreshCounts();
      } catch (e) {
        toast("Not saved: " + e.message, 5000);
      }
    });
  } finally {
    S.SAVING = false;
    recomputeDirty();
  } // round 21: never a stuck 'Saving…' after a refused save
}
function waitForAI(sid) {
  // v0.4.5 #5: Wait runs its OWN check every 4 s and continues when the AI is done (one message).
  // v0.4.8 #12 (newcomer: the line vanished after ~1 min with no word): the line stays (put back after a re-render), shows the
  // minutes waited, and every way out says what happened.
  S.WAIT_AI = sid;
  clearTimeout(rPoll); // Only this timer follows a check while we wait. Queued → checking is not completion.
  $("#aiWait")?.remove();
  clearTimeout(waitForAI.t);
  const t0 = Date.now(),
    line = () => {
      const m = Math.floor((Date.now() - t0) / 60000),
        t = `Waiting for the AI check… ${m} of 15 min`;
      if (!$("#aiWait") && $("#bApprove"))
        $("#bApprove").insertAdjacentHTML("beforebegin", `<span id="aiWait" class="small" role="status"></span> `);
      if ($("#aiWait")) $("#aiWait").textContent = t;
    };
  line();
  const tick = async () => {
    if (S.WAIT_AI !== sid) return;
    if (!S.cur || S.cur.id !== sid) {
      S.WAIT_AI = null;
      toast(`Stopped waiting for the AI on card #${sid}: you opened another card.`, 6000);
      return;
    }
    let n = null;
    try {
      n = await call("/api/cards/" + sid);
    } catch {}
    if (S.WAIT_AI !== sid || !S.cur || S.cur.id !== sid) {
      if (S.WAIT_AI === sid) {
        S.WAIT_AI = null;
        toast(`Stopped waiting for the AI on card #${sid}: you opened another card.`, 6000);
      }
      return;
    }
    const st_ = n && n.ai_status,
      done = n && !["queued", "checking"].includes(st_),
      late = Date.now() - t0 > 15 * 60000;
    if (!done && !late) {
      if (n && !$("#dlg").open && !DECIDING && !S.SAVING) renderAI(n);
      line();
      waitForAI.t = setTimeout(tick, 4000);
      return;
    }
    if ($("#dlg").open || DECIDING || S.SAVING) {
      waitForAI.t = setTimeout(tick, 2000);
      return;
    }
    S.WAIT_AI = null;
    $("#aiWait")?.remove();
    await openCard(sid, {keep: true});
    let msg = "AI check finished. Check it, then Approve.";
    if (!done) msg = "Stopped waiting after 15 min. You can approve without the AI check.";
    else if (st_ === "skipped") msg = "The AI check was skipped. Check the photo, then Approve.";
    else if (!["checked", "suggested"].includes(st_) || n.ai_detail?.not_applied === "bad_answer")
      msg = "The AI check could not run on this card. Check it yourself, then Approve.";
    toast(msg, 8000, true);
    $("#bApprove")?.focus();
  };
  waitForAI.t = setTimeout(tick, 4000);
}
function mergeAsk(o) {
  // v0.4.4 #2: the dialog's "Goes to note" lines follow the Keep choice
  const pr = ask(o);
  $$("#dlgBody .mkeep").forEach(
    sel =>
      (sel.onchange = () => {
        const n = sel.closest("td").querySelector(".mnote");
        if (n) n.textContent = "Goes to note: " + (sel.value === "src" ? n.dataset.t : n.dataset.s);
      }),
  );
  return pr;
}
function cardSig(card) {
  return JSON.stringify([card.fields, card.status, card.note || ""]);
}
const dlgStopped = r => {
  if (r && r.cancelled) toast("Not saved: the question closed first. Your edits are still on the form.", 8000);
}; // round 14
let DECIDING = 0; // round 17 (reviewer r16 N3, part-timer r16 #1): one decision at a time; the AI poll never re-renders under it
let decidingId = null;
let savingEditsFor = null;
function syncDecisionButtons() {
  // A successful Save can redraw this card before its busy indicator finishes.
  // Keep the actions unavailable for the full interval in which decide would ignore them.
  const waiting = savingEditsFor !== null && savingEditsFor === S.cur?.id;
  $$("#bApprove, #bReject, #bPending").forEach(b => {
    b.disabled = !S.CARD_READY || waiting || b.getAttribute("aria-busy") === "true";
  });
}
async function decide(status, btn) {
  if (!S.cur || $("#dlg").open) return;
  if (DECIDING && status) {
    // a double-click on Approve: the second click is ignored (no "question was closed" toast). On another card it is said.
    if (S.cur.id !== decidingId) toast(`Card #${decidingId} is still being saved. Try again in a moment.`, 3000);
    return;
  }
  decidingId = S.cur.id;
  DECIDING++;
  if (!status) {
    savingEditsFor = S.cur.id;
    syncDecisionButtons();
  }
  try {
    return await decide_(status, btn);
  } finally {
    DECIDING--;
    if (!status) {
      savingEditsFor = null;
      syncDecisionButtons();
    }
  }
}
async function decide_(status, btn) {
  if (!S.CARD_READY) {
    toast("Wait for the card to finish loading before saving.", 4000);
    return;
  }
  const sid = S.cur.id; // round 11 (part-timer r4): the card is fixed when the action starts (see act())
  if (
    status === "rejected" &&
    ((S.cur.status === "approved" && S.cur.exported) || (S.cur.exported_elsewhere || []).some(x => x.this_card))
  ) {
    // v0.4.4 #7: say why, before asking anything (a card moved back to Pending is in that file just the same)
    await ask({
      title: "Can't reject",
      html: `<p>Card #${sid} was already exported, so it can't be rejected here.</p><p class="small">If it shouldn't be in MC Trade, remove it there and add a note on the card.</p>`,
      buttons: [{label: "OK", cls: "primary", value: 1, primary: true}],
    });
    return;
  }
  // round 14 (LOST SAVE): a click while the previous save is still running used to be ignored without a word (busy button).
  // It now waits for that save, then saves what is on the form at that moment.
  if (S.SAVING || btn.getAttribute("aria-busy") === "true") {
    toast("Saving your previous change first…", 2500);
    if (!(await waitSaveIdle())) {
      await ask({
        title: "Not saved",
        html: "<p>The last save is still running. Your edits are still here. Save again in a moment.</p>",
        buttons: [{label: "OK", cls: "primary", value: 1, primary: true}],
      });
      return;
    }
    if (!S.cur || S.cur.id !== sid) {
      toast(`Not saved: you moved from card #${sid} to another card.`, 6000);
      return;
    }
  }
  // 2026-12: everything below waits for the server several times, and the person can go on to another card or page meanwhile. The
  // card is read once, here. The form is read here and again right before it is sent, while this card is still the one in it.
  const cur = S.cur,
    did = {approved: "approved", rejected: "rejected", pending: "moved back to pending"}[status] || "saved",
    here = () => !!S.cur && S.cur.id === sid && location.hash.split("?")[0] === "#review/" + sid;
  const body = {status, card_id: sid, version: cur.version};
  let sent;
  const readForm = () => {
    if (!S.cur || S.cur.id !== sid) return;
    sent = formSnap();
    body.fields = collect();
    body.note = $("#note").value;
    if (status === "approved" && visitId === sid) {
      syncVisibility();
      body.review_ms = Math.round(visibleMs);
    }
  };
  readForm();
  // not saved, and the person is on another card or page: no question and no red box there, only what became of this card
  const gone = why => {
    if (here()) return false;
    const kept = localStorage.getItem(draftKey(sid)) ? " Your edits are kept as a draft." : "";
    toast(`Card #${sid} was not ${did}: ${why} Open it to try again.${kept}`, 9000);
    return true;
  };
  const closed = r => {
    if (r.cancelled && !gone("the question was closed first.")) dlgStopped(r);
  };
  // saved, and the person is on another card or page: they stay there. Undo is for this card, not for the batch on screen.
  const tellAway = async (more = "") => {
    let u = null;
    try {
      u = await call("/api/undo" + (cur.batch ? "?batch=" + encodeURIComponent(cur.batch) : ""));
    } catch {}
    if (!here()) refreshView();
    const mine = u && new RegExp(`#${sid}\\b`).test(u.label || "");
    toast(`✓ #${sid} ${did}.${more}`, 8000, mine ? () => doUndo({id: u.id, batch: u.batch || cur.batch}) : false);
  };
  // v0.4.1 #5: the duplicate question is asked ONCE, in the Same/Different box (Approve doesn't ask it again in a dialog)
  // v0.4.7 #9: a misread on the form is named first (it, not the look-alike, is what blocks)
  if (status === "approved" && sameOpen()) {
    let h0 = {},
      ov0 = [];
    try {
      const v0 = await post("/api/validate", {fields: body.fields, card_id: sid});
      h0 = v0.hard || {};
      ov0 = v0.admin_can || v0.overridable || [];
    } catch {}
    if (gone(Object.values(h0)[0] || "answer the question about the look-alike first.")) return;
    if (Object.keys(h0).length) {
      toast(blockedMsg(h0, ov0), 5000);
      return;
    }
    sameToast(4000);
    $("#rDupQ").scrollIntoView({block: "center"});
    return;
  }
  // round 13 (part-timer r5): the AI status on screen can be out of date (queued or started after the page loaded): ask the
  // server first, so the "AI check hasn't finished" prompt always shows, and an AI-only change never gives a silent 409
  clearTimeout(rPoll); // round 14: no AI-poll reload while this decision is being prepared
  let fr0 = null;
  if (status === "approved" || status === "rejected") {
    try {
      fr0 = await call("/api/cards/" + sid);
    } catch {}
  }
  if (fr0 && cardSig(fr0.card) === cardSig(cur.card)) body.version = fr0.version;
  // round 16 (reviewer r15 N1/#7): check the form FIRST, so nobody confirms the "already exported?" dialog only to be refused;
  // the refusal lists every problem at once
  let soft0 = {}; // round 22: soft problems known up front, so the reason is asked in the SAME dialog (at most one dialog)
  if (status === "approved") {
    try {
      readForm();
      vSeq++;
      const v_ = await post("/api/validate", {fields: body.fields, card_id: sid}),
        hard_ = v_.hard || {};
      soft0 = v_.errors || {};
      if (Object.keys(hard_).length) {
        if (gone(Object.values(hard_).join(" "))) return;
        const all_ = {...(v_.errors || {}), ...hard_};
        showErrors(all_, true, v_.admin_can || v_.overridable);
        // round 21 (mctrade-admin r20): a 'looks misread' check can be wrong. When every blocker is that kind and the form is saved, the reviewer may confirm it
        const ov = v_.overridable || [];
        // round 22: the refusal shows once (inline + one summary line), no dialog; 'This is correct' sends field + exact value + version
        if (!recomputeDirty()) confirmBtn(ov, sid, hard_); // the button covers the overridable blocks; others still need fixing
        // v0.4.6 #3: Approve is never silent: a reviewer is told an admin has to confirm it
        // v0.4.6 #4: when the blocker is a misread (Morg4n), the toast names it
        toast(blockedMsg(hard_, v_.admin_can || ov), 5000);
        focusFirstError();
        return;
      }
    } catch {}
  }
  const aiWas = fr0 ? fr0.ai_status : cur.ai_status; // approving doesn't wait for the AI; a queued check is cancelled, a running one leaves suggestions
  // round 15 (part-timer): ONE dialog for AI-not-finished + already-known cross-batch look-alikes (no two questions in a row)
  // round 20 (reviewer r19): cards already marked "Different person" don't bring back the 'may send twice' warning
  // v0.4.2 #3 (reviewer Med-High): 'Different' answers the look-alike question, but Approve still says once that this person
  // was exported before / may be in MC Trade, so it is never a silent second import
  // v0.4.4 #4 (coordinator/reviewer): look-alikes you already marked Different were named when you pressed Different
  // ("N exported before"); Approve warns only about NEW information, so Enter approves in one press after Different
  // v0.4.5 #4 (data-manager: no warning for Grace/Jonah after Different): the user's rule is that Approve ALWAYS says when this
  // person was exported before, Different or not, in ONE dialog. An MC Trade look-alike alone shows no dialog (the box says it).
  // v0.4.6 #6: ONE dialog with the same count as the duplicate box ("Exported before (N)"); Different is remembered per pair
  // (the Same/Different question is not asked again from either card), but Approve still says once that it was exported (v0.4.5 rule)
  const xe0 = status === "approved" ? (cur.exported_elsewhere || []).filter(x => (x.times || 0) > 0) : [];
  // round 23 (newcomer r22): a choice already made on the card (or 'Different person' when adding as new is the only choice) is sent, so it is not asked again
  if (status === "approved" && cur.dupes && !body.crm_action) {
    // one that was about other contacts than today's is not sent where there is a choice: the server asks
    if (cur.dupes.crm_action && (cur.dupes.crm_chosen || !cur.dupes.updates_enabled))
      body.crm_action = cur.dupes.crm_action;
    else if ((cur.dupes.crm || []).length && !cur.dupes.updates_enabled) body.crm_action = "create_new";
    if (body.crm_action) body.crm_auto = true; // the page's answer: History doesn't call it the reviewer's choice
  }
  const aiBusy =
    (status === "approved" || status === "rejected") &&
    ["queued", "checking"].includes(aiWas) &&
    cur.status === "pending";
  const asks = status === "rejected" || aiBusy || (status === "approved" && xe0.length > 0);
  if (asks && gone("there is a question to answer first.")) return;
  // v0.4.1 #6 (reviewer #1): Reject (button or R) asks first; unsaved edits, the note too, are saved with it, never dropped
  if (status === "rejected" && !aiBusy) {
    recomputeDirty();
    const ed = [...dirtyIds].map(i => LABEL[i.replace(/^x_/, "")] || (i === "note" ? "Note" : i.replace(/^x_/, "")));
    const rr = await ask({
      title: `Reject card #${sid}?`,
      html: ed.length ? `<p>Your edits (${esc(ed.join(", "))}) are saved with it.</p>` : "",
      buttons: [
        {label: "Reject", cls: "danger", value: 1},
        {label: "Cancel", cls: "primary", value: null, primary: true, focus: true},
      ],
    });
    if (!rr.value) {
      closed(rr);
      return;
    }
  }
  if (aiBusy || (status === "approved" && xe0.length)) {
    const bits = [];
    // v0.4.3 #8 (newcomer): ONE wording for the AI not being finished
    if (aiBusy)
      bits.push(
        `<p>AI check not finished.${aiWas === "queued" ? " Deciding now <b>cancels</b> it." : " Its suggestions appear later."}</p>`,
      );
    if (status === "approved" && xe0.length) bits.push(`<p>${esc(xeLine(xe0))} ${xeNext(xe0)}</p>`); // round 23 (datamanager/reviewer r22): asked even while the AI is checking
    const needWhy = status === "approved" && Object.keys(soft0).length > 0;
    if (needWhy)
      bits.push(
        `<ul>${Object.values(soft0)
          .map(m => `<li>${esc(m)}</li>`)
          .join("")}</ul><p>Fix them on the form, or approve anyway and say why.</p>`,
      );
    const warn0 = xe0.length;
    let t0;
    if (status === "rejected") t0 = "Reject before the AI check?";
    else if (aiBusy && warn0) t0 = "Approve anyway?";
    else if (aiBusy) t0 = "AI check not finished";
    else if (xe0[0].other_name) t0 = "Same person?";
    else t0 = "Exported before"; // not rejecting and no AI wait: this dialog is here because of xe0
    if (aiBusy && t0 === "AI check not finished") bits[0] = bits[0].replace("AI check not finished. ", ""); // v0.4.5 UX: the title already says it
    // v0.4.8 #12 (newcomer: stacked AI + Exported-before messages): one short message when both apply
    if (aiBusy && warn0 && status === "approved" && !needWhy) {
      bits.length = 0;
      bits.push(
        `<p>${esc(xeLine(xe0))} The AI check isn't finished${aiWas === "queued" ? "; approving cancels it" : ""}. ${xeNext(xe0)}</p>`,
      );
    }
    if (aiBusy) bits.push("<p>You can wait here for up to 15 minutes. The AI can keep working after that.</p>");
    const r0 = await ask({
      title: t0,
      html: bits.join(""),
      input: needWhy
        ? {
            label: "Reason for approving anyway",
            placeholder: "e.g. card has no email, phone confirmed by hand",
            required: "A reason is needed to approve anyway.",
            max: 300,
          }
        : null,
      // v0.4.1 #1: when this person was exported before, Cancel is the default (Enter or a held key never approves through it)
      // v0.4.4 #4: ONE dialog for AI + exported + MC Trade, and it always has Cancel
      buttons:
        warn0 && status === "approved"
          ? [
              {label: "Approve anyway", value: 1},
              ...(aiBusy ? [{label: "Wait for the AI", value: "wait"}] : []),
              {label: "Cancel", cls: "primary", value: null, primary: true, focus: true},
            ]
          : // v0.4.5 (reviewer HIGH): Cancel has the focus and Enter never approves or rejects through this dialog
            [
              {label: status === "approved" ? "Approve now" : "Reject now", value: 1},
              ...(aiBusy ? [{label: "Wait for the AI", value: "wait"}] : []),
              {label: "Cancel", cls: "primary", value: null, primary: true, focus: true},
            ],
    });
    if (r0.value === "wait") {
      waitForAI(sid);
      return;
    } // v0.4.3 #8: really waits: a status line, then a message when it is done
    if (!r0.value) {
      closed(r0);
      return;
    }
    if (needWhy) {
      if (!(r0.input || "").trim()) {
        toast("A reason is needed to approve anyway.", 4000);
        return;
      }
      body.override_reason = r0.input;
    }
    if (warn0 && status === "approved") {
      body.confirm_cross_batch = true;
      if ((cur.dupes.crm || []).length && !cur.dupes.updates_enabled && !body.crm_action) {
        body.crm_action = "create_new";
        body.crm_auto = true;
      }
    } // v0.4.1 #5: no second "Already in MC Trade?" question
    clearTimeout(rPoll);
    try {
      const fr = await call("/api/cards/" + sid);
      if (cardSig(fr.card) === cardSig(cur.card)) body.version = fr.version;
    } catch {}
  }
  clearTimeout(rPoll);
  S.SAVING = true;
  recomputeDirty();
  let busyLabel = "Saving…";
  if (status === "approved") busyLabel = "Approving…";
  else if (status === "rejected") busyLabel = "Rejecting…";
  let saved = null;
  try {
    await busy(btn, busyLabel, async () => {
      for (let tries = 0; tries < 5; tries++) {
        try {
          await draftSent;
          // round 15 (part-timer): values typed WHILE the save/approve was waiting (dialogs, network) are included, not lost
          readForm(); // v0.4.7 #10: the baseline is what THIS request sends
          saved = await post("/api/cards/" + sid, body);
          if (saved && saved.version && S.cur && S.cur.id === sid) S.cur.version = saved.version; // round 14: the next quick save uses the new version at once
          if (saved && saved.card) LASTOK[sid] = cardSig(saved.card);
          if (S.cur && S.cur.id === sid) clearTimeout(keepDraft.t);
          delete SS.draft;
          markSaved(sid, sent); // reviewer r8 / round 12 / round 14: no ghost draft or badge after a save
          const cnt = await refreshCounts();
          STATUS[sid] = saved.status;
          if (status === "approved" || status === "rejected") {
            let aiNote = ""; // v0.4.9 #10: ONE toast, below
            if (aiWas === "queued") aiNote = " The waiting AI check was cancelled.";
            else if (aiWas === "checking") aiNote = " Any AI suggestions will appear on the card later.";
            // round 8 (part-timer r2): 'Next' stays inside THIS card's batch, asked from the server (also when the card was opened
            // by a direct link); "All done" only when that batch has no pending card left at all
            // v0.4.7 #10: a value typed on THIS card while Approve was being sent is saved to THIS card (never carried to the next one)
            // v0.4.8 #10 (skeptic N3: "TYPED" saved as "TYPE"): wait until typing stops, save, and repeat while it still differs
            let lastSaved = false,
              ver_ = saved.version;
            for (let k = 0; k < 4 && S.cur && S.cur.id === sid; k++) {
              const t1 = Date.now();
              while (Date.now() - (S.lastInput || 0) < 700 && Date.now() - t1 < 4000)
                await new Promise(r_ => setTimeout(r_, 100));
              if (!recomputeDirty()) break;
              const snap_ = formSnap();
              try {
                const s2 = await post("/api/cards/" + sid, {
                  fields: collect(),
                  note: $("#note").value,
                  card_id: sid,
                  version: ver_,
                });
                if (s2 && s2.version) {
                  ver_ = s2.version;
                  if (S.cur && S.cur.id === sid) S.cur.version = s2.version;
                }
                markSaved(sid, snap_);
                lastSaved = true;
              } catch (e2) {
                keepDraft();
                toast(
                  `Card #${sid} ${status}, but your last edit was not saved: ${e2.message} It is kept as a draft on #${sid}.`,
                  8000,
                );
                return;
              }
            }
            // v0.4.9 #10 (skeptic: two toasts after Approve with an edit): the ONE message below says it, after the page moves on
            const myB = cur.batch || null,
              o = order(),
              i = o.indexOf(sid);
            let pl = null;
            try {
              const qs = new URLSearchParams({status: "pending"});
              if (myB) qs.set("batch", myB);
              else qs.set("limit", "500");
              pl = (await call("/api/cards?" + qs)).filter(x => x.id !== sid);
            } catch {} // audit 2026-10: capped without a batch
            if (!here() || $("#dlg").open) {
              // moved on, or about to (the question before leaving is open): the page is theirs
              await tellAway((lastSaved ? " Your last edit was saved too." : "") + aiNote);
              if (here()) await openCard(sid, {keep: true});
              return;
            }
            let nx2;
            if (pl) {
              const ids = new Set(pl.map(x => x.id));
              nx2 =
                (i >= 0 ? (o.slice(i + 1).find(x => ids.has(x)) ?? o.slice(0, i).find(x => ids.has(x))) : undefined) ??
                (pl.find(x => x.id > sid) || pl[0] || {}).id;
            } else {
              const pend = x => x !== sid && STATUS[x] === "pending";
              nx2 = i >= 0 ? (o.slice(i + 1).find(pend) ?? o.slice(0, i).find(pend)) : undefined;
            }
            const bq = "#queue?s=pending&batch=" + encodeURIComponent(myB || "__none__");
            // v0.4.2 #9 (newcomer: no Undo on screen after Approve): the route change cleared the toast; show it again, with Undo
            const msgU =
              `✓ #${sid} ${status}.` +
              (lastSaved ? " Your last edit was saved too." : "") +
              (pl && pl.length ? ` ${pl.length} left.` : "") +
              aiNote;
            if (nx2 !== undefined) {
              location.hash = "review/" + nx2;
              setTimeout(() => toast(msgU, 8000, true), 400);
            } else if (pl) {
              const more = (cnt && (cnt.own_pending ?? cnt.mine_pending)) || 0,
                msg_ =
                  `${more ? "This batch is done" : "All done"}: no pending cards are left in ${cur.batch_label || "this batch"}.` +
                  (more ? ` ${more} more to review in your other batches.` : "");
              location.hash = bq;
              setTimeout(
                () =>
                  toast(
                    msg_ + ` (#${sid} ${status}.)` + (lastSaved ? " Your last edit was saved too." : "") + aiNote,
                    8000,
                    true,
                  ),
                400,
              );
            } // after the route change (it clears toasts)   // round 22: a toast, not one more dialog
            else {
              toast(`✓ #${sid} ${status}. Couldn't check what is still pending: back to the queue.`, 5000, true);
              location.hash = bq;
            }
          } else {
            const sp = saved.save_problems || {};
            if (!here()) return await tellAway();
            let msg = "Changes saved.";
            if (status === "pending") msg = `Card #${sid} moved back to pending.`;
            else if (Object.keys(sp).length)
              msg = "Saved, but it can't be approved yet: " + Object.values(sp).join(" ");
            toast(saved.notice || msg, saved.notice || Object.keys(sp).length ? 7000 : 4500, true);
            await openCard(sid, {keep: true}); // round 12; round 14: keep typing done during the save
            if (Object.keys(sp).length && here()) {
              showErrors(sp, true);
              confirmBtn(S.cur.overridable, sid, S.cur.hard);
              // v0.4.1 #8: the Confirm buttons stay after Save
              focusFirstError();
            } // reviewer r7
          }
          return;
        } catch (e) {
          if (saved) return await tellAway(); // it is on the server, whatever went wrong after that
          const need = e.data && e.data.need,
            why = e.status ? e.message : "The scanner did not answer."; // the browser's own words are "Failed to fetch"
          if (!e.status) {
            // no answer: it can be saved all the same, so the card is asked before anything is said about it
            let now = null;
            try {
              now = await call("/api/cards/" + sid);
            } catch {}
            if (now && status && now.card.status === status && cur.card.status !== status) {
              await tellAway();
              if (here()) await openCard(sid, {keep: true});
              return;
            }
            if (!now || now.version !== body.version) {
              const m = `No answer from the scanner. Card #${sid} may or may not be ${did}.`;
              if (!here()) return toast(m + " Open it to check.", 9000);
              if (now) await openCard(sid, {keep: true});
              await ask({
                title: "No answer from the scanner",
                html: `<p>${m}</p><p class="small">Check it before you try again. Your edits are still here.</p>`,
                buttons: [{label: "OK", cls: "primary", value: 1, primary: true}],
              });
              return;
            }
          }

          if (need === "confirm_redecide" && here()) {
            const r = await ask({
              title: "Change an earlier decision?",
              html: `<p>${esc(e.message)}</p><p class="small">The earlier decision stays in the card's history.</p>`,
              buttons: [
                {label: `Yes, mark it ${status}`, cls: "primary", value: 1, primary: true},
                {label: "Cancel", value: null},
              ],
            });
            if (!r.value) {
              closed(r);
              return;
            }
            body.confirm_redecide = true;
            continue;
          }
          if (need === "stale" && !body._selfRetry) {
            // round 14: stale only because of OUR OWN previous save -> send again, no dialog
            try {
              const fr = await call("/api/cards/" + sid);
              if (LASTOK[sid] && LASTOK[sid] === cardSig(fr.card)) {
                body.version = fr.version;
                body._selfRetry = 1;
                continue;
              }
            } catch {}
          }
          if (gone(why)) return;
          if (need === "stale" || need === "wrong_card") {
            await ask({
              title: "The card changed",
              html: `<p>${esc(e.message)}</p><p class="small">Your edits are still here. Check them and save again.</p>`,
              buttons: [{label: "Reload the card", cls: "primary", value: 1, primary: true}],
            });
            if (here()) await openCard(sid, {keep: true});
            return;
          }
          if (need === "confirm_cross_batch") {
            const r = await ask({
              title: "Same person already approved in another batch?",
              html:
                `<p>${esc(e.message)}</p>` +
                ((e.data.others || []).length > 1 ? `<p>Open: ${e.data.others.map(cardLink).join(", ")}</p>` : "") +
                `<p class="small">“Approve this one too” doesn't change the other cards.</p>`,
              // v0.4.6 #1: no "Open" for cards in someone else's batch (the server sends no id for them)
              buttons: [
                ...(e.data.other
                  ? [
                      {
                        label:
                          (e.data.others || []).length > 1
                            ? `Open the first of these ${e.data.others.length} cards`
                            : "Open that card",
                        value: "open",
                      },
                    ]
                  : []),
                {label: "Different person: approve this one too", value: "go"},
                {label: "Cancel", cls: "primary", value: null, primary: true, focus: true},
              ],
            });
            if (r.value === "open") {
              location.hash = "review/" + e.data.other;
              return;
            }
            if (!r.value) {
              closed(r);
              return;
            }
            body.confirm_cross_batch = true;
            continue;
          }
          if (need === "true_duplicate") {
            await ask({
              title: "Duplicate scan",
              html: `<p>${esc(e.message)}</p>`,
              buttons: [{label: "OK", cls: "primary", value: 1, primary: true}],
            });
            return;
          }
          if (need === "fix" && !status) {
            // reviewer r9: a refused SAVE says so, lists every problem, and keeps the unsaved markers
            let all_ = {...(e.data.errors || {})};
            try {
              const v_ = await post("/api/validate", {fields: collect(), card_id: sid});
              all_ = {...v_.errors, ...v_.hard, ...all_};
            } catch {}
            if (gone(e.message)) return;
            showErrors(all_, true);
            await ask({
              title: "Not saved: fix these first",
              html: `<ul>${Object.entries(all_)
                .map(
                  ([k, m]) =>
                    `<li>${esc(m)}${(e.data.errors || {})[k] ? " <b>(blocks saving)</b>" : " (blocks approving later)"}</li>`,
                )
                .join("")}</ul><p>Nothing was saved. Fix the values marked “blocks saving”, then save again.</p>`,
              buttons: [{label: "OK", cls: "primary", value: 1, primary: true}],
            });
            recomputeDirty();
            focusFirstError();
            return;
          }
          if (need === "fix") {
            try {
              const v_ = await post("/api/validate", {fields: collect(), card_id: sid});
              e.data.errors = {...(v_.errors || {}), ...(v_.hard || {}), ...(e.data.errors || {})};
            } catch {} // round 16: every problem
            if (gone(e.message)) return;
            showErrors(e.data.errors, true);
            await ask({
              title: "These values can't be approved",
              html: `<ul>${Object.values(e.data.errors)
                .map(m => `<li>${esc(m)}</li>`)
                .join(
                  "",
                )}</ul><p>Fix them, then approve. A card needs a first name, a full email (like name@company.com) and phones with 7+ digits.</p>`,
              buttons: [{label: "OK", cls: "primary", value: 1, primary: true}],
            });
            focusFirstError();
            return;
          }
          if (need === "fix_or_override") {
            showErrors(e.data.errors, true);
            const r = await ask({
              title: "Some details are missing or look wrong",
              html: `<ul>${Object.values(e.data.errors)
                .map(m => `<li>${esc(m)}</li>`)
                .join("")}</ul><p>Fix them on the form (recommended), or approve anyway and say why.</p>`,
              buttons: [
                {label: "Fix the fields", cls: "primary", value: null, primary: true},
                {label: "Approve anyway", value: "override", needInput: true},
              ],
              input: {
                label: "Reason for approving anyway (at least 3 letters)",
                placeholder: "e.g. card has no email, phone confirmed by hand",
                required: "A reason is needed to approve anyway.",
                max: 300,
              },
            });
            if (r.value !== "override") {
              focusFirstError();
              return;
            }
            body.override_reason = r.input;
            continue;
          }
          if (need === "resolve_duplicate") {
            await ask({
              title: "Possible duplicate",
              html: `<p>${esc(e.message)}</p>`,
              buttons: [{label: "OK", cls: "primary", value: 1, primary: true}],
            });
            $("#rDupQ").scrollIntoView({block: "center"});
            return;
          }
          if (need === "crm_choice") {
            const {matches, sure, state} = e.data,
              sample = matches[0].sample,
              held = state === "ask" || state === "same",
              upd = cur.dupes.updates_enabled && (sample || sure),
              main = {cls: "primary", primary: true};
            const r = await ask({
              title: "Already in MC Trade?",
              html:
                `<p>The card says <b>${esc([$("#first_name").value, $("#last_name").value].join(" ").trim())}</b>. In MC Trade:</p>${crmList(matches)}` +
                (sample
                  ? `<p class="small">Practice contacts only: the card is exported as a <b>new</b> contact.</p>`
                  : state === "new"
                    ? `<p class="small">If you add it as new, it is marked <b>Check</b> in the MC Trade file.</p>`
                    : ""),
              buttons: [
                ...(upd ? [{label: "Same person: update their contact", value: "update_existing", ...main}] : []),
                ...(state === "same"
                  ? []
                  : [{label: "Add as new contact", value: "create_new", ...(upd || held ? {} : main)}]),
                // approved, and the MC Trade file leaves it out: the box on the card asks again. Not for a card the file
                // would add as new: that is no "later"
                ...(held
                  ? [{label: "Approve, decide later", value: "later", ...(upd ? {} : {...main, focus: true})}]
                  : []),
                {label: "Cancel", value: null},
              ],
            });
            if (!r.value) {
              closed(r);
              return;
            }
            body.crm_auto = r.value === "later";
            body.crm_action = body.crm_auto ? "create_new" : r.value;
            const ids = matches.map(x => x.profile_id);
            body.crm_seen = r.value === "update_existing" ? ids.slice(0, 1) : ids;
            continue;
          }
          // round 13 (part-timer r5): never fail silently: say why in a dialog, not only a short toast
          let title = "Not saved";
          if (status === "approved") title = "Not approved";
          else if (status === "rejected") title = "Not rejected";
          await ask({
            title,
            html: `<p>${esc(why)}</p><p class="small">Nothing changed. Your edits are still here.</p>`,
            buttons: [{label: "OK", cls: "primary", value: 1, primary: true}],
          });
          return;
        }
      }
    });
  } finally {
    S.SAVING = false;
    recomputeDirty();
  } // round 21: never a stuck 'Saving…' after a refused save
}
$("#bApprove").onclick = e => decide("approved", e.currentTarget);
$("#bReject").onclick = e => decide("rejected", e.currentTarget);
$("#bSave").onclick = e => decide(null, e.currentTarget);
$("#bPending").onclick = e => decide("pending", e.currentTarget);
const step = d => {
  if (DECIDING && !S.SAVING) {
    // Approve is still checking the card, and goes on to the next one by itself
    toast(`Card #${decidingId} is being checked. One moment…`, 2000);
    return;
  }
  const id = S.cur ? S.cur.id : +location.hash.split("/")[1], // the next card can still be loading
    o = navOrder(id),
    i = o.indexOf(id);
  // opened from a link (not in the current queue list): J/K go to the nearest card of the list by number
  let n;
  if (i >= 0) n = o[i + d];
  else if (d > 0) n = o.filter(x => x > id).sort((a, b) => a - b)[0];
  else n = o.filter(x => x < id).sort((a, b) => b - a)[0];
  if (n !== undefined) location.hash = "review/" + n;
  else toast(d > 0 ? "No next card in the queue list." : "No previous card in the queue list.");
};
$("#backFile").onchange = async e => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file || !S.cur) return;
  if (S.dirty) {
    toast("Save your edits first, then add the back.", 4000);
    return;
  }
  const send = confirm => {
    const fd = new FormData();
    fd.append("image", file);
    if (confirm) fd.append("confirm_other_person", "1");
    return call(`/api/cards/${S.cur.id}/back`, {method: "POST", body: fd});
  };
  toast("Reading the back of the card…", 15000);
  try {
    let r;
    try {
      r = await send(false);
    } catch (x) {
      if (x.data?.need !== "confirm_other_person") throw x;
      hideToast(/^Reading the back/);
      const a = await ask({
        title: "This looks like a different person's card",
        html: `<p>${esc(x.message)}</p>`,
        buttons: [
          {label: "Don't add it", value: null, primary: true},
          {label: "It IS the back of this card: add it", value: 1},
        ],
      });
      if (!a.value) {
        toast("Nothing was added.", 3000);
        return;
      }
      toast("Reading the back of the card…", 15000);
      r = await send(true);
    }
    hideToast(/^Reading the back/);
    toast(
      (r.filled.length
        ? "Back added. Filled: " + r.filled.map(k => LABEL[k] || k).join(", ")
        : "Back added. Nothing new found on it.") +
        (r.not_added && Object.keys(r.not_added).length
          ? " Not added (not clearly printed, or doesn't match the card's email): " +
            Object.entries(r.not_added)
              .map(([k, v]) => (LABEL[k] || k) + " " + [].concat(v).join(", "))
              .join("; ") +
            ". Type it in if it is right."
          : ""),
      r.not_added && Object.keys(r.not_added).length ? 9000 : 4000,
      true,
    );
    openCard(S.cur.id);
  } catch (x) {
    hideToast(/^Reading the back/);
    toast("Not added: " + x.message, 5000);
  } finally {
    hideToast(/^Reading the back/);
  }
};
$("#bDelete").onclick = async () => {
  // the copies merged into this card are cards of their own, with the photo and all details
  const copies = (S.cur.merged_copies || []).map(i => "#" + i).join(", ");
  const r = await ask({
    title: `Delete card #${S.cur.id} permanently?`,
    html:
      (copies
        ? `<p><b>Copies of this card stay, with the photo and the details: ${esc(copies)}.</b> Delete each of them too.</p>`
        : "") +
      `<p>For removal requests. Deletes the photo, details and stored export copies. This can't be undone. The audit log keeps who did what and when, with personal details removed. Files already in MC Trade must be removed there.</p><details class="more small"><summary>More</summary>Details it gave to another card in a merge are deleted there too. Export files already downloaded to a computer must be deleted there as well. The scanner's backups still hold the card for up to 30 days; restoring one doesn't bring it back.</details>`,
    buttons: [
      {label: "Delete permanently", cls: "danger", value: 1},
      {label: "Cancel", value: null, primary: true},
    ],
  });
  if (!r.value) return;
  try {
    const x = await post(`/api/admin/cards/${S.cur.id}/delete`, {confirm: S.cur.id});
    const from = (x.merged_into || []).map(i => "#" + i).join(", "),
      back = (x.moved_to_pending || []).map(i => "#" + i).join(", ");
    const msg =
      `Card #${x.deleted} deleted.` +
      (from ? ` The details it had given to ${from} are deleted there too.` : "") +
      (back ? ` Back in pending: ${back}. Open and check.` : "") +
      (copies ? ` Copies still here: ${copies}. Delete them too.` : "") +
      (x.files_left
        ? ` ${plural(x.files_left, "file")} could not be removed yet; the scanner tries again every hour.`
        : "") +
      (x.backups.text ? " " + x.backups.text : "");
    location.hash = SS.queueHash || "queue";
    setTimeout(() => toast(msg, Math.max(4500, msg.length * 70)), 400); // after the route change (it clears toasts)
    refreshCounts();
  } catch (e) {
    toast("Not deleted: " + e.message, 5000);
  }
};
$("#prev").onclick = () => step(-1);
$("#next").onclick = () => step(1);
$("#bSkip").onclick = () => step(1);
$("#zoom").onclick = $("#rImg").onclick = () => $("#zoomDlg").showModal();
// v0.4 #4: Enter approves only when nothing could be lost or skipped: no dialog open, no unsaved edits, no shown error,
// the card loaded and pending, and focus not on a button/link/textarea (those keep their own Enter). The server still validates.
function enterOk(e) {
  const a = document.activeElement,
    t = a && a.tagName;
  if (e.repeat || !ENTER_ARMED || Date.now() < S.ENTER_AFTER) return false; // v0.4.1 #1: no key repeat, a key-up between approvals, a pause after the next card loads
  if (
    document.querySelector("dialog[open]") ||
    S.dirty ||
    recomputeDirty() ||
    S.SAVING ||
    !S.CARD_READY ||
    !S.cur ||
    S.cur.status !== "pending"
  )
    return false;
  if (/^(BUTTON|A|TEXTAREA|SELECT|SUMMARY|INPUT)$/.test(t) || (a && a.isContentEditable)) return false; // v0.4.1 #1: never while focus is in a field
  if (sameOpen()) return false; // v0.4.1 #1: Same/Different not answered yet
  if (!$("#rErr").hidden || $$("#fields .f.err").length || $("#bApprove").hidden || $("#bApprove").disabled)
    return false;
  return !e.shiftKey && !e.isComposing;
}
const sameBtns = () => {
  const q = $("#rDupQ");
  return !!(q && !q.hidden && q.querySelector("#dSame, #dDiff"));
};
// a look-alike nobody has answered yet; a rejected one is a hint and never holds the card up (the server says the same)
const liveDupes = d =>
  !!d.dupes.hidden_open || (d.dupes.queue || []).some(x => !x.kept_apart && x.other_status !== "rejected");
const sameOpen = () => sameBtns() && (!S.cur || liveDupes(S.cur)); // no card yet: the last one is still on screen
// v0.4.6 #4/#9: ONE message for "why can't I approve yet": a misread on the saved card is named first; "Same or Different"
// only when there is a Same button; never the same toast twice in a row
let lastSameT = 0;
// v0.4.7 #4 (newcomer/part-timer/reviewer): ONE message for Approve on a blocked card. A reviewer reads "An admin needs to
// confirm this." FIRST whenever an admin could confirm the block; then what is wrong, and the button that hands it over.
function blockedMsg(hard, ov) {
  const ks = Object.keys(hard || {}),
    isAdm = S.ME && S.ME.role === "admin",
    f_ = collect();
  const mis = ks.find(k => /misread|“\|”/i.test(String(hard[k]))),
    mv = mis ? f_[mis === "name" ? "first_name" : mis] : "";
  const what = mis && typeof mv === "string" && mv ? `"${mv}" looks misread.` : String(hard[ks[0]] || "");
  // v0.4.9 #8: name the real button for this role, or say plainly that it must be fixed
  if (isAdm) return what + ($("#rErr [data-confirm]") ? " Fix it, or press Confirm in the red box." : " Fix it first.");
  // v0.4.8 #6: never "click Needs admin" when it was clicked already, or when there is no such button
  if (S.cur && S.cur.needs_admin) return what + " Waiting for an admin.";
  return (
    what +
    (ks.some(k => k !== "phones" && (ov || []).includes(k)) && $("#bNeedsAdmin")
      ? " Fix it, or press Needs admin in the red box."
      : " Fix it first.")
  );
}
function sameMsg() {
  const h = (S.cur && S.cur.hard) || {};
  if (Object.keys(h).length) return blockedMsg(h, S.cur.overridable);
  return $("#rDupQ #dSame")
    ? "Same person? Answer Same or Different first."
    : "Same person or different? Answer first.";
}
function sameToast(ms) {
  if (Date.now() - lastSameT < 2500) return;
  lastSameT = Date.now();
  toast(sameMsg(), ms || 4000);
}
let ENTER_ARMED = true;
S.ENTER_AFTER = 0;
const ENTER_PAUSE = 600;
document.addEventListener("keyup", e => {
  if (e.key === "Enter" || e.key.toLowerCase() === "a") ENTER_ARMED = true;
});
// The letter keys act without Ctrl, so speech input or a hand on the keyboard can press them by accident (WCAG 2.1.4). They can
// be switched off under More, for this browser. Enter, the arrows, Esc and Ctrl+Z always work.
try {
  $("#keyLetters").checked = localStorage.getItem("gacLetters") !== "off";
} catch {}
$("#keyLetters").onchange = e => {
  try {
    localStorage.setItem("gacLetters", e.target.checked ? "on" : "off");
  } catch {}
};
if (/Mac|iPhone|iPad/.test(navigator.platform)) $("#kUndo").textContent = "⌘Z";
document.addEventListener("keydown", e => {
  if ($("#v-review").hidden || document.querySelector("dialog[open]")) return;
  if (e.key === "Enter" && !e.ctrlKey && !e.metaKey && !e.altKey) {
    const inField = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
    if (enterOk(e)) {
      e.preventDefault();
      ENTER_ARMED = false;
      decide("approved", $("#bApprove"));
    } else if (!e.repeat && inField && document.activeElement.tagName === "INPUT") {
      e.preventDefault();
      toast(S.dirty ? "Unsaved. Save first." : "Esc, then Enter to approve.", 3000);
    } else if (!e.repeat && !inField && sameOpen() && !document.querySelector("dialog[open]")) sameToast(3000);
    return;
  }
  if (
    (e.metaKey || e.ctrlKey) &&
    !e.altKey &&
    e.key.toLowerCase() === "z" &&
    !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)
  ) {
    e.preventDefault();
    doUndo();
    return;
  }
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
    if (e.key === "Escape") {
      document.activeElement.blur();
      zoomReset();
    }
    return;
  }
  if (e.key === "Escape") {
    zoomReset();
    return;
  }
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    if (S.dirty) {
      toast("Save or discard your edits first.", 3000);
      return;
    }
    e.preventDefault();
    step(e.key === "ArrowRight" ? 1 : -1);
    return;
  }
  if (!$("#keyLetters").checked) return;
  const k = e.key.toLowerCase();
  if (e.repeat) {
    e.preventDefault();
    return;
  } // v0.4.1 #1: a held key acts once
  if (k === "a" && (!ENTER_ARMED || Date.now() < S.ENTER_AFTER || sameOpen())) {
    e.preventDefault();
    if (sameOpen()) sameToast(3000);
    return;
  }
  if (k === "a") {
    ENTER_ARMED = false;
    decide("approved", $("#bApprove"));
  } else if (k === "r") decide("rejected", $("#bReject"));
  else if (k === "j") step(1);
  else if (k === "k") step(-1);
  else if (k === "u") doUndo();
  else return;
  e.preventDefault();
});
export {dirtyVals, endReviewVisit, openCard};
