// The app's own dialog (ask) and the busy-button helper.
import {S} from "../core/state.js";
import {$, $$, esc} from "../core/dom.js";

async function busy(btn, label, fn) {
  if (btn.getAttribute("aria-busy") === "true") return;
  const old = btn.innerHTML,
    had = btn.matches(":focus-visible");
  btn._old = old;
  btn.setAttribute("aria-busy", "true");
  btn.disabled = true;
  btn.innerHTML = label;
  const t0 = Date.now(); // round 16 (part-timer r15): the busy label stays at least 0.5 s, so "Saving…" is seen even on a fast save
  try {
    return await fn();
  } finally {
    const w = 500 - (Date.now() - t0);
    if (w > 0) await new Promise(r => setTimeout(r, w));
    btn.removeAttribute("aria-busy");
    btn.disabled = ["bApprove", "bReject", "bSave", "bPending"].includes(btn.id) && !S.CARD_READY;
    btn.innerHTML = old;
    // a disabled button drops the keyboard focus, so it is given back, unless it has moved on. Not after a mouse click: fix a
    // field, click Save, press Enter to approve is the usual way, and with the focus on Save, Enter would save again. Not for
    // Approve and Reject: the next card is on screen by then, and a second Enter must not decide it.
    if (had && document.activeElement === document.body && !["bApprove", "bReject"].includes(btn.id))
      btn.focus({preventScroll: true});
  }
}

/* ---------- dialog helper ---------- */
function ask({title, html = "", input = null, buttons, wide = false, check = null, timeout = 0}) {
  $$('[aria-busy="true"]').forEach(b => {
    if (b._old !== undefined) {
      b.innerHTML = b._old;
      b.removeAttribute("aria-busy");
    }
  }); // no spinner behind a question
  const d = $("#dlg");
  d.classList.toggle("wide", !!wide);
  $("#dlgTitle").textContent = title;
  $("#dlgBody").innerHTML = html;
  $("#dlgErr").textContent = "";
  $("#dlgInputWrap").hidden = !input;
  if (input) {
    $("#dlgInputLabel").textContent = input.label;
    $("#dlgInput").value = input.value || "";
    $("#dlgInput").placeholder = input.placeholder || "";
    $("#dlgInput").maxLength = input.max || 200;
    $("#dlgInput").type = input.type || "text";
  }
  $("#dlgBtns").innerHTML = buttons
    .map(
      (b, i) =>
        `<button type="${b.primary ? "submit" : "button"}" class="btn ${b.cls || ""}${b.focus ? " dfocus" : ""}" data-i="${i}">${esc(b.label)}</button>`,
    )
    .join("");
  if (S.DLG_DONE) S.DLG_DONE({value: null, cancelled: true}); // round 14: a question replaced by another one is answered "cancelled", never left hanging
  return new Promise(res => {
    let tm = null;
    const done = v => {
      clearTimeout(tm);
      S.DLG_DONE = null;
      d.close();
      res(v);
    };
    if (timeout) tm = setTimeout(() => done({value: null, timedOut: true}), timeout); // v0.4.2 #2: the idle sign-out question
    S.DLG_DONE = done;
    $$("#dlgBtns button").forEach(
      el =>
        (el.onclick = async e => {
          e.preventDefault(); // the main button is the form's submit button, so Enter in any box presses it; nothing is sent
          const b = buttons[+el.dataset.i],
            val = $("#dlgInput").value.trim();
          if (b.needInput && input && !val) {
            $("#dlgErr").textContent = input.required || "Please fill this in.";
            $("#dlgInput").focus();
            return;
          }
          if (b.needInput && check) {
            el.disabled = true; // check may ask the server
            const ce = await check(val);
            el.disabled = false;
            if (S.DLG_DONE !== done) return; // closed in the meantime
            if (ce) {
              $("#dlgErr").textContent = ce;
              ($('#dlgBody [aria-invalid="true"]') || $("#dlgInput")).focus();
              return;
            }
          } // round 24: the dialog stays open on a bad input
          done({value: b.value, input: val});
        }),
    );
    d.oncancel = e => {
      e.preventDefault();
      done({value: null});
    };
    $("#dlgForm").onsubmit = e => e.preventDefault();
    d.showModal();
    (input ? $("#dlgBody [autofocus]") || $("#dlgInput") : $("#dlgBtns button.dfocus") || $("#dlgBtns button")).focus(); // reviewer r8: a destructive dialog focuses Cancel
  });
}

$("#dlgInput").type = "text";
export {ask, busy};
