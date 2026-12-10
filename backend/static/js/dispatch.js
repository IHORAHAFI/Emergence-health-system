// Operator decision + SEND AMBULANCE TO PATIENT. Success is shown only after the server confirmed it.
(function () {
  window.Dispatch = {attach(o) {
    const $ = id => document.getElementById(id), E = App.esc;
    let st = null, chosen = null, busy = false, key = null;
    let dirty = false;
    const note = (id, t, c) => { $(id).innerHTML = t ? `<div class="alert alert-${c} py-2 small mb-0">${E(t)}</div>` : ''; };
    const msg = (t, c) => { $('dsp-msg').innerHTML = t ? `<div class="alert alert-${c} py-2 small mb-0">${E(t)}</div>` : ''; };
    const dt = s => new Date(s).toLocaleString();
    const confirming = () => !$('dsp-confirm').classList.contains('d-none');
    const closeConfirm = () => $('dsp-confirm').classList.add('d-none');
    async function call(path, body) {
      const r = await fetch(o.base + path, body ? {method: 'POST', credentials: 'same-origin', body: JSON.stringify(body),
        headers: {'Content-Type': 'application/json', 'X-CSRFToken': App.csrf()}} : {credentials: 'same-origin'});
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw Object.assign(new Error([].concat(d.detail || 'The server could not do this.').join(' ')), {answered: r.status < 500});
      return d;
    }
    function button() {
      const b = $('dsp-btn'), amb = st.ambulances.find(a => a.id === chosen && a.eligible);
      let s = 'READY TO DISPATCH', ok = true;
      const replacing = st.assignment && $('dsp-replace').checked, dest = st.located || $('dsp-note').value.trim();
      const decided = !dirty && st.assessment && st.assessment.allows_dispatch;
      const why = dirty ? 'press Save decision - your choice is not saved yet'
        : st.assessment && !st.assessment.allows_dispatch ? `the saved decision is "${st.assessment.label}"` : 'save a decision that an ambulance is needed';
      const checks = [[decided, 'Decision saved', why],
        [amb, 'Available ambulance chosen', st.ambulances.some(a => a.eligible) ? 'choose an ambulance' : 'no ambulance is available'],
        [$('dsp-hospital').value, 'Hospital chosen', 'choose a hospital'],
        [dest, 'Patient location or destination', 'write where the ambulance should go']];
      const missing = checks.find(c => !c[0]);
      $('dsp-unsaved').classList.toggle('d-none', !dirty);
      const list = checks.map(c => `<li class="${c[0] ? 'text-success' : 'text-danger'}"><i class="bi ${c[0] ? 'bi-check-circle-fill' : 'bi-x-circle-fill'}" aria-hidden="true"></i> ${E(c[0] ? 'Done: ' + c[1] : 'Missing: ' + c[2])}</li>`).join('');
      if ($('dsp-check')._h !== list) { $('dsp-check').innerHTML = list; $('dsp-check')._h = list; }
      if (busy) [s, ok] = ['DISPATCHING...', false];
      else if (st.assignment && !replacing) [s, ok] = [(st.authorization ? 'DISPATCHED: ' : 'ALREADY ASSIGNED: ') + st.assignment.ambulance, false];
      else if (missing) [s, ok] = ['DISABLED: ' + missing[2], false];
      b.disabled = !ok; $('dsp-state').textContent = s;
      if (!ok && !busy) closeConfirm();
    }
    function render(d) {
      const firstTime = !st;
      st = d;
      const hs = $('dsp-hospital'), keep = firstTime ? String(d.default_hospital || '') : hs.value;
      hs.innerHTML = '<option value="">Choose a hospital...</option>' + d.hospitals.map(h => `<option value="${h.id}">${E(h.name)}${h.open ? '' : ' (no emergency unit)'}</option>`).join('');
      hs.value = keep;
      if (firstTime) $('dsp-note').value = d.destination || '';
      $('dsp-gps').textContent = d.located ? '(optional: the patient\'s position is known)' : '(required: the patient\'s position is unknown)';
      $('dsp-done').classList.toggle('d-none', !d.authorization);
      if (d.authorization) $('dsp-done').innerHTML = `<b>Ambulance ${E(d.assignment.ambulance)} was sent.</b> Ordered by ${E(d.authorization.operator)}, ${dt(d.authorization.at)}.`
        + (d.authorization.hospital ? ` Hospital: ${E(d.authorization.hospital)}.` : '') + (d.authorization.destination ? ` Destination: ${E(d.authorization.destination)}.` : '') + ' The crew confirms when it leaves.';
      if (chosen && !d.ambulances.some(a => a.id === chosen && a.eligible)) { chosen = null; key = null; }
      if (!chosen) { const r = d.ambulances.find(a => a.recommended); chosen = r ? r.id : null; }
      $('dsp-stage').innerHTML = `<span class="badge text-bg-dark">${E(d.stage.replaceAll('_', ' '))}</span>`
        + (d.movement_simulated ? ' <span class="badge badge-sim">SIMULATED MOVEMENT</span>' : '');
      const g = d.suggestion, a = d.assessment;
      $('dsp-suggest').innerHTML = `<div class="alert alert-${g.urgent ? 'danger' : 'secondary'} py-2 small mb-0">`
        + (g.urgent ? '<b>May be life-threatening. Act now; do not wait for more data.</b><br>' : '')
        + `<b>Suggestion:</b> ${E(g.label)}. ${g.why.map(E).join(', ')}<br><span class="text-muted">${E(g.note)}</span></div>`;
      $('dsp-current').innerHTML = (a ? `<b>Saved:</b> ${E(a.label)} by ${E(a.operator)}, ${dt(a.at)}. ${E(a.reason)}` : 'No decision saved yet.')
        + (a && a.notes ? `<br>Notes: ${E(a.notes)}` : '');
      const open = ['pending', 'assigned'].includes(d.status);
      $('dsp-send').classList.toggle('d-none', !open); $('dsp-assess').classList.toggle('d-none', !open);
      $('dsp-replace-box').classList.toggle('d-none', !d.assignment);
      const free = d.ambulances.filter(x => x.eligible);  // only ambulances that can be sent are listed
      const rows = free.map(x => `<label class="d-block border rounded p-2 mb-1 em-choice ${x.eligible ? '' : 'em-disabled'}">
        <input type="radio" name="dsp-amb" value="${x.id}" ${x.eligible ? '' : 'disabled'} ${x.id === chosen ? 'checked' : ''}>${x.eligible ? '' : ' <span class="visually-hidden">Not available:</span>'}
        <b>${E(x.plate)}</b> ${E(x.type)} · ${E(x.status_display)}${x.distance_km != null ? ` · ${x.distance_km} km in a straight line` : ''}
        ${x.position_simulated ? '<span class="badge badge-sim">SIMULATED POSITION</span>' : ''}
        <br><span class="text-muted">${E(x.hospital || 'No base hospital')} · Driver: ${E(x.driver || 'not recorded')}</span>
        ${x.recommended ? `<br><span class="text-success">Recommended: ${E(x.why)}</span>` : ''}</label>`).join('') || '<span class="text-muted">No ambulance is available right now.</span>';
      const focused = document.activeElement && document.activeElement.name === 'dsp-amb';
      if ($('dsp-list')._h !== rows) { $('dsp-list').innerHTML = rows; $('dsp-list')._h = rows; }  // do not rebuild under the keyboard focus
      if (focused) { const c = $('dsp-list').querySelector('input:checked'); if (c) c.focus(); }
      $('dsp-list').querySelectorAll('input').forEach(i => i.onchange = () => { chosen = +i.value; key = null; closeConfirm(); button(); });
      button();
    }
    async function refresh() {  // never redraw under an open confirmation
      if (busy || confirming()) return;
      const d = await call('dispatch-state/');
      if (!busy && !confirming()) render(d);
    }
    $('dsp-assess').oninput = () => { dirty = true; key = null; if (st) button(); };
    $('dsp-assess').onsubmit = async ev => {
      ev.preventDefault(); const f = ev.target, b = f.querySelector('button'); b.disabled = true; msg(''); note('dsp-assess-msg', '');
      try {
        const d = await call('assess/', {outcome: f.outcome.value, reason: f.reason.value, missing: f.missing.value, notes: f.notes.value,
          evidence: [...f.querySelectorAll('[name=evidence]:checked')].map(i => i.value)});
        dirty = false; f.reset(); render(d);
        note('dsp-assess-msg', `Saved: ${d.assessment.label}. ` + (d.assessment.allows_dispatch ? 'Now choose the ambulance below.' : 'This decision does not send an ambulance.'), 'success');
      } catch (e) { note('dsp-assess-msg', 'NOT SAVED: ' + (e.answered ? e.message : 'no clear answer from the server. Try again.'), 'danger'); } finally { b.disabled = false; }
    };
    $('dsp-note').oninput = $('dsp-replace').onchange = $('dsp-hospital').onchange = () => { key = null; closeConfirm(); button(); };
    $('dsp-btn').onclick = () => {
      const x = st.ambulances.find(a => a.id === chosen);
      key = key || (window.crypto && crypto.randomUUID ? crypto.randomUUID() : Date.now() + '-' + Math.random());
      $('dsp-summary').innerHTML = [['Patient', o.who], ['Request', st.reference], ['Destination', [o.where, $('dsp-note').value].filter(Boolean).join(' - ')],
        ['Ambulance', `${x.plate} (${x.status_display})`], ['Driver', x.driver || 'not recorded'],
        ['Hospital', $('dsp-hospital').selectedOptions[0].text], ['Decision', st.assessment.label], ['Reason', st.assessment.reason]]
        .map(r => `<div><b>${r[0]}:</b> ${E(r[1])}</div>`).join('');
      $('dsp-confirm').classList.remove('d-none'); $('dsp-confirm').focus();
    };
    $('dsp-no').onclick = () => { closeConfirm(); $('dsp-btn').focus(); };
    $('dsp-yes').onclick = async () => {
      if (busy) return;
      busy = true; $('dsp-yes').disabled = true; button(); msg('');
      try {
        const d = await call('send-ambulance/', {ambulance: chosen, reason: st.assessment.reason, request_key: key, confirmed: true,
          location_note: $('dsp-note').value, hospital: $('dsp-hospital').value || null, replace: $('dsp-replace').checked});
        busy = false; key = null; closeConfirm(); $('dsp-replace').checked = false; render(d);
        $('dsp-done').focus();  // keyboard and screen-reader users land on the result
      } catch (e) {  // no clear answer: keep the key, so trying again cannot send a second ambulance
        busy = false; closeConfirm();
        if (e.answered) key = null;
        msg('FAILED: ' + (e.answered ? e.message : 'no clear answer from the server. It may have been saved; you can safely try again.'), 'danger');
        $('dsp-btn').focus();
        refresh().catch(() => {});
      } finally { $('dsp-yes').disabled = false; }
    };
    App.live(refresh, {interval: 5000, slowInterval: 10000});
  }};
})();
