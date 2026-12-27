// Admin review summaries. No card records or images are downloaded here.
import {$, esc, LABEL, plural} from "../core/dom.js";
import {call} from "../core/api.js";
import "./readingReport.js";

const scope = $("#qualityScope"),
  batch = $("#qualityBatch"),
  status = $("#qualityStatus"),
  totals = $("#qualityTotals"),
  report = $("#qualityReport"),
  contacts = $("#qualityContacts"),
  minutes = $("#qualityMinutes"),
  result = $("#qualityResult");

function calculate() {
  const n = contacts.valueAsNumber,
    m = minutes.valueAsNumber;
  if (!contacts.value || !minutes.value) result.textContent = "";
  else if (!Number.isSafeInteger(n) || n < 0 || !(m > 0) || !Number.isFinite((60 * n) / m))
    result.textContent = "Use a whole number of contacts and a time above zero.";
  else result.textContent = ((60 * n) / m).toFixed(1) + " verified contacts per staff-hour";
}
contacts.oninput = minutes.oninput = calculate;

const stat = (n, label) => `<div><dt>${esc(label)}</dt><dd>${esc(n)}</dd></div>`;
const duration = ms => (ms < 100 ? "<0.1 s" : (ms / 1000).toFixed(1) + " s");

function render(d) {
  const count = d.pending + d.approved + d.rejected;
  status.textContent = count ? "" : "No cards in this selection.";
  if (!count) return;
  totals.innerHTML = `<dl class="quality-stats">${stat(count, "Cards")}${stat(d.pending, "Pending")}${stat(d.approved, "Approved")}${stat(d.rejected, "Rejected")}</dl>`;
  if (!d.approved) {
    status.textContent = "Review details appear once a card is approved.";
    return;
  }
  const rows = Object.entries(d.fields)
    .sort((a, b) => b[1] - a[1])
    .map(
      ([field, n]) =>
        `<li><span>${esc(LABEL[field])}</span><meter aria-hidden="true" min="0" max="${esc(d.approved)}" value="${esc(n)}"></meter><strong>${esc(n)}</strong></li>`,
    )
    .join("");
  const unknown = d.approved - d.individual - d.bulk;
  report.innerHTML = `<div class="panel">
    <h3>Edits by field</h3>
    <p><strong>${esc(d.edited)} of ${esc(d.approved)}</strong> approved cards had a recorded edit to a field below.</p>
    <ul class="quality-bars">${rows}</ul>
    <p class="small">Each card counts once per field. Edits include accepted suggestions and changes later undone.</p>
  </div>
  <div class="panel">
    <h3>Approval visits</h3>
    <p>${esc(plural(d.individual, "individual approval"))} · ${esc(d.bulk)} in bulk${unknown ? " · " + esc(unknown) + " unrecorded" : ""}</p>
    ${
      d.timed
        ? `<dl class="quality-stats">${stat(duration(d.median_ms), "Median")}${stat(duration(d.p95_ms), "95th percentile")}</dl>
      <p>Based on ${esc(plural(d.timed, "timed card"))}.</p>`
        : "<p>No timed individual approvals yet.</p>"
    }
    <p class="small">Only time with the final individual approval page visible counts. Earlier visits, background tabs and bulk approvals are excluded.</p>
    ${d.bulk ? `<p><strong>${esc(d.bulk_checked)} of ${esc(d.bulk)}</strong> bulk approvals had a Check recorded at approval. Verify flagged details before importing.</p>` : ""}
  </div>`;
  report.hidden = false;
}

let sequence = 0;
async function loadQuality(refresh = true) {
  const request = ++sequence,
    archived = scope.value;
  status.textContent = "Loading review totals…";
  report.hidden = true;
  report.replaceChildren();
  totals.replaceChildren();
  batch.disabled = refresh;
  try {
    if (refresh) {
      const list = await call("/api/admin/quality/batches?archived=" + archived);
      if (request !== sequence) return;
      const chosen = batch.value;
      batch.replaceChildren(new Option(archived === "1" ? "All archived batches" : "All active batches", ""));
      const labels = new Map();
      for (const b of list) labels.set(b.batch_label, (labels.get(b.batch_label) || 0) + 1);
      for (const b of list) {
        const label =
          b.batch === "__none__"
            ? "Earlier cards (no batch)"
            : b.batch_label && labels.get(b.batch_label) > 1
              ? b.batch_label + " · " + b.batch
              : b.batch_label || b.batch;
        batch.add(new Option(label, b.batch));
      }
      if (Array.from(batch.options).some(o => o.value === chosen)) batch.value = chosen;
      else clearInputs();
      batch.disabled = false;
    }
    const query = new URLSearchParams({batch: batch.value, archived});
    const data = await call("/api/admin/quality?" + query);
    if (request !== sequence) return;
    render(data);
  } catch {
    if (request !== sequence) return;
    if (batch.disabled && !batch.value) batch.replaceChildren(new Option("Batches unavailable", ""));
    status.textContent = "Couldn't load the review totals. Press Refresh to try again.";
  }
}
function clearInputs() {
  contacts.value = minutes.value = result.textContent = "";
}
scope.onchange = () => {
  batch.replaceChildren(new Option("Loading batches…", ""));
  clearInputs();
  loadQuality();
};
batch.onchange = () => {
  clearInputs();
  loadQuality(false);
};
$("#qualityRefresh").onclick = () => loadQuality();
export {loadQuality};
