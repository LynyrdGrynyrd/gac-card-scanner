// Temporary front views live for this card only. Never send a proposed value to Save here.
import {S} from "../core/state.js";
import {$, LABEL} from "../core/dom.js";
import {call} from "../core/api.js";

const panel = $("#compareFront"),
  method = $("#compareMethod"),
  go = $("#compareGo"),
  status = $("#compareStatus"),
  results = $("#compareResults"),
  previews = $("#comparePreviews");
let visit,
  pending,
  photos = [];

function element(name, text) {
  const el = document.createElement(name);
  if (text) el.textContent = text;
  return el;
}
function button(label, action) {
  const b = element("button", label);
  b.className = "btn small";
  b.type = "button";
  b.onclick = action;
  return b;
}
function controls() {
  const camera = method.value === "photos";
  $("#comparePhotos").hidden = !camera;
  method.disabled = !!pending;
  for (const b of previews.querySelectorAll("button")) b.disabled = !!pending;
  $("#compareTake").disabled = $("#compareChoose").disabled = !!pending || photos.length >= 2;
  go.textContent = camera ? "Compare photos" : "Check original";
  go.disabled = !!pending || (camera && !photos.length);
  go.setAttribute("aria-busy", String(!!pending));
}
function clear() {
  pending?.abort();
  pending = null;
  for (const photo of photos) URL.revokeObjectURL(photo.src);
  photos = [];
  previews.replaceChildren();
  results.replaceChildren();
  status.textContent = "";
  controls();
}
function resetComparison() {
  clear();
  visit = null;
  panel.open = false;
  panel.hidden = true;
  method.value = "photos";
}
function showComparison(d, original) {
  if (visit?.id === d.id && visit.version === d.version && !d.archived && !d.image_deleted) return;
  resetComparison();
  if (d.status !== "pending" || d.archived || d.image_deleted || !d.card.image) return;
  visit = {id: d.id, version: d.version, original};
  panel.hidden = false;
  controls();
}
function current(v) {
  return (
    v && visit === v && S.CARD_READY && S.cur?.id === v.id && S.cur.version === v.version && !$("#v-review").hidden
  );
}
panel.addEventListener("toggle", async () => {
  const v = visit;
  if (!panel.open || !current(v)) return;
  let installed = [];
  try {
    installed = (await call("/api/reading-languages")).languages;
  } catch {}
  if (!current(v)) return;
  const missing = [];
  for (const [code, label] of [
    ["jpn", "Japanese"],
    ["kor", "Korean"],
  ]) {
    const option = method.querySelector('[value="' + code + '"]');
    option.disabled = !installed.includes(code);
    if (option.disabled) missing.push(label);
  }
  const note = $("#comparePacks");
  note.hidden = !missing.length;
  note.textContent = "Optional language data needed for " + missing.join(" and ") + ".";
});
// These controls are not contact fields. Typing here should never create a draft.
panel.addEventListener("input", e => e.stopPropagation());
method.onchange = clear;
$("#compareClear").onclick = clear;
window.addEventListener("pagehide", resetComparison);
function drawPhotos() {
  previews.replaceChildren();
  results.replaceChildren();
  status.textContent = "";
  photos.forEach((photo, i) => {
    const row = element("div"),
      img = element("img");
    img.alt = "Front photo " + (i + 2);
    img.onerror = () => {
      img.hidden = true;
    };
    img.src = photo.src;
    const b = button("Remove", () => {
      URL.revokeObjectURL(photo.src);
      photos.splice(i, 1);
      drawPhotos();
    });
    b.setAttribute("aria-label", "Remove photo " + (i + 2));
    const zoom = button("Photo " + (i + 2), () => {
      const large = row.classList.toggle("expanded");
      zoom.setAttribute("aria-expanded", String(large));
    });
    zoom.className = "link";
    zoom.setAttribute("aria-expanded", "false");
    zoom.setAttribute("aria-label", "Enlarge photo " + (i + 2));
    img.onclick = () => zoom.click();
    row.append(img, zoom, b);
    previews.append(row);
  });
  controls();
}
function choose(id, inputId) {
  const file = $(inputId);
  $(id).onclick = () => file.click();
  file.onchange = () => {
    const chosen = Array.from(file.files);
    file.value = "";
    if (!chosen.length || !current(visit) || pending) return;
    if (chosen.length + photos.length > 2) {
      status.textContent = "Choose up to two more views.";
      return;
    }
    if (chosen.reduce((n, f) => n + f.size, 0) + photos.reduce((n, p) => n + p.file.size, 0) > 25 * 1024 * 1024) {
      status.textContent = "Choose smaller photos, up to 25 MB combined.";
      return;
    }
    for (const f of chosen) photos.push({file: f, src: URL.createObjectURL(f)});
    drawPhotos();
  };
}
choose("#compareTake", "#compareCamera");
choose("#compareChoose", "#compareFiles");

