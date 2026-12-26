// Admin page: reviewers, settings, MC Trade files, audit log, the desktop AI helper.
import {S} from "../core/state.js";
import {$, $$, esc, plural, when} from "../core/dom.js";
import {call, post} from "../core/api.js";
import {toast} from "../ui/toast.js";
import {ask, busy} from "../ui/dialog.js";
import {aiHeader, aiWord} from "../header.js";

/* ---------- admin ---------- */
let adminTab = "users";
$$("#adminTabs button").forEach(
  b =>
    (b.onclick = async () => {
      if (!(await leaveSettings())) return;
      adminTab = b.dataset.t;
      loadAdmin();
    }),
);
const ADMV = {}; // round 15: versions of the shared admin state as shown on this page
function fileForm(e, ver) {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return null;
  const fd = new FormData();
  fd.append("image", f);
  fd.append("expected_version", ver || "");
  return fd;
}
// Settings are saved only by the button at the end of a long page, so a change that isn't saved is asked about before it is
// dropped (a new number of days for deleting photos looked as if it was in force). router.js asks when you leave the page.
$("#t-settings").addEventListener("input", e => {
  if (e.target.type !== "file") S.setDirty = true;
});
async function leaveSettings() {
  if (!S.setDirty) return true;
  const a = await ask({
    title: "Leave without saving?",
    html: "<p>Your changes to the settings are not saved yet.</p>",
    buttons: [
      {label: "Stay", cls: "primary", value: null, primary: true, focus: true},
      {label: "Leave", value: 1},
    ],
  });
  if (a.value) S.setDirty = false;
  return !!a.value;
}
addEventListener("beforeunload", e => {
  if (S.setDirty && !S.SIGNING_OUT) e.preventDefault();
});
function fillSettings(st) {
  ADMV.seen = st; // round 15 (manager r14): optimistic locking: the values shown are sent back with every save
  $("#sOn").checked = st.retention_enabled === "1";
  $("#sAI").checked = st.ai_check_enabled === "1";
  $("#sUpd").checked = st.mctrade_updates_enabled === "1";
  $("#sCorr").checked = st.corrections_enabled === "1";
  $("#sAff").value = st.mctrade_affcode || "";
  $("#sPh").value = st.phone_format || "gac";
  $("#sPhone").checked = st.phone_mode_allowed === "1";
  $("#sUpdChk").checked = st.update_check_enabled === "1";
  $("#sImg").value = st.image_retention_days;
  $("#sExp").value = st.export_retention_days;
  $("#sSrc").value = st.read_source;
  $("#sCBase").value = st.cloud_base_url;
  $("#sCModel").value = st.cloud_model;
  $("#sCKey").value = "";
  $("#sCConsent").checked = false;
  $("#cloudFields").hidden = st.read_source !== "cloud";
  S.setDirty = false;
}
async function loadAdmin() {
  if (!S.ME) return; // route() runs again once the signed-in user is known
  if (S.ME.role !== "admin") {
    ["users", "settings", "audit"].forEach(t => ($("#t-" + t).hidden = true));
    $("#adminTabs").hidden = true;
    toast("Only admins can open the Admin page.");
    return;
  }
  $$("#adminTabs button").forEach(x => x.setAttribute("aria-pressed", x.dataset.t === adminTab));
  ["users", "settings", "audit"].forEach(t => ($("#t-" + t).hidden = t !== adminTab));
  if (adminTab === "users") {
    const us = await call("/api/admin/users");
    $("#uBody").innerHTML = us
      .map(
        u => `<tr data-u="${u.id}"><td>${esc(u.display)}</td><td>${esc(u.username)}${/^qa[-_]/i.test(u.username) ? '<div class="sub"><span class="amber">Shared test login: deactivate before go-live</span></div>' : ""}</td><td>${esc(u.initials)}</td><td>${u.role === "admin" ? "Admin" : "Reviewer"}</td><td>${u.active ? "Active" : "Deactivated"}${u.must_change ? '<div class="sub">temporary password</div>' : ""}</td>
      <td>${u.id === S.ME.id ? '<span class="sub">(you)</span>' : `<button class="link" data-act="pw">Reset password</button> · <button class="link" data-act="active">${u.active ? "Deactivate" : "Reactivate"}</button> · <button class="link" data-act="role">${u.role === "admin" ? "Make reviewer" : "Make admin"}</button>`}</td></tr>`,
      )
      .join("");
    $("#uBody").onclick = async e => {
      const act = e.target.dataset.act;
      if (!act) return;
      const id = +e.target.closest("tr").dataset.u,
        u = us.find(x => x.id === id);
      let body = null;
      if (act === "pw") {
        const r = await ask({
          title: `Reset password for ${u.display}`,
          html: "<p>They will be asked to change it when they sign in. Their open sessions are signed out.</p>",
          input: {label: "Temporary password (10+ characters)", required: "Enter a password."},
          buttons: [
            {label: "Reset", cls: "primary", value: 1, needInput: true, primary: true},
            {label: "Cancel", value: null},
          ],
        });
        if (!r.value) return;
        body = {password: r.input};
      }
      if (act === "active") {
        const r = await ask({
          title: `${u.active ? "Deactivate" : "Reactivate"} ${u.display}?`,
          html: u.active ? "<p>They can no longer sign in. Their past reviews stay in the audit log.</p>" : "",
          buttons: [
            {label: u.active ? "Deactivate" : "Reactivate", cls: "primary", value: 1, primary: true},
            {label: "Cancel", value: null},
          ],
        });
        if (!r.value) return;
        body = {active: !u.active};
      }
      if (act === "role") body = {role: u.role === "admin" ? "reviewer" : "admin"};
      try {
        await post("/api/admin/users/" + id, body);
        toast("Saved.");
        loadAdmin();
      } catch (x) {
        toast(x.message, 5000);
      }
    };
  }
  if (adminTab === "settings") {
    // a file upload or "Delete old photos now" refreshes this page too: what is typed and not saved yet stays
    const keep = S.setDirty && ADMV.seen;
    const st = await call("/api/admin/settings"),
      pv = await call("/api/admin/retention/preview");
    if (!keep) fillSettings(st);
    // AICLOUD: the key is never sent back, only whether one is set
    $("#sCKeyNote").textContent = st.cloud_key_unreadable
      ? "The saved key can't be read on this computer. Enter it again."
      : st.cloud_key_set
        ? "A key is saved (it is not shown)."
        : "No key saved.";
    $("#sCKeyClear").hidden = !st.cloud_key_set && !st.cloud_key_unreadable;
    call("/api/admin/backup-status")
      .then(b => {
        const w = $("#sBackupWarn");
        // audit 2026-10 P1: a failed or missing backup is shown here too, not only in the server console
        const msgs = [];
        if (b.problem) msgs.push(`<b>Backups:</b> ${esc(b.problem.text)}`);
        else if (b.enabled && !b.last_at)
          msgs.push("<b>No backup yet.</b> The first one is made about 10 minutes after the scanner starts.");
        if (b.safety_copies.length)
          msgs.push(
            `<b>Old data from before a restore is still here.</b> It holds contact details. Delete it once the cards are checked: ${b.safety_copies.map(esc).join(", ")}`,
          );
        if (b.same_disk)
          msgs.push(
            `<b>Backups are on this computer only.</b> Ask IT to set a backup drive. <details class="more"><summary>More</summary>If this disk fails, the cards and backups are lost together. Backup folder: ${esc(b.dir)}. IT: start the scanner with GAC_BACKUP_DIR set to a folder on another disk (admin Help, section 2, More: backups).</details>`,
          );
        w.hidden = !msgs.length;
        w.innerHTML = msgs.join("<br>");
      })
      .catch(() => {});
    // 2026-12: the scanner looked for new versions and told nobody
    call("/api/update")
      .then(u => {
        const mine = `Version ${esc(u.current)}. `;
        $("#sVersion").innerHTML = u.update_available
          ? `${mine}<b>Version ${esc(u.latest.replace(/^v/, ""))} is available.</b> ` +
            (u.url
              ? `<a href="${esc(u.url)}" target="_blank" rel="noopener noreferrer">What's new &amp; download</a>`
              : "")
          : mine +
            (!u.enabled
              ? "The check for new versions is off."
              : u.checked
                ? "This is the newest version."
                : "Not checked yet whether there is a newer one.");
      })
      .catch(() => {});
    // a request that fails says so: "Checking…" stayed for good, and the AI line stayed empty
    const notLoaded = el => () => ($(el).textContent = "Couldn't check this now. Reload the page to try again.");
    let tplNone = false; // manager r8 L-r8-1: with no earlier file, the button removes the (first) template
    call("/api/admin/mctrade-template")
      .then(t => {
        ADMV.tpl = t.version;
        $("#sTpl").innerHTML =
          (t.present
            ? `<span class="chip ok">GAC template</span> ${t.columns.filter(Boolean).length} columns${t.unknown.length ? " · left blank: " + esc(t.unknown.join(", ")) : ""}`
            : `<span class="chip low">Default columns</span> Upload GAC's template before the first real import.`) +
          ` <span title="Version ${esc(t.version)}">` +
          (t.last_change ? `· changed by ${esc(t.last_change.by)}, ${esc(t.last_change.at)}` : "") +
          "</span>";
        tplNone = t.present && !t.can_revert;
        $("#sTplRevert").hidden = !t.present;
        $("#sTplRevert").textContent = t.can_revert ? `Use previous template` : "Remove template";
      })
      .catch(notLoaded("#sTpl"));
    $("#sTplFile").onchange = async e => {
      const fd = fileForm(e, ADMV.tpl);
      if (!fd) return;
      try {
        const r = await call("/api/admin/mctrade-template", {method: "POST", body: fd});
        loadAdmin();
        const undoTpl = async () => {
          try {
            await call(
              "/api/admin/mctrade-template/revert?expected_version=" +
                encodeURIComponent(r.version || "") +
                (r.had_previous ? "" : "&to_none=1"),
              {method: "POST"},
            );
            toast("Template upload undone.");
            loadAdmin();
          } catch (x) {
            toast("Couldn't undo: " + x.message, 5000);
          }
        };
        toast(`Template saved: ${r.columns.filter(Boolean).length} columns.`, 6000, undoTpl);
      } catch (x) {
        toast("Not saved: " + x.message, 5000);
      }
    };
    $("#sTplRevert").onclick = async () => {
      const r = await ask({
        title: tplNone ? "Remove the template?" : "Go back to the previous template?",
        html: tplNone
          ? "<p>There is no earlier template. Exports go back to the default columns, which may not match MC Trade.</p>"
          : "<p>The current template is replaced by the one before it.</p>",
        buttons: [
          {label: tplNone ? "Remove it" : "Go back", cls: "primary", value: 1},
          {label: "Cancel", value: null, primary: true, focus: true},
        ],
      });
      if (!r.value) return;
      try {
        await call(
          "/api/admin/mctrade-template/revert?expected_version=" +
            encodeURIComponent(ADMV.tpl || "") +
            (tplNone ? "&to_none=1" : ""),
          {method: "POST"},
        );
        toast(tplNone ? "Template removed: default columns are used." : "Previous template restored.");
        loadAdmin();
      } catch (x) {
        toast(x.message, 5000);
      }
    };
    call("/api/admin/mctrade-contacts")
      .then(c => {
        ADMV.crm = c.version;
        const chip = c.real ? ["ok", "Real contacts"] : ["low", c.unreadable ? "Can't be read" : "SAMPLE data"];
        $("#sCrm").innerHTML =
          `<span class="chip ${chip[0]}">${chip[1]}</span> ${esc(c.source)}` +
          (c.last_change
            ? ` · changed by <b>${esc(c.last_change.by)}</b>, ${esc(c.last_change.at)}. Ask them before replacing it.`
            : "");
        $("#sCrmRemove").hidden = !c.real && !c.unreadable;
      })
      .catch(notLoaded("#sCrm"));
    $("#sCrmFile").onchange = async e => {
      const fd = fileForm(e, ADMV.crm);
      if (!fd) return;
      try {
        const r = await call("/api/admin/mctrade-contacts", {method: "POST", body: fd});
        toast(
          "MC Trade contacts loaded: " +
            r.people +
            " people." +
            (r.skipped_sample_rows ? ` Skipped ${r.skipped_sample_rows} SAMPLE row(s).` : ""),
          6000,
        );
        loadAdmin();
      } catch (x) {
        toast("Not loaded: " + x.message, 6000);
      }
    };
    $("#sCrmRemove").onclick = async () => {
      const a = await ask({
        title: "Remove the MC Trade contacts export?",
        html: "<p>The file is deleted from this computer. Exports go back to SAMPLE data, with no Profile IDs.</p>",
        buttons: [
          {label: "Remove and delete it", cls: "danger", value: 1},
          {label: "Cancel", value: null, primary: true, focus: true},
        ],
      });
      if (!a.value) return;
      try {
        await call("/api/admin/mctrade-contacts/remove?expected_version=" + encodeURIComponent(ADMV.crm || ""), {
          method: "POST",
        });
        toast("Contacts file deleted. Back to SAMPLE data: no Profile IDs.");
        loadAdmin();
      } catch (x) {
        toast(x.message, 5000);
      }
    };
    aiHelperRefresh();
    call("/api/ai/status")
      .then(a => {
        $("#sAIStatus").innerHTML =
          `<span class="chip ${a.available ? "ok" : "low"}">${esc(aiWord(a))}</span>` +
          (a.available
            ? ""
            : st.read_source === "cloud"
              ? " Cloud reading needs an address, a model and an API key."
              : " See Help to start it.");
        if (!((a.queue || {}).waiting || (a.queue || {}).running)) aiHeader(a);
      })
      .catch(notLoaded("#sAIStatus"));
    $("#sPrev").textContent =
      `${pv.photos_stored} photos stored · ${pv.would_delete} older than ${pv.days} days${pv.enabled ? " (deleted at next check)" : " (auto-delete off)"}`;
  }
  if (adminTab === "audit") loadAudit();
}
$("#uForm").onsubmit = async e => {
  e.preventDefault();
  $("#uErr").textContent = "";
  await busy($("#uAdd"), "Adding…", async () => {
    try {
      await post("/api/admin/users", {
        display: $("#uDisplay").value.trim(),
        username: $("#uName").value.trim(),
        initials: $("#uIni").value.trim(),
        role: $("#uRole").value,
        password: $("#uPw").value,
      });
      toast(`Added ${$("#uDisplay").value}. Send them their username and password.`, 5000);
      $("#uForm").reset();
      loadAdmin();
    } catch (x) {
      $("#uErr").textContent = x.message;
    }
  });
};
$("#uDisplay").oninput = () => {
  if (!$("#uName").dataset.touched)
    $("#uName").value = $("#uDisplay")
      .value.trim()
      .toLowerCase()
      .replace(/\s+/g, ".")
      .replace(/[^a-z0-9._-]/g, "");
};
$("#uName").oninput = () => ($("#uName").dataset.touched = "1");
$("#sAISkip").onclick = e =>
  busy(e.currentTarget, "Skipping…", async () => {
    try {
      const r = await post("/api/admin/ai/skip-waiting", {});
      toast(`AI check skipped for ${plural(r.skipped, "waiting card")}.`, 4000, true);
    } catch (x) {
      toast(x.message, 5000);
    }
  }); // round 22
