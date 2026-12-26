// DOM and formatting helpers.
const $ = s => document.querySelector(s),
  $$ = s => [...document.querySelectorAll(s)];
const esc = s =>
  String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c]);
const SS = sessionStorage;
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
const LABEL = {
  name: "Name",
  title: "Job title",
  company: "Company",
  emails: "Email",
  phones: "Phone",
  website: "Website",
  address: "Address",
  first_name: "First name",
  no_person: "Business only",
  last_name: "Last name",
  social: "Social profiles",
  note: "Note",
  department: "Department",
  other_address: "Other address",
  credentials: "Credentials (e.g. CPA, PhD)",
};
const when = t =>
  t ? new Date(t * 1000).toLocaleString([], {month: "short", day: "numeric", hour: "numeric", minute: "2-digit"}) : "";
function fmtEta(s) {
  s = Math.max(1, Math.round(s));
  if (s >= 3600 && s % 3600 === 0) return plural(s / 3600, "hour");
  return s < 90 ? `${s} s` : `${Math.round(s / 60)} min`;
}
function aiEstimate(q) {
  if (q.wait_limit_seconds != null)
    return `Automatic checks may be skipped after ${fmtEta(q.wait_limit_seconds)} in line.`;
  return q.eta_seconds ? `About ${fmtEta(q.eta_seconds)} left.` : "Estimating time.";
}
export {$, $$, LABEL, SS, aiEstimate, esc, plural, when};
