// Export page: checks, sign-off, downloads (and what was really saved), export history.
import {S} from "../core/state.js";
import {$, $$, SS, esc, plural, when} from "../core/dom.js";
import {call, fetchOk, post} from "../core/api.js";
import {toast} from "../ui/toast.js";
import {ask} from "../ui/dialog.js";
import {refreshCounts} from "../header.js";
const HK = {xlsx: "Excel", csv: "CSV", vcf: "vCard"}; // v0.3.2: short export history rows

/* ---------- export ---------- */
async function exportInfo() {
  const st = $("#exStatus").value,
    eb = $("#exBatch").value,
    kind = $("input[name=exKind]:checked").value,
    isX = kind === "xlsx";
  $("#exFormat").textContent = KIND[kind];
  $("#exPreview").disabled = true;
  $("#exPreview").hidden = $("#exContents").hidden = $("#exDryrun").hidden = !isX;
  $("#exSources").hidden = true;
  $("#exMarks").textContent = $("#demoBanner")
    ? "Demo exports are previews only."
    : isX
      ? "Export marks these cards as exported. Preview doesn't. Nothing is sent to MC Trade."
      : "This download does not count as an MC Trade export.";
  $("#exInfo").textContent = "Checking…";
  // v0.4.4 #6 (reviewer: another batch's "2 ready" / "0 cards ready" for 2-3 s): a newer check wins; until then, "Loading…"
  const seq = (exportInfo.seq = (exportInfo.seq || 0) + 1);
  // v0.4.5 (reviewer e, item 10): one "Loading…" only, and Export can't be pressed until the count is known
  if ($("#exBig")) {
    $("#exBig").textContent = "";
    $("#exBigT").textContent = "Loading…";
  }
  $$(".tile").forEach(t => (t.disabled = true));
  try {
    if (!exportInfo.busyList) {
      // refreshed every time (manager L-new3: a new batch showed only after a reload)
      exportInfo.busyList = true;
      let bs;
      try {
        bs = await call("/api/batches");
        exportInfo.list = bs;
      } finally {
        exportInfo.busyList = false;
      }
      let keepB = exportInfo.picked ? $("#exBatch").value : ""; // round 22: a fresh visit picks the default below (never a stale empty batch)   // the person may have picked a batch while the list was loading (r15int: "All batches" = "" is a real pick too)
      // round 7 (part-timer r1): your own batches first, and the default is your most recent batch, not "All batches"
      const cnt = b => {
        if (st === "approved_new") return `${b.ready ?? b.n} ready to export`;
        if (st === "approved") return `${b.approved ?? b.n} approved`;
        return `${plural(b.n, "card")}`;
      };
      // v0.4.6 #7: two batches with the same name are told apart ("Monday (2)"), oldest first
      const dn = {},
        seenN = {};
      [...bs]
        .sort((a, b) => (a.started || 0) - (b.started || 0))
        .forEach(b => {
          const l = b.batch_label || b.batch;
          seenN[l] = (seenN[l] || 0) + 1;
          dn[b.batch] = seenN[l] > 1 ? `${l} (${seenN[l]})` : l;
        });
      const opt = b =>
        `<option value="${esc(b.batch)}">${esc(dn[b.batch] || b.batch_label || b.batch)} · ${cnt(b)}</option>`;
      // v0.4.2 #1: a reviewer can export only their own batches (the server refuses the rest); admins see everyone's
      const adm = S.ME && S.ME.role === "admin",
        others = adm ? bs.filter(b => !b.mine) : [];
      const rdy = b => {
          if (st === "approved_new") return (b.ready ?? b.n) > 0;
          if (st === "approved") return (b.approved ?? b.n) > 0;
          return b.n > 0;
        },
        old0 = b => (b.started || 0) < Date.now() / 1000 - 14 * 86400;
      // v0.4.6 #7: batches with nothing to export are left out (a reviewer's always, an admin's old ones), except the one in use
      // v0.4.9 #10 (coordinator: ~15 old batches under "All approved"): a reviewer sees recent batches (3 days) or ones with something ready
      const recent_ = b =>
        adm || st !== "approved" || (b.started || 0) >= Date.now() / 1000 - 3 * 86400 || (b.ready || 0) > 0;
      const mine = bs
        .filter(b => (adm ? b.mine : b.own))
        .filter(
          b =>
            (rdy(b) && recent_(b)) ||
            b.batch === exportInfo.last ||
            ($("#exShowAll") && $("#exShowAll").checked) ||
            (adm && !old0(b)),
        );
      // round 8 (part-timer r2): your batches first; other people's only with "Show other people's batches too"
      const showAll = ($("#exShowAll") && $("#exShowAll").checked) || exportInfo.more;
      if (SS.exportFrom) {
        const fb_ = bs.find(b => b.batch === SS.exportFrom);
        if (fb_ && fb_.mine && rdy(fb_) && !exportInfo.picked) keepB = SS.exportFrom;
        delete SS.exportFrom;
      } // round 23: only your own   // round 22 (newcomer r21 HIGH): only when it has cards ready   // round 21 (newcomer r20 HIGH): the batch you came from / just finished
      // round 23 (mctrade-admin/reviewer r22 M2): the default is YOUR OWN newest batch from TODAY, or nothing ("Choose a batch");
      // never another tester's or an old batch. The list shows only that batch plus "More batches…" until More is chosen.
      if (!exportInfo.picked && !keepB) {
        const nw = (a, b) => (b.started || 0) - (a.started || 0),
          d0 = new Date();
        d0.setHours(0, 0, 0, 0);
        const today = mine.filter(b => b.own && (b.started || 0) >= d0 / 1000).sort(nw);
        // v0.4.1 #7 (mctrade-admin M1): the CURRENT batch (the one on the Scan page), else your own batch from today, else "Choose a batch…"
        const curB =
          S.B &&
          S.B.t0 &&
          new Date(S.B.t0 * 1000).toDateString() === new Date().toDateString() &&
          bs.find(b => b.batch === S.B.id && (b.own || S.ME.role === "admin")); // v0.4.2 #5: today's only
        const def = curB || today[0];
        keepB = def ? def.batch : "__choose__";
      }
      const cur_ = bs.find(b => b.batch === keepB);
      $("#exBatch").innerHTML =
        (keepB === "__choose__" ? `<option value="__choose__">Choose a batch…</option>` : "") +
        (showAll
          ? (mine.length ? `<optgroup label="Your batches">${mine.map(opt).join("")}</optgroup>` : "") +
            (others.length ? `<optgroup label="Other people's batches">${others.map(opt).join("")}</optgroup>` : "") +
            (adm ? `<option value="">All batches (everyone's)</option>` : "")
          : // v0.4.5 (reviewer d): your own batches are listed straight away; "More batches…" is only for other people's (admins)
            [...mine]
              .sort((a, b) => (b.started || 0) - (a.started || 0))
              .map(opt)
              .join("") +
            (cur_ && !mine.includes(cur_) && adm ? opt(cur_) : "") +
            (keepB === "" && adm ? `<option value="">All batches (everyone's)</option>` : "") +
            (adm && others.length ? `<option value="__more__">More batches…</option>` : ""));
      if ($("#exShowAll")) {
        $("#exShowAll").nextElementSibling.textContent = adm ? " Show all batches" : " Show all my batches";
      }
      $("#exBatch").value = [...$("#exBatch").options].some(o => o.value === keepB)
        ? keepB
        : ($("#exBatch").options[0] || {}).value || "";
      filterExBatch();
    }
    if ($("#exBatch").value !== "__more__") exportInfo.last = $("#exBatch").value;
    if ($("#exBatch").value === "__choose__") {
      // nothing chosen: nothing to export, no check
      $("#exInfo").textContent = "Choose a batch.";
      if ($("#exBig")) {
        $("#exBig").textContent = "–";
        $("#exBigT").textContent = "Choose a batch";
      }
      $("#exDup").hidden = true;
      $$(".tile").forEach(t => (t.disabled = true));
      loadExportHistory();
      return {count: 0};
    }
    if ($("#exBatch").value !== eb) {
      if (!exportInfo.depth) {
        exportInfo.depth = 1;
        try {
          return await exportInfo();
        } finally {
          exportInfo.depth = 0;
        }
      }
    } // selection changed meanwhile: check the batch actually shown
    const r = await call(`/api/export/check?status=${st}&batch=${encodeURIComponent(eb)}`);
    if (seq !== exportInfo.seq || $("#exBatch").value !== eb || $("#exStatus").value !== st) return r; // stale answer: a newer check is on its way
    {
      const o_ = $("#exBatch").selectedOptions[0]; // v0.4.3 #4 (reviewer: "0 ready" in the list next to "2 cards ready"): the check is the one count
      if (o_ && eb && st === "approved_new" && typeof r.count === "number")
        o_.textContent = o_.textContent.replace(
          /· \d+ ready to export$/,
          `· ${typeof r.rows === "number" ? r.rows : r.count} ready to export`,
        );
    } // v0.4.9 #1: rows, the same number as the page
    const bo_ = (exportInfo.list || []).find(b => b.batch === eb),
      notMine = eb === "" || (bo_ && !bo_.own); // v0.4.1 #7: say whose batch it is, on the page
    // v0.4.2 #6 (reviewer: only a small chip): a full warning line, not a chip
    $("#exOwner")?.remove();
    if (notMine && r.count)
      $("#exInfo").insertAdjacentHTML(
        "beforebegin",
        `<p class="alert bad" id="exOwner" role="status"><b>${eb === "" ? "All batches: this includes other people's cards." : `Not your batch: ${esc(bo_.owner || "someone else")} scanned it.`}</b> You will be asked before export.</p>`,
      );
    $("#exPreview").disabled = !r.count || r.xlsx_only;
    if (isX && r.ready?.sources) {
      $("#exSources").textContent = r.ready.sources;
      $("#exSources").hidden = false;
    }
    // v0.4.9 #1 (data-manager): one plain line saying why nothing (or not everything) goes in the file, and what to do
    $("#exInfo").innerHTML =
      (r.why && (isX || !r.xlsx_only) ? `<span id="exWhy">${esc(r.why)}</span> ` : "") +
      (r.flagged && r.flagged.length
        ? `<span class="flag bad">To check: ${r.flagged.length} (${r.flagged
            .slice(0, 5)
            .map(cardLink)
            .join(", ")}${r.flagged.length > 5 ? " …" : ""}).</span>`
        : "") + // v0.4.1 #4: same count as the preview and the sheet
      // the line above only counts them; with no row to export there is no Save dialog that could name them
      ((r.decide || []).length
        ? ` <span id="exDecide">To decide: ${r.decide.slice(0, 5).map(cardLink).join(", ")}${r.decide.length > 5 ? " …" : ""}.</span>`
        : "");

    $("#exDup").hidden = !r.duplicates.length;
    // round 7: no button per pair (part-timer/newcomer: a flood of buttons that write onto other people's cards). The pairs are
    // a review list of links; open a card to decide. Only an admin gets "mark all", behind a confirm that lists the pairs.
    const pairsAll = r.duplicates.flatMap(p => p.with.filter(w => !(p.strong || []).includes(w)).map(w => [p.id, w]));
    $("#exDup").innerHTML = r.duplicates.length
      ? `<b>Export is blocked: some cards look like the same person.</b> ${eb ? "Open each card to merge, or mark them as different people there." : "<b>Tip:</b> choose your own batch; other people's look-alikes don't block it."}` +
        (!eb && r.ok_batches && r.ok_batches.length
          ? `<p>These batches can be exported now: ${r.ok_batches.map(b => `<a href="#" data-xbatch="${esc(b.batch)}">${esc(b.label)}</a> (${b.count})`).join(", ")}</p>`
          : "") +
        `<details${eb ? " open" : ""}><summary>Review list: ${plural(r.duplicates.length, "card")} with look-alikes</summary><ul>${r.duplicates.map(p => `<li><a href="#review/${p.id}">Card #${p.id}</a>${p.batch ? ` <span class="sub">(${esc(p.batch)})</span>` : ""} may duplicate ${p.with.map(w => cardLink(w) + ((p.strong || []).includes(w) ? ` <span class="sub">(duplicate scan: merge or reject one)</span>` : "")).join(", ")}</li>`).join("")}</ul></details>`
      : "";
    const pairs = S.ME.role === "admin" ? pairsAll : [];
    if (pairs.length > 1) {
      $("#exDup").insertAdjacentHTML(
        "beforeend",
        `<p class="small">Admin only: <button class="btn small" id="xKeepAll">Mark all ${pairs.length} listed pairs as different people…</button> (check the list first)</p>`,
      );
      $("#xKeepAll").onclick = async () => {
        const r = await ask({
          title: `Mark ${pairs.length} pairs as different people?`,
          html: `<p>This saves a “different person” link on each listed card for the card next to it (${esc(
            pairs
              .slice(0, 12)
              .map(([a, w]) => `#${a}↔#${w}`)
              .join(", "),
          )}${pairs.length > 12 ? "…" : ""}). Duplicate scans aren't included. Undo is available.</p>`,
          buttons: [
            {label: "Mark them all", cls: "primary", value: 1, primary: true},
            {label: "Cancel", value: null},
          ],
        });
        if (!r.value) return;
        let ok = 0,
          bad = 0;
        for (const [a, w] of pairs) {
          try {
            const cv = (await call(`/api/cards/${a}`)).version;
            await post(`/api/cards/${a}`, {keep_apart: [w], card_id: a, version: cv});
            ok++;
          } catch {
            bad++;
          }
        }
        toast(
          `${ok} pair(s) marked as different people` + (bad ? `, ${bad} not changed (open them)` : "") + ".",
          4000,
          ok > 0,
        );
        exportInfo();
      };
    }
    $("#exDup")
      .querySelectorAll("[data-xbatch]")
      .forEach(
        a =>
          (a.onclick = e => {
            e.preventDefault();
            $("#exBatch").value = a.dataset.xbatch;
            exportInfo();
          }),
      );
    // v0.4.8 #1: the big number is the rows really going into the import file (never "1 card ready" over an empty file)
    const xl_ = isX && typeof r.rows === "number" && r.count > 0;
    const none_ = (xl_ && r.rows === 0) || (!r.count && r.sent_before > 0),
      admHeld = none_ && r.held > 0 && S.ME && S.ME.role === "admin";
    $$(".tile").forEach(t => (t.disabled = !r.count || r.duplicates.length > 0 || (none_ && !admHeld)));
    loadExportHistory();
    if ($("#exBig")) {
      const n_ = xl_ ? r.rows : r.count;
      $("#exBig").textContent = n_;
      let t_;
      if (none_) t_ = "Nothing new to import.";
      else if (xl_) t_ = n_ === 1 ? "row ready" : "rows ready";
      else t_ = n_ === 1 ? "card ready" : "cards ready";
      $("#exBigT").textContent = t_;
    }
    return r;
  } catch (e) {
    exportInfo.err = e;
    $("#exInfo").textContent = "Couldn't check: " + e.message;
    if ($("#exBigT") && $("#exBigT").textContent === "Loading…") $("#exBigT").textContent = "Couldn't check";
  }
}
// audit 2026-10: say what was really saved. In the desktop app each file goes through a native Save dialog that can be
// cancelled (desktop.js gacSaveBlob answers {saved} | {cancelled} | {error}); a browser only takes the download over.
async function saveBlob(blob, name) {
  const d = window.gacSaveBlob && window.gacSaveBlob(blob, name);
  if (d) return await d;
  const a = document.createElement("a"),
    u = URL.createObjectURL(blob);
  a.href = u;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(u), 60000);
  return {name, started: true};
}
const lostFiles = outs => outs.filter(o => !o.saved && !o.started);
function savedText(outs) {
  const saved = outs.filter(o => o.saved),
    started = outs.filter(o => o.started),
    missing = lostFiles(outs),
    messages = [];
  if (started.length) messages.push(`Your browser is downloading ${plural(started.length, "file")}.`);
  if (saved.length === 1) messages.push(`Saved ${saved[0].saved}.`);
  if (saved.length > 1) {
    const folders = new Set(saved.map(o => o.saved.replace(/[\\/][^\\/]*$/, "")));
    const location = folders.size === 1 ? "to " + [...folders][0] : "in different folders";
    messages.push(`Saved ${plural(saved.length, "file")} ${location}.`);
  }
  if (missing.length) {
    const reasons = missing.map(o => `${o.name} (${o.cancelled ? "cancelled" : o.error || "failed"})`);
    messages.push(`Not saved: ${reasons.join(", ")}.`);
  }
  return messages.join(" ");
}
async function dl(url) {
  // fetch + save, so several files can be downloaded from one click
  const r = await fetchOk(url);
  const nm = (r.headers.get("Content-Disposition") || "").match(/filename="?([^"]+)"?/)?.[1] || "file";
  return {r, out: await saveBlob(await r.blob(), decodeURIComponent(nm))};
}
$("#exPreview").onclick = async () => {
  // round 20 (coordinator r19): Preview shows the files ON SCREEN only; downloading the PREVIEW- copies is a separate button
  const q = `/api/export/xlsx?preview=1&status=${encodeURIComponent($("#exStatus").value)}&batch=${encodeURIComponent($("#exBatch").value)}`;
  try {
    const v = await call(q + "&view=1"),
      cell = x => `<td>${esc(x ?? "")}</td>`;
    if (!v || !v.rows) {
      toast("No preview available.", 4000);
      return;
    }
    // v0.4.9 #10: columns empty in every row are left out, so the table fits without sideways scrolling
    const tbl = (h0, rows0) => {
      const keep = h0.map((_, i) => !rows0.length || rows0.some(r_ => String(r_[i] ?? "").trim() !== ""));
      const h = h0.filter((_, i) => keep[i]),
        rows = rows0.map(r_ => r_.filter((_, i) => keep[i]));
      return tbl0(h, rows);
    };
    const tbl0 = (h, rows) =>
      `<div style="overflow-y:auto;overflow-x:hidden;max-height:40vh"><table class="aidiff pv"><thead><tr>${h.map(x => `<th scope="col">${esc(x)}</th>`).join("")}</tr></thead><tbody>${rows.map(r_ => `<tr>${r_.map(cell).join("")}</tr>`).join("") || `<tr><td colspan="${h.length}">none</td></tr>`}</tbody></table></div>`;
    const rn = v.row_notes || []; // v0.4.2 #3: an MC Trade look-alike is marked, not shown as a plain new profile
    const a = await ask({
      title: "Preview of the MC Trade files",
      html:
        `<p class="small">Nothing is downloaded or marked as exported.</p><p>${esc(v.source_text)}</p>` +
        // v0.4.3 #4: possible MC Trade matches get their own "Needs review" list, as in the dry run and the CSV Check column
        // v0.4.4 #3: the same 'To check' list (and number) as the page, the Save dialog and the READ-ME
        ((v.to_check_ids || []).length
          ? `<p><b>To check (${v.to_check_ids.length})</b></p><ul>${v.to_check_ids.map(i => `<li><a href="#review/${esc(i)}" aria-label="Open card #${esc(i)}">#${esc(i)}</a>${(v.mc_possible || {})[i] ? ": " + esc((v.mc_possible || {})[i]) : ""}</li>`).join("")}</ul>`
          : "") +
        `<p><b>New profiles (${plural(v.rows.length, "row")})</b></p>` +
        tbl(
          ["Check", "Card", ...v.headers],
          v.rows.map((r_, i) => [rn[i] || "", v.row_ids ? "#" + v.row_ids[i] : "", ...r_]),
        ) +
        (v.updates.length ? `<p><b>UPDATES file (${v.updates.length})</b></p>` + tbl(v.headers, v.updates) : "") +
        `<p><b>Left out (${v.left.length})</b></p>` +
        tbl(
          ["Card", "Why"],
          v.left.map(x => ["#" + x[0], x[1]]),
        ) +
        ((v.warnings || []).length
          ? `<details class="more"><summary>In the file, with a warning (${v.warnings.length})</summary><ul>${v.warnings.map(w => `<li>${esc(w)}</li>`).join("")}</ul></details>`
          : ""),
      wide: true,
      buttons: [
        {label: "Close", cls: "primary", value: null, primary: true},
        {label: "Download preview files (not for import)", value: "dl"},
      ],
    });
    if (a.value !== "dl") return;
    const {r, out} = await dl(q),
      comp = (r.headers.get("X-Companions") || "").split(",").filter(Boolean),
      outs = [out];
    for (const c of comp) outs.push((await dl(q + "&companion=" + c)).out);
    toast(savedText(outs) + " These are PREVIEW files, not for import.", lostFiles(outs).length ? 8000 : 5000);
  } catch (e) {
    toast("Preview not made: " + e.message, 5000);
  }
};
$("#exDryrun").onclick = () => {
  window.open(
    `/api/export/dryrun?status=${encodeURIComponent($("#exStatus").value)}&batch=${encodeURIComponent($("#exBatch").value)}`,
    "_blank",
    "noopener",
  );
};
$$('#exShowAll, #exStatus, input[name="exKind"]').forEach(x => {
  x.onchange = () => {
    $("#exDone").hidden = true;
    exportInfo();
  };
});
$("#exBatch").onchange = () => {
  if ($("#exDone").dataset.batch !== $("#exBatch").value) $("#exDone").hidden = true; // round 23 (newcomer r22): no stale success box for another batch
  if ($("#exBatch").value === "__more__") {
    if ($("#exShowAll")) $("#exShowAll").checked = true;
    exportInfo.more = true;
    $("#exBatch").value = exportInfo.last ?? "";
    exportInfo.picked = true;
    exportInfo();
    return;
  }
  exportInfo.picked = true;
  exportInfo();
};
function filterExBatch() {
  const t = ($("#exBatchQ")?.value || "").toLowerCase().trim();
  [...$("#exBatch").options].forEach(o => {
    o.hidden = !!t && o.value !== "" && !o.textContent.toLowerCase().includes(t);
  });
}
$("#exBatchQ") && ($("#exBatchQ").oninput = filterExBatch);
let exHistShow = 10;
$("#exHistMoreBtn").onclick = () => {
  exHistShow += 10;
  loadExportHistory();
};
$("#exHistAllBtn").onclick = () => {
  exHistShow = Infinity;
  loadExportHistory();
};
async function loadExportHistory() {
  const every = await call("/api/exports"),
    everyone = S.ME && S.ME.role === "admin" && $("#exHistEveryone") && $("#exHistEveryone").checked; // part-timer r3: yours by default
  const all = everyone ? every : every.filter(x => x.own),
    h = all.slice(0, exHistShow);
  loadExportHistory.newest = Math.max(0, ...every.filter(x => x.own).map(x => x.id)); // tileExport: was my file made?
  $("#exHistMore").hidden = all.length <= h.length;
  $("#exHistCount").textContent = `${h.length} of ${all.length} shown` + (everyone ? " (everyone's)" : "");
  $("#exHist").innerHTML =
    h
      .map(
        x => `<tr><td>${esc(when(x.ts))}</td><td>${esc(x.initials)}</td><td>${esc(HK[x.kind] || x.kind.toUpperCase())}${x.batch_label ? `<div class="sub">${esc(x.batch_label)}</div>` : ""}</td><td>${x.count}</td>
    <td>${x.available ? `<a href="/api/exports/${x.id}/download" title="${esc(x.filename)}">Download</a>` + (x.companions || []).map(c => ` · <a href="/api/exports/${x.id}/companion/${c}">${compLabel(c)}</a>`).join("") : `<span title="${esc(x.filename)}">File</span> <span class="sub">(${x.mine ? "copy deleted" : "only " + esc(x.initials) + " or an admin can download it"})</span>`}</td></tr>`,
      )
      .join("") || `<tr><td colspan="5">No exports yet.</td></tr>`;
}
function cardLink(id) {
  return `<a href="#review/${id}" aria-label="Open card #${id}">#${id}</a>`;
}
function compLabel(c) {
  switch (c) {
    case "readme.txt":
      return "READ-ME";
    case "updates.xlsx":
      return "Updates";
    case "summary.xlsx":
      return "Summary";
    default:
      return "Extra details";
  }
}
$("#exHistEveryone") && ($("#exHistEveryone").onchange = () => loadExportHistory());
const KIND = {xlsx: "MC Trade import (Excel)", csv: "Spreadsheet (CSV)", vcf: "Contacts (vCard)"};
$$(".tile").forEach(
  t =>
    (t.onclick = async () => {
      // round 14 (parttimer r6): busy at once, one click only, checks in parallel
      if (t.getAttribute("aria-busy") === "true") return;
      t.setAttribute("aria-busy", "true");
      const lbl0 = t.style.cursor;
      t.style.cursor = "progress";
      // Keep the preview, confirmation, save and receipt on the same selection, even on a slow connection.
      $("#exOptions").disabled = true;
      toast("Preparing the export…", 1500);
      try {
        await tileExport(t);
      } finally {
        $("#exOptions").disabled = false;
        t.removeAttribute("aria-busy");
        t.style.cursor = lbl0;
      }
    }),
);
let incChg = false; // v0.4.7 #2: cards exported before that an admin puts in again: false, true (all) or a list of card ids
document.addEventListener("change", e => {
  const all = $("#exIncChg"),
    one = $$(".exInc1");
  if (e.target === all) one.forEach(x => (x.checked = all.checked));
  else if (one.includes(e.target)) all.checked = one.every(x => x.checked);
  else return;
  const ids = one.filter(x => x.checked).map(x => +x.value);
  incChg = all.checked || (ids.length ? ids : false);
});
// one tick box per card: sending one corrected card again must not send every other one a second time
function incBoxes(ids) {
  if (!S.ME || S.ME.role !== "admin") return "";
  const all = ids.length > 1 ? "Include all anyway" : "Include anyway";
  return (
    ` <label><input type="checkbox" id="exIncChg"> ${all}</label>` +
    (ids.length > 1
      ? `<details class="more small" id="exIncList"><summary>Choose which</summary>${ids.map(i => `<label class="chk"><input type="checkbox" class="exInc1" value="${esc(i)}"> #${esc(i)}</label>`).join(" ")}</details>`
      : "")
  );
}
// the check decides what the dialog says goes in the file. Without it, "Ready to save" was an empty box whose Save still
// exported and marked the cards, so a failed check stops here.
async function checkFailed(t, e) {
  if (e && e.status === 401) return; // on its way to the sign-in page
  const a = await ask({
    title: "The check before export failed",
    html: `<p><b>Nothing was saved.</b> The scanner could not check what goes in the file.</p><p class="small">${esc((e && e.message) || "No answer.")}</p>`,
    buttons: [
      {label: "Cancel", value: null},
      {label: "Try again", cls: "primary", value: 1, primary: true},
    ],
  });
  if (a.value) await tileExport(t);
}
function importSteps(summary, files) {
  if (!summary?.ready?.rows) return "<p>Check the READ-ME for the files to use.</p>";
  const steps = [
    "Before the first full import, have an admin test 2 rows in an approved test environment (one fictional new contact and one fictional member update). Leave out any rows already imported.",
  ];
  if (summary.ready.to_check || summary.left_ids.length || summary.changed_ids.length || summary.repeat_ids.length)
    steps.unshift("Review the notes in the READ-ME.");
  const workbooks = [];
  if (summary.new_rows) workbooks.push(files[0]);
  if (summary.update_rows) workbooks.push(files.find(f => f.key === "updates.xlsx"));
  if (!summary.new_rows) steps.push("Skip the empty new contacts file.");
  for (const file of workbooks) {
    if (!file) return "<p>Check the READ-ME and Export history for the files to use.</p>";
    const action =
      workbooks.length === 1
        ? "Import this one file into MC Trade"
        : file.key === "updates.xlsx"
          ? "Import updates separately"
          : "Import new contacts";
    steps.push(`${action}: <b>${esc(file.saved || file.name)}</b>.`);
  }
  return `<div class="next" id="exNext"><b>Next steps</b><ol class="small">${steps.map(s => `<li>${s}</li>`).join("")}</ol></div>`;
}