$("#sSrc").onchange = () => ($("#cloudFields").hidden = $("#sSrc").value !== "cloud");
$("#sCKeyClear").onclick = e =>
  busy(e.currentTarget, "Removing…", async () => {
    try {
      await post("/api/admin/settings", {cloud_clear_key: true, _seen: ADMV.seen || {}});
      toast("Saved key removed.");
      loadAdmin();
    } catch (x) {
      toast(x.message, 5000);
    }
  });
$("#sSave").onclick = e =>
  busy(e.currentTarget, "Saving…", async () => {
    try {
      const r = await post("/api/admin/settings", {
        ai_check_enabled: $("#sAI").checked ? "1" : "0",
        corrections_enabled: $("#sCorr").checked ? "1" : "0",
        mctrade_updates_enabled: $("#sUpd").checked ? "1" : "0",
        retention_enabled: $("#sOn").checked ? "1" : "0",
        image_retention_days: $("#sImg").value,
        export_retention_days: $("#sExp").value,
        mctrade_affcode: $("#sAff").value,
        phone_format: $("#sPh").value,
        phone_mode_allowed: $("#sPhone").checked ? "1" : "0",
        update_check_enabled: $("#sUpdChk").checked ? "1" : "0",
        read_source: $("#sSrc").value,
        // the cloud fields only while they are on the screen: what is hidden can't be checked, corrected or ticked
        ...($("#sSrc").value === "cloud" && {
          cloud_base_url: $("#sCBase").value,
          cloud_model: $("#sCModel").value,
          cloud_consent: $("#sCConsent").checked,
          ...($("#sCKey").value ? {cloud_api_key: $("#sCKey").value} : {}),
        }),
        _seen: ADMV.seen || {},
      });
      if (r.cloud_check) toast("Settings saved. Cloud service: " + r.cloud_check.note, 7000);
      else toast(r._changed && !r._changed.length ? "Nothing changed, so nothing was saved." : "Settings saved.");
      S.setDirty = false;
      loadAdmin();
    } catch (x) {
      toast(x.message, 5000);
    }
  });