function show(v, answer) {
  const matching = (answer.agreed || []).map(k => LABEL[k]).filter(Boolean);
  let shown = 0;
  for (const item of answer.suggestions) {
    const k = item.field,
      label = LABEL[k],
      input = document.getElementById(k === "department" ? "x_department" : k);
    if (!label || !input || !$("#fields").contains(input)) continue;
    const value = k === "phones" ? item.value.type + ": " + item.value.number : item.value;
    const fresh = () =>
      current(v) &&
      !S.SAVING &&
      input.value === v.original[input.id] &&
      (!["first_name", "last_name"].includes(k) || !$("#no_person").checked);
    if (!fresh() || !value || input.value === value) continue;
    const row = element("div"),
      use = button("Use " + label.toLowerCase(), () => {
        if (!fresh()) {
          status.textContent = "The form changed. Your edits were kept.";
          return;
        }
        input.value = value;
        input.dispatchEvent(new Event("input", {bubbles: true}));
        input.focus();
        status.textContent = label + " updated in the form. Check it and save to keep it.";
      });
    row.dataset.reading = input.id;
    const source = item.photos
      ? item.photos.length === 2
        ? "Photos 2 and 3 agree"
        : "Photo " +
          item.photos[0] +
          (answer.agreed?.includes(k)
            ? " only. The other photo supports the current value."
            : " only. Check the original before using this reading.")
      : item.reason || item.source;
    row.append(
      element("strong", label),
      element("small", "Current · " + (input.value || "Blank")),
      element("span", value),
      element("small", source),
    );
    results.append(row);
    if (item.box?.length === 4) appendCrop(row, $("#rImg"), item.box, label + " on the original card");
    for (const crop of item.crops || []) {
      const img = previews.querySelectorAll("img")[crop.photo - 2];
      if (img && !img.hidden) appendCrop(row, img, crop.box, label + " on photo " + crop.photo);
    }
    row.append(use);
    shown++;
  }
  const msg = shown
    ? "Check each suggestion against the photos. Choose only the ones you want to use."
    : "No new choices for the unchanged fields. Check the card before approving.";
  status.textContent = msg + (matching.length ? " A matching view was found for " + matching.join(", ") + "." : "");
}
$("#fields").addEventListener("input", e => {
  for (const row of Array.from(results.children)) {
    if (row.dataset.reading === e.target.id || e.target.id === "no_person") row.remove();
  }
});
go.onclick = async () => {
  const v = visit;
  if (!current(v) || pending || S.SAVING) return;
  const controller = new AbortController();
  pending = controller;
  const body = new FormData();
  body.set("mode", method.value);
  body.set("version", v.version);
  for (const photo of photos) body.append("images", photo.file);
  results.replaceChildren();
  status.textContent = "Checking the reading locally…";
  controls();
  try {
    const r = await call("/api/cards/" + v.id + "/compare", {method: "POST", body, signal: controller.signal});
    if (pending === controller && current(v) && v.version === r.version) show(v, r);
  } catch (e) {
    if (pending === controller && current(v)) status.textContent = e.message;
  } finally {
    if (pending === controller) {
      pending = null;
      controls();
    }
  }
};

function appendCrop(panel, image, box, description) {
  const crop = document.createElement("canvas");
  crop.setAttribute("aria-label", description);
  crop.setAttribute("role", "img");
  crop.hidden = true;
  panel.append(crop);
  const draw = () => {
    if (!crop.isConnected || !image.naturalWidth || !image.naturalHeight) return;
    const [x, y, w, h] = box;
    const width = w * image.naturalWidth,
      height = h * image.naturalHeight;
    if (!(width > 0 && height > 0)) return;
    crop.width = Math.min(1000, Math.max(1, Math.round(width)));
    crop.height = Math.min(200, Math.max(1, Math.round((height * crop.width) / width)));
    crop
      .getContext("2d")
      .drawImage(image, x * image.naturalWidth, y * image.naturalHeight, width, height, 0, 0, crop.width, crop.height);
    crop.hidden = false;
  };
  if (image.complete) draw();
  else image.addEventListener("load", draw, {once: true});
}

export {appendCrop, resetComparison, showComparison};