// Recover a missing download from the same stored export. Another export would mark cards a second time.
async function saveExportFile(file, response) {
  try {
    const result = response ? await saveBlob(await response.blob(), file.name) : (await dl(file.url)).out;
    return {key: file.key, url: file.url, ...result};
  } catch (e) {
    if (e.status === 401) throw e;
    return {key: file.key, url: file.url, name: file.name, error: e.message};
  }
}

function showExportResult(files, summary, kind, count) {
  const done = $("#exDone"),
    missing = lostFiles(files),
    excel = kind === "xlsx";
  done.className = missing.length ? "alert bad" : "alert ok";
  done.innerHTML =
    (missing.length
      ? "<b>Export created. Some files still need saving.</b>"
      : `<b>✓ ${plural(count, "card")} exported.</b>`) +
    (excel ? " Nothing was sent to MC Trade." : "") +
    (summary
      ? (summary.update_rows
          ? ` (${plural(summary.new_rows, "new contact")}, ${plural(summary.update_rows, "update")})`
          : "") +
        (summary.ready && !missing.length
          ? `<p>${esc(summary.ready.text.replace(/ Test 2 rows first\.$/, ""))}</p>`
          : "") +
        (summary.left_ids.length
          ? ` <span class="flag bad">Left out: ${summary.left_ids.map(cardLink).join(", ")}.</span>`
          : "") +
        (summary.possible.length
          ? ` <span class="flag low">May already be in MC Trade: ${summary.possible.map(cardLink).join(", ")}.</span>`
          : "") +
        `<p class="small">${esc(summary.ready?.sources || "")}</p>`
      : "");
  if (!missing.length) {
    done.insertAdjacentHTML("beforeend", `<p class="small" id="exSaved">${esc(savedText(files))}</p>`);
    if (excel) done.insertAdjacentHTML("beforeend", importSteps(summary, files));
    return;
  }
  done.insertAdjacentHTML(
    "beforeend",
    `<p>${esc(savedText(files))}</p><p>Retry here or download from Export history.</p>`,
  );
  for (const file of missing) {
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "btn small";
    retry.textContent = "Retry " + (file.key ? compLabel(file.key) : KIND[kind]);
    retry.onclick = async () => {
      done.querySelectorAll("button").forEach(b => (b.disabled = true));
      const result = await saveExportFile(file).catch(e => ({...file, cancelled: false, error: e.message}));
      if (!retry.isConnected) return; // a newer export replaced this one
      files[files.indexOf(file)] = result;
      showExportResult(files, summary, kind, count);
      (done.querySelector("button") || done).focus();
    };
    done.append(retry);
  }
}