$("#sRun").onclick = async e => {
  const btn = e.currentTarget;
  const pv = await call("/api/admin/retention/preview");
  const r = await ask({
    title: "Delete old photos now?",
    html: `<p>${pv.would_delete} card photo(s) older than ${pv.days} days will be permanently deleted. Contact details stay. This can't be undone.</p>${S.setDirty ? "<p>Your changes on this page are not saved yet, so they don't count here.</p>" : ""}`,
    buttons: [
      {label: "Delete now", cls: "danger", value: 1, primary: true},
      {label: "Cancel", value: null},
    ],
  });
  if (!r.value) return;
  await busy(btn, "Deleting…", async () => {
    const x = await post("/api/admin/retention/run", {});
    toast(
      `Deleted ${x.images} photo(s) and ${x.exports} export copy(ies).` +
        (x.failed ? ` ${plural(x.failed, "file")} in use now; the scanner tries again every hour.` : ""),
    );
    loadAdmin();
  });
};
let aT;
$("#aQ").oninput = () => {
  clearTimeout(aT);
  aT = setTimeout(loadAudit, 250);
};
async function loadAudit() {
  const q = $("#aQ").value.trim(),
    rows = await call("/api/admin/audit?limit=300&q=" + encodeURIComponent(q));
  $("#aCsv").href = "/api/admin/audit?fmt=csv&limit=5000&q=" + encodeURIComponent(q);
  $("#aBody").innerHTML =
    rows
      .map(
        r =>
          `<tr><td>${esc(when(r.ts))}</td><td>${esc(r.who)}</td><td>${esc(r.kind)}</td><td>${r.card ? `<a href="#review/${r.card}" aria-label="Open card #${r.card}">#${r.card}</a>` : ""}</td><td>${esc(r.what)}</td></tr>`,
      )
      .join("") || `<tr><td colspan="5">Nothing found.</td></tr>`;
}

