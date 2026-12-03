// Verification panel on the operator's emergency page. Facts, gaps and AI text are always shown separately.
(function () {
  const COLORS = {received: 'secondary', verifying: 'primary', pending: 'warning', completed: 'success',
                  failed: 'danger', needs_review: 'warning', none: 'secondary'};
  const GROUPS = [['verified', 'Verified', 'bi-check-circle-fill text-success'],
                  ['unverified', 'Not verified', 'bi-question-circle-fill text-primary'],
                  ['inconsistent', 'Does not match', 'bi-exclamation-triangle-fill text-danger'],
                  ['missing', 'Missing', 'bi-dash-circle text-muted']];
  function render(d) {
    const E = App.esc, r = d.result || {}, ev = r.evidence || [];
    document.getElementById('ver-status').innerHTML =
      `<span class="badge text-bg-${COLORS[d.status] || 'secondary'}">${E(d.status_display)}</span>`;
    let h = '';
    if (d.status === 'failed') h += '<p class="text-danger fw-semibold mb-2">The check failed. Please review the request yourself.</p>';
    if (d.status === 'pending') h += '<p class="text-muted small mb-2">The check had a problem and will run again by itself.</p>';
    if (r.priority) {
      h += `<p class="mb-1"><b>What to do:</b> ${E(r.next_action)}</p>
        <p class="mb-1"><b>Assessed priority:</b> <span class="badge prio-${E(r.priority.level)}">${E(r.priority.level)}</span>
        <span class="small text-muted">${r.priority.why.map(E).join(', ')}. ${E(r.priority.note)}</span></p>
        <p class="mb-1"><b>Patient:</b> ${E(d.confirmation_display)}</p>
        <p class="mb-2"><b>Evidence:</b> ${E(r.strength.label)} <span class="small text-muted">${E(r.strength.why)}</span></p>`;
      for (const [key, label, icon] of GROUPS) {
        const items = ev.filter(e => e.state === key);
        if (items.length) h += `<div class="fw-semibold small mt-2"><i class="bi ${icon}" aria-hidden="true"></i> ${label}</div><ul class="small mb-1">`
          + items.map(e => `<li><b>${E(e.source)}:</b> ${E(e.text)} <span class="text-muted">${E(e.note)}</span></li>`).join('') + '</ul>';
      }
      if (r.suspicious.length) h += '<div class="alert alert-warning small p-2 mt-2 mb-1"><b>Unusual pattern. This is not proof of a false request.</b><ul class="mb-0">'
        + r.suspicious.map(s => `<li>${E(s)}</li>`).join('') + '</ul></div>';
      if (r.questions.length) h += '<div class="fw-semibold small mt-2">Questions you could ask</div><ul class="small mb-1">' + r.questions.map(q => `<li>${E(q)}</li>`).join('') + '</ul>';
      if (r.guidance.length) h += '<div class="fw-semibold small mt-2">Related pages in the medical library</div><ul class="small mb-1">' + r.guidance.map(g =>
        `<li>${E(g.title)} - ${E(g.source)}${g.reviewed ? '' : ' (not yet reviewed by a clinician)'}</li>`).join('') + '</ul>';
    } else if (d.status !== 'none') h += '<span class="small text-muted">Checking now. You can respond without waiting.</span>';
    if (d.ai && d.ai.text) h += `<div class="border rounded p-2 mt-2"><div class="small fw-semibold">Summary written by AI (${E(d.ai.model)}) - not evidence</div>
      <div class="small" style="white-space:pre-line">${E(d.ai.text)}</div></div>`;
    if (d.verified_at) h += `<div class="small text-muted mt-2">Last check ${new Date(d.verified_at).toLocaleTimeString()}</div>`;
    document.getElementById('ver-body').innerHTML = h || '<span class="small text-muted">Not checked (older request).</span>';
  }
  window.Verification = {attach(url) {
    App.live(async () => { const r = await fetch(url, {credentials: 'same-origin'}); if (r.ok) render(await r.json()); },
             {interval: 5000, slowInterval: 15000});
  }, render};
})();