async function tileExport(t) {
  incChg = false;
  exportInfo.err = null;
  const kind = ($("input[name=exKind]:checked") || {}).value || t.dataset.ex || "xlsx",
    st = $("#exStatus").value;
  const pre =
    kind === "xlsx"
      ? call(`/api/export/xlsx?preview=1&view=1&status=${st}&batch=${encodeURIComponent($("#exBatch").value)}`).catch(
          e => ({__err: e}),
        )
      : null;
  const info = await exportInfo();
  if (!info) return checkFailed(t, exportInfo.err);
  if (!info.count || info.duplicates.length) return;
  {
    const eb_ = $("#exBatch").value,
      bo = (S.BATCHES || []).find(b => b.batch === eb_) || (exportInfo.list || []).find(b => b.batch === eb_); // round 24 (reviewer r23): warn before exporting someone else's batch
    if (eb_ === "" || (bo && !bo.own)) {
      const who_ = bo && bo.owner ? bo.owner : "other people";
      const a_ = await ask({
        title: eb_ === "" ? "Export everyone's cards?" : `Export ${who_}'s batch?`,
        html: `<p class="alert bad">${eb_ === "" ? "All batches includes cards other people scanned." : `<b>${esc(bo.batch_label || bo.batch)}</b> was scanned by <b>${esc(who_)}</b>, not you. They may still be working on it.`}</p>`,
        buttons: [
          {label: "Cancel", cls: "primary", value: null, primary: true, focus: true},
          {label: eb_ === "" ? "Export all" : `Export ${who_}'s batch`, value: 1},
        ],
      });
      if (!a_.value) return;
    }
  }
  let so = "",
    seenV = info.versions || null,
    nUpd = 0;
  const shw = (n, html) =>
    n ? ` <details class="more small" style="display:inline"><summary>Show</summary>${html}</details>` : ""; // round 21: a count + Show, not an id wall   // round 16: what the sign-off was made from; the export is refused if it changed
  // round 7: 'ready to export' sign-off: what goes in which file, and what still needs a decision
  if (kind === "xlsx") {
    try {
      const v = await pre;
      if (v && v.__err) throw v.__err;
      if (v && v.versions) seenV = v.versions;
      nUpd = ((v && v.updates) || []).length;
      if (v && v.rows) {
        const nm = r_ =>
          [r_[v.headers.indexOf("IndFirstName")], r_[v.headers.indexOf("IndLastName")]].filter(Boolean).join(" ");
        so =
          `<div class="alert"><ul><li><b>${info.count}</b> approved card${info.count === 1 ? "" : "s"} checked</li>` +
          `<li><b>${v.rows.length}</b> new contact${v.rows.length === 1 ? "" : "s"}${shw(v.rows.length, esc(v.rows.map(nm).join(", ")))}</li>` +
          (v.updates.length
            ? `<li><b>${v.updates.length}</b> update${v.updates.length === 1 ? "" : "s"} to existing contacts: ${esc(v.updates.map(nm).join(", "))}</li>`
            : "") +
          ((v.update_diff || []).length
            ? `<li><b>What the updates change in MC Trade</b> (an import overwrites non-blank cells and can't be undone):<div style="overflow:auto;max-height:30vh"><table class="aidiff" data-updiff="1"><thead><tr><th>Card</th><th>Profile</th><th>Field</th><th>Now in MC Trade</th><th>After import</th></tr></thead><tbody>${v.update_diff.map(u => u.fields.map(x => `<tr${x.changes ? ' class="chg"' : ""}><td>${cardLink(u.card)}</td><td>${esc(u.profile_id)}</td><td>${esc(x.field)}</td><td>${x.old === null ? "<i>not in the contacts export: check in MC Trade</i>" : esc(x.old)}</td><td>${x.changes || x.changes === null ? "<b>" + esc(x.new) + "</b>" : esc(x.new)}</td></tr>`).join("")).join("")}</tbody></table></div></li>`
            : "") +
          ((v.sample_email_matches || []).length
            ? `<li>${v.sample_email_matches.map(cardLink).join(", ")}: May already be in MC Trade (test list).</li>`
            : "") +
          (() => {
            const dz = v.decisions || {},
              rv = v.left.filter(x => dz[String(x[0])] === "review"),
              HW = /^(Edited after export|Already exported|Business only)/,
              hd = v.left.filter(x => HW.test(x[1] || "")),
              lo = v.left.filter(x => dz[String(x[0])] !== "review" && !HW.test(x[1] || "")); // v0.4.8 #1: the real reason for a held card   // same classification as the export + dry run
            return (
              (rv.length
                ? `<li><b>${rv.length}</b> card${rv.length === 1 ? "" : "s"} to review (in neither file)${shw(rv.length, rv.map(x => `<a href="#review/${x[0]}" title="${esc(x[1])}">#${x[0]}</a>`).join(", "))}</li>`
                : "") +
              [...new Set(hd.map(x => x[1]))]
                .map(w => {
                  const xs = hd.filter(x => x[1] === w);
                  return `<li><b>${xs.length}</b> ${esc(w.replace(/, so it is not in this file\.$/, "").toLowerCase())} (not in this file)${shw(xs.length, xs.map(x => `<a href="#review/${x[0]}">#${x[0]}</a>`).join(", "))}</li>`;
                })
                .join("") +
              (lo.length
                ? `<li><b>${lo.length}</b> card${lo.length === 1 ? "" : "s"} left out (combined with another row, or to fix first)${shw(lo.length, lo.map(x => `<a href="#review/${x[0]}" title="${esc(x[1])}">#${x[0]}</a>`).join(", "))}</li>`
                : "")
            );
          })() +
          (info.pending_count
            ? `<li><b>${info.pending_count}</b> card${info.pending_count === 1 ? "" : "s"} still <b>pending</b>${shw(
                info.pending_count,
                info.pending
                  .slice(0, 30)
                  .map(x => `<a href="#review/${x.id}">#${x.id} ${esc(x.name)}</a>`)
                  .join(", "),
              )}</li>`
            : "") +
          `</ul></div>`;
      }
    } catch (e) {
      return checkFailed(t, e);
    }
  }
  // v0.4 #5: a summary sheet first ("12 new, 1 to check"); the counts come from the server's own export re-check
  let sum = null;
  try {
    sum = await call(`/api/export/summary?status=${st}&batch=${encodeURIComponent($("#exBatch").value)}&kind=${kind}`);
  } catch (e) {
    return checkFailed(t, e);
  }
  const stat = (l, n, w) => `<div class="stat"><span>${l}</span><b${w && n ? ' class="w"' : ""}>${n}</b></div>`;
  const sheet = sum
    ? (kind === "xlsx" ? stat("New contacts", sum.new) + stat("Updates", sum.updated) : stat("Cards", sum.count)) +
      // v0.4.7 #9: not a third group. No number while the MC Trade contacts can't be read (CSV and vCard go on without it)
      (sum.to_check === undefined
        ? ""
        : stat(kind === "xlsx" ? "Of these, to check" : "To check", sum.to_check, true)) +
      (kind === "xlsx" && sum.ready
        ? `<p class="small" id="exReady">${esc(sum.ready.text)}</p><p class="small">${esc(sum.ready.sources || "")}</p>`
        : "") +
      // v0.4.8 #1-3: cards already in an earlier import file are not in this one (MC Trade would add them twice); one plain line each
      (kind === "xlsx" && ((sum.changed_ids || []).length || (sum.repeat_ids || []).length)
        ? `<div class="small" id="exChanged">` +
          [
            [sum.changed_ids || [], "Edited after export, so it is not in this file unless an admin includes it"],
            [sum.repeat_ids || [], "Already exported, so not in this file"],
          ]
            .filter(x => x[0].length)
            .map(([ids, t_]) => `${t_}: ${ids.slice(0, 5).map(cardLink).join(", ")}${ids.length > 5 ? " …" : ""}.`)
            .join(" ") +
          incBoxes([...(sum.changed_ids || []), ...(sum.repeat_ids || [])]) +
          `</div>`
        : "") +
      // v0.4.7 #4: admins see what is still waiting for them
      // v0.4.9 (mctrade-admin #6): never "0 waiting for admin"; other batches are named as such
      (sum.needs_admin || sum.needs_admin_all
        ? `<p class="small" id="exNA">` +
          (sum.needs_admin
            ? `<a href="#queue?s=pending&amp;batch=all&amp;na=1">${sum.needs_admin} waiting for admin</a> (not in this file)`
            : "") +
          (sum.needs_admin_all && sum.needs_admin_all > sum.needs_admin
            ? `${sum.needs_admin ? " · " : ""}<a href="#queue?s=pending&amp;batch=all&amp;na=1">${sum.needs_admin_all - (sum.needs_admin || 0)} waiting for admin (other batches)</a>`
            : "") +
          `.</p>`
        : "")
    : "";
  const bl_ = (exportInfo.list || []).find(b => b.batch === $("#exBatch").value);
  let files = "You'll get one file.";
  if (kind === "xlsx" && sum && !sum.new && !sum.updated)
    files = `<b>Nothing new to import: no file is made${S.ME && S.ME.role === "admin" && ((sum.changed_ids || []).length || (sum.repeat_ids || []).length) ? " unless you tick Include anyway" : ""}.</b>`;
  else if (kind === "xlsx") {
    files = `You'll get ${(sum && sum.ready && sum.ready.files) || (nUpd ? 5 : 4)} files. The READ-ME lists the workbooks with rows.`;
    if (sum && !sum.new && sum.updated) files += " Skip the empty new contacts file.";
  }
  const r = await ask({
    title: "Ready to save",
    html:
      `<p>Batch: <b>${esc(bl_ ? bl_.batch_label || bl_.batch : "All batches")}</b></p>` +
      `<p>Format: <b>${KIND[kind]}</b></p>` +
      sheet +
      `<details class="more small"><summary>More</summary>` +
      so +
      `<p>Cards: <b>${esc($("#exStatus").selectedOptions[0].textContent)}</b></p><p class="small">${files}</p></details>`,
    buttons: [
      {label: "Cancel", value: null},
      {label: "Save", cls: "primary", value: 1, primary: true},
    ],
  });
  if (!r.value) return;
  t.setAttribute("aria-busy", "true");
  const before = loadExportHistory.newest;
  try {
    const sv = seenV
      ? Object.entries(seenV)
          .map(([k, x]) => `&seen_${k}=${encodeURIComponent(x)}`)
          .join("")
      : "";
    const res = await fetchOk(
      `/api/export/${kind}?status=${st}&batch=${encodeURIComponent($("#exBatch").value)}` +
        sv +
        (incChg === true ? "&include_changed=1" : incChg ? "&include_ids=" + incChg.join(",") : ""),
      "POST",
    );
    if ((res.headers.get("Content-Type") || "").includes("application/json")) {
      // v0.4.8 #1: nothing new: no file is made, nothing is marked
      const j = await res.json();
      $("#exDone").hidden = false;
      $("#exDone").className = "alert";
      $("#exDone").innerHTML =
        `<b>${esc(j.message || "Nothing new to import.")}</b> No file was made.` +
        (j.ready && j.ready.text && j.ready.text !== j.message
          ? `<br><span class="small">${esc(j.ready.text.replace(/^Nothing new to import\.\s*/, ""))}</span>`
          : "");
      $("#exDone").dataset.batch = $("#exBatch").value;
      exportInfo.picked = true;
      exportInfo();
      return;
    } // v0.4.8 #12: one message (the box), no toast
    const name = (res.headers.get("Content-Disposition") || "").match(/filename="?([^"]+)"?/)?.[1] || "export." + kind,
      eid = res.headers.get("X-Export-Id"),
      comp = (res.headers.get("X-Companions") || "").split(",").filter(Boolean),
      done = $("#exDone");
    done.dataset.batch = $("#exBatch").value;
    done.hidden = false;
    done.className = "alert info";
    done.textContent = "Saving…";
    if (res.headers.get("X-Preview")) {
      // In demo mode even a POST returns preview files. No export was recorded.
      const outs = [await saveBlob(await res.blob(), name)];
      for (const c of comp) outs.push((await dl(`${res.url}&preview=1&companion=${c}`)).out);
      done.textContent = savedText(outs) + " Preview only. Nothing was marked as exported. Do not import these files.";
      return;
    }
    const base = `/api/exports/${eid}`;
    const files = [await saveExportFile({name, url: `${base}/download`}, res)];
    for (const key of comp) {
      files.push(await saveExportFile({name: compLabel(key), key, url: `${base}/companion/${key}`}));
    }
    let summary = null;
    try {
      summary = JSON.parse(res.headers.get("X-Summary") || "null");
    } catch {}
    showExportResult(files, summary, kind, Number(res.headers.get("X-Card-Count")));
    exportInfo.picked = true;
    exportInfo();
    refreshCounts(); // round 24 (newcomer r23): stay on the exported batch   // round 20 (newcomer r19)
  } catch (e) {
    let msg = "Export failed: " + e.message;
    if (!e.status) {
      // 2026-12: the server makes the file and marks the cards before it answers, so a lost answer is not a failed export: the
      // history says whether the file is there (a second try would only find nothing new)
      msg = "No answer from the scanner. If the file appears under Export history below, download it there.";
      try {
        exportInfo.picked = true;
        await exportInfo();
        await loadExportHistory();
        if (loadExportHistory.newest !== before) msg = "The file was made but did not arrive. Download it below.";
      } catch {}
      refreshCounts();
    }
    $("#exDone").hidden = false;
    $("#exDone").className = "alert bad";
    $("#exDone").textContent = msg;
    $("#exDone").dataset.batch = $("#exBatch").value;
  } finally {
    t.removeAttribute("aria-busy");
    const receipt = $("#exDone");
    if (!receipt.hidden && !$("#v-export").hidden && [t, document.body].includes(document.activeElement)) {
      receipt.focus({preventScroll: true});
      receipt.scrollIntoView({block: "center"});
    }
  }
}
export {exportInfo};
