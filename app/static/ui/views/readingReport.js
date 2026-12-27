// Read only the aggregate counts emitted by bench/score_my_cards.py. Do not upload or store the file.
import {$, esc, plural} from "../core/dom.js";

const file = $("#scoreFile"),
  status = $("#scoreStatus"),
  view = $("#scoreView"),
  clear = $("#scoreClear");
let request = 0;

// Never use labels, paths or free text from a selected file.
function count(n, maximum = Number.MAX_SAFE_INTEGER) {
  if (!Number.isSafeInteger(n) || n < 0 || n > maximum) throw new Error("Invalid count");
  return n;
}

function display(d) {
  if (d.schema !== "gac-reading-v1" || !["plan-ai", "compare-ai"].includes(d.mode)) throw new Error("Unknown report");
  const scored = count(d.scored),
    printed = count(d.printed, scored * 9),
    plan = d.plan,
    excluded = d.excluded,
    paired = d.mode === "compare-ai";
  if (count(plan.calls) + count(plan.avoided) !== scored) throw new Error("Incomplete plan");
  const skipped = count(plan.avoided),
    missed = count(plan.incorrect_contacts_skipped, skipped),
    errors = count(plan.unmarked_skipped, count(d.ocr.unmarked)),
    partial = count(excluded.missing) + count(excluded.read_failed) + count(excluded.ai_failed);
  const exclusions = `QR ${count(excluded.qr)} · Missing photo ${excluded.missing} · Scan failed ${excluded.read_failed} · AI failed ${excluded.ai_failed} · Other exclusions ${count(excluded.other)}`;
  function row(label, data) {
    const right = count(data.right, printed),
      contact = count(data.contact, scored);
    return `<tr><th scope="row">${esc(label)}</th><td>${esc(right)} / ${esc(printed)}</td><td>${esc(contact)} / ${esc(scored)}</td>
      <td>${esc(count(data.whole, contact))} / ${esc(scored)}</td><td>${esc(count(data.unmarked, scored * 9))}</td><td>${esc(count(data.checked_right, right))}</td></tr>`;
  }
  let rows = row("Scanner", d.ocr);
  if (paired) rows += row("With local AI", d.ai) + row("Selective AI (simulated)", d.selective);
  status.textContent = `${partial ? "Partial results. " : ""}${plural(scored, "card")} scored. ${exclusions}.`;
  if (!scored) return;
  view.innerHTML = `<div class="tablewrap" role="region" tabindex="0" aria-label="Reading scores">
    <table><thead><tr><th scope="col">Method</th><th scope="col">Printed fields correct</th>
    <th scope="col">Contacts correct</th><th scope="col">Whole cards correct</th>
    <th scope="col">Errors without a Check</th><th scope="col">Correct with a Check</th></tr></thead>
    <tbody>${rows}</tbody></table></div>
    <p class="small">A contact match requires the name, email and phone details to agree. Errors without a Check count wrong or extra values. Missing values lower accuracy separately.</p>
    <p><strong>Selective AI would skip ${esc(skipped)} of ${esc(scored)} calls.</strong> ${skipped ? `Among skipped cards, ${esc(missed)} had incorrect contact details and ${esc(plural(errors, "wrong or extra value"))} had no warning.` : ""}</p>
    <p class="small">${paired ? "The simulation reuses the local helper’s answers on selected cards." : "The plan uses the scanner alone. It cannot predict which errors the helper would fix."} This report does not change scanner settings.</p>`;
}

function clearReport() {
  request++;
  file.value = "";
  view.replaceChildren();
  status.textContent = "";
  clear.hidden = true;
}

clear.onclick = () => {
  clearReport();
  file.focus();
};
file.onchange = async () => {
  const selected = file.files[0];
  if (!selected) return;
  clearReport();
  const ticket = request;
  try {
    if (selected.size > 32768) throw new Error("Not a score summary");
    const bytes = new Uint8Array(await selected.arrayBuffer());
    if (ticket !== request) return;
    // Windows PowerShell can redirect the command's output as UTF-16.
    const encoding = bytes[0] === 255 && bytes[1] === 254 ? "utf-16le" : "utf-8";
    display(JSON.parse(new TextDecoder(encoding).decode(bytes)));
    clear.hidden = false;
  } catch {
    if (ticket === request)
      status.textContent =
        "Choose a valid JSON report from score_my_cards.py with --plan-ai or --compare-ai and --json.";
  }
};