// ---- Desktop "AI helper" download/start/stop (Admin > Settings). Shown only in the packaged desktop app.
let aiHelperTimer = null;
async function aiHelperRefresh() {
  if (document.hidden && aiHelperRefresh.ran) {
    clearTimeout(aiHelperTimer);
    aiHelperTimer = setTimeout(aiHelperRefresh, 8000);
    return;
  } // audit 2026-10
  aiHelperRefresh.ran = true;
  let s;
  try {
    s = await call("/api/admin/ai-helper");
  } catch (e) {
    return;
  }
  const box = $("#aiHelper");
  if (!box) return;
  box.hidden = !(s.desktop || s.files) || !s.supported;
  const busyNow = s.phase === "downloading" || s.phase === "verifying";
  const pct = s.total ? Math.floor((100 * s.done) / s.total) : 0;
  let msg;
  if (s.phase === "error") msg = "Download failed: " + s.error;
  else if (busyNow)
    msg =
      (s.phase === "verifying" ? "Checking " : "Downloading ") +
      (s.file || "") +
      (s.total ? ` (${pct}%, ${(s.done / 1e9).toFixed(2)} of ${(s.total / 1e9).toFixed(2)} GB)` : "…") +
      (s.note ? ` ${s.note}…` : "");
  else if (s.installed && s.running) msg = "AI helper installed and running (it can take a minute to load).";
  else if (s.leftover) msg = "AI helper running (left over from an earlier start). Press Stop to end it.";
  else if (s.port_taken)
    msg = `Another program uses the AI helper's place on this computer (port ${s.port}), so it can't start. Close that program or restart the computer, then press Start.`;
  else if (s.installed) msg = "AI helper installed but stopped.";
  else
    msg = `Optional: download the local AI helper (about ${s.size_gb} GB, runs only on this computer). It needs 5 GB of free disk space and works best with 16 GB of memory. Scanning works without it.`;
  if (s.update && !busyNow) msg += " A newer version of the AI helper is available.";
  $("#aiHelperMsg").textContent = msg;
  // before Download and before Start: a warning only, the admin decides
  $("#aiHelperWarn").hidden = !s.warning || busyNow || s.running;
  $("#aiHelperWarn").textContent = s.warning || "";
  $("#aiHelperBar").hidden = !busyNow;
  $("#aiHelperBar").value = pct;
  $("#aiHelperDl").hidden = (s.installed && !s.update) || busyNow;
  $("#aiHelperDl").textContent = s.installed ? "Update AI helper" : `Download AI helper (${Math.round(s.size_gb)} GB)`;
  $("#aiHelperStart").hidden = !s.installed || s.running || s.leftover;
  $("#aiHelperStop").hidden = !(s.running || s.leftover);
  $("#aiHelperRm").hidden = !s.files || busyNow;
  clearTimeout(aiHelperTimer);
  if (busyNow || (s.running && !box.hidden)) aiHelperTimer = setTimeout(aiHelperRefresh, busyNow ? 1500 : 8000);
}
for (const [id, path] of [
  ["#aiHelperDl", "download"],
  ["#aiHelperStart", "start"],
  ["#aiHelperStop", "stop"],
  ["#aiHelperRm", "remove"],
])
  if ($(id))
    $(id).onclick = async () => {
      // audit 2026-10: the app's own dialog, not the browser's confirm()
      if (
        path === "remove" &&
        !(
          await ask({
            title: "Delete the AI helper?",
            html: "<p>The downloaded AI helper files are deleted from this computer. You can download them again later.</p>",
            buttons: [
              {label: "Delete", cls: "danger", value: 1},
              {label: "Cancel", value: null, primary: true, focus: true},
            ],
          })
        ).value
      )
        return;
      try {
        await post("/api/admin/ai-helper/" + path, {});
      } catch (e) {
        toast(e.message, 5000);
      }
      aiHelperRefresh();
    };
export {leaveSettings, loadAdmin};
