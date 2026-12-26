// The privacy note and the help pages: what goes to a cloud service while an admin has cloud reading on, and to whom.
const each = (s, f) => document.querySelectorAll(s).forEach(f);
fetch("/api/auth/policy")
  .then(r => (r.ok ? r.json() : Promise.reject()))
  .then(s => {
    each("#d", e => (e.textContent = s.image_retention_days));
    each("[data-local]", e => (e.hidden = !!s.cloud_service));
    each("[data-cloud]", e => (e.hidden = !s.cloud_service));
    each("[data-service]", e => (e.textContent = s.cloud_service || ""));
  })
  // no answer: the page keeps the default number written in it, and promises nothing it can't know
  .catch(() => each("[data-local]", e => e.append(" (Unless an admin has switched on cloud reading.)")));
