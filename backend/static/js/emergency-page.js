// Emergency details page: one feed (situation.json) keeps every section and the map up to date.
// WebSocket messages only say "something changed"; the data always comes from the server, with polling as fallback.
(function () {
  window.EmergencyPage = {attach(o) {
    const $ = id => document.getElementById(id), E = App.esc;
    const t = s => s ? new Date(s).toLocaleString([], {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit'}) : '';
    const ago = s => { const m = Math.max(0, Math.round((Date.now() - new Date(s)) / 1000)); return m < 60 ? m + ' s ago' : m < 3600 ? Math.round(m / 60) + ' min ago' : t(s); };
    const set = (id, html) => { const el = $(id); if (el && el._h !== html) { el.innerHTML = html; el._h = html; } };
    let d = null, map = null, jm = null, fitted = false, routeKey = '', route = null, confirming = null, seen = null;
    const tm = s => s ? `<time datetime="${E(s)}">${t(s)}</time>` : '';
    const announce = text => { const el = $('sit-announce'); el.textContent = ''; setTimeout(() => { el.textContent = text; }, 50); };
    const L_ = {};   // layers drawn here, by name

    async function call(path, body) {
      const r = await fetch(o.api + path, {method: 'POST', credentials: 'same-origin', body: JSON.stringify(body),
        headers: {'Content-Type': 'application/json', 'X-CSRFToken': App.csrf()}});
      const x = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(Array.isArray(x) ? x.join(' ') : [].concat(x.detail || Object.values(x)[0] || 'The server could not do this.').join(' '));
      return x;
    }

    // ------------------------------------------------------------ map
    function startMap() {
      if (!window.L) { $('map').classList.add('d-none'); set('map-note', 'The map could not be loaded. The positions are listed below.'); return; }
      map = App.tiles(L.map('map').setView([-1.9441, 30.0619], 12));  // first view only - not a location
      L.control.scale({imperial: false}).addTo(map);
      const lg = L.control({position: 'bottomright'});
      lg.onAdd = () => { const div = L.DomUtil.create('div', 'leaflet-bar'); div.setAttribute('aria-hidden', 'true');
        div.style.cssText = 'background:#fff;color:#101828;padding:6px 8px;font-size:11px;line-height:1.5';
        div.innerHTML = '<b>Legend</b><br><i class="bi bi-person-fill" style="color:#c92a2a"></i> Patient<br><i class="bi bi-truck-front-fill" style="color:#e8590c"></i> Ambulance'
          + '<br><i class="bi bi-hospital-fill" style="color:#1d4ed8"></i> Hospital<br><span style="color:#e03131">&#9644;</span> To patient<br><span style="color:#1d4ed8">&#9644;</span> To hospital<br>&#9711; Location accuracy';
        return div; };
      lg.addTo(map);
      jm = JourneyMap.attach(map, {url: o.journey, reference: o.reference, panel: $('journey-panel'), controls: o.controls,
        canStart: o.canStart, onChange: () => refresh()});
    }
    function marker(key, pos, icon, label, popup) {
      if (!pos) { if (L_[key]) { map.removeLayer(L_[key]); delete L_[key]; } return; }
      if (!L_[key]) L_[key] = L.marker(pos, {icon}).addTo(map).bindTooltip(label, {permanent: true, direction: 'top', offset: [0, -12]}).bindPopup(popup);
      L_[key].setLatLng(pos); L_[key].setIcon(icon); L_[key].setTooltipContent(label); L_[key].setPopupContent(popup);
    }
    function line(key, coords, color) {
      if (L_[key]) { map.removeLayer(L_[key]); delete L_[key]; }
      if (coords) L_[key] = L.polyline(coords, {color, weight: 5, opacity: .8}).addTo(map);
    }
    function points() {
      const p = d.map.patient, s = jm && jm.state;
      return [p && p.latitude != null && [p.latitude, p.longitude], s ? s.position : d.map.ambulance && d.map.ambulance.pos,
        d.map.hospital && d.map.hospital.pos].filter(Boolean);
    }
    function fit() { const pts = points(); if (pts.length > 1) map.fitBounds(pts, {padding: [45, 45], maxZoom: 16}); else if (pts.length) map.setView(pts[0], 15); }

    function drawMap() {
      const p = d.map.patient, a = d.map.ambulance, h = d.map.hospital, sim = jm && jm.state;
      const pos = p && p.latitude != null ? [p.latitude, p.longitude] : null;
      set('op-loc-badge', App.locationBadge(p));
      set('op-loc-detail', pos ? `${pos[0].toFixed(5)}, ${pos[1].toFixed(5)} · ${p.accuracy_m ? 'accuracy ±' + Math.round(p.accuracy_m) + ' m' : 'accuracy unknown'} · source: ${E(p.source)} · updated ${ago(p.updated_at)}`
        : 'Unavailable: no location was shared. Call the patient.');
      set('op-amb-detail', !a ? 'None assigned yet.' : `${E(a.plate)} · ${E(a.status)} · driver: ${E(a.driver || 'not recorded')}${a.phone ? ` · <a href="tel:${E(a.phone)}">call crew</a>` : ''} · `
        + (a.pos ? `${a.simulated ? '<span class="badge badge-sim">SIMULATED POSITION</span>' : '<span class="badge text-bg-success">CREW GPS</span>'} last position ${ago(a.at)}` : E(a.note)));
      set('op-hosp-detail', h ? `${E(h.name)}${h.phone ? ` · <a href="tel:${E(h.phone)}">${E(h.phone)}</a>` : ''}` : 'None chosen yet.');
      const dir = $('op-dir'); dir.classList.toggle('disabled', !pos);
      if (pos) dir.href = `https://www.openstreetmap.org/directions?to=${pos[0]},${pos[1]}`;
      const simRoute = sim && sim.leg;
      set('op-route-detail', simRoute ? `<span class="badge badge-sim">SIMULATED</span> ${(sim.leg.distance_m / 1000).toFixed(1)} km in total (${E(sim.routing_source)})`
        : route && route.coords ? `${(route.distance_m / 1000).toFixed(1)} km to the ${E(route.to)} · about ${Math.round(route.duration_s / 60)} min, estimate without traffic (${E(route.source)})`
        : E(sim && !sim.is_open ? 'The simulated journey has ended.' : (route && route.note) || 'Not available yet.'));
      if (!map) return;
      marker('patient', pos, App.icon('bi-person-fill', App.locationColor(p)), 'Patient', pos ? `<b>Patient</b><br>${E(p.label)}<br>Updated ${t(p.updated_at)}` : '');
      if (L_.acc && !(pos && p.accuracy_m)) { map.removeLayer(L_.acc); delete L_.acc; }
      if (pos && p.accuracy_m) { L_.acc = L_.acc || L.circle(pos, {weight: 1, fillOpacity: .08, radius: p.accuracy_m}).addTo(map); L_.acc.setLatLng(pos).setRadius(p.accuracy_m); }
      // a simulated journey draws its own ambulance, hospitals and routes
      marker('amb', !sim && a && a.pos, App.icon('bi-truck-front-fill', '#e8590c'), a ? a.plate + (a.simulated ? ' (SIMULATED)' : '') : '', a ? `<b>${E(a.plate)}</b><br>${E(a.status)}<br>Position ${t(a.at)}` : '');
      marker('hosp', !sim && h && h.pos, App.icon('bi-hospital-fill', '#1d4ed8'), h ? 'Hospital' : '', h ? `<b>${E(h.name)}</b>` : '');
      line('route', !sim && route && route.coords, route && route.to === 'hospital' ? '#1d4ed8' : '#e03131');
      (L_.nearby || []).forEach(m => map.removeLayer(m));
      L_.nearby = d.map.hospitals.filter(x => !h || x.name !== h.name).map(x => L.marker(x.pos, {icon: App.icon('bi-hospital', '#6b7280'), opacity: .8}).addTo(map).bindPopup(E(x.name)));
      if (!fitted && points().length) { fitted = true; fit(); }  // only once, so the operator's zoom is kept
    }
    async function loadRoute() {  // only when a position or the stage changed
      const a = d.map.ambulance, p = d.map.patient;
      const key = JSON.stringify([d.status, a && !a.simulated && a.pos && a.pos.map(x => x.toFixed(3)), p && p.latitude && p.latitude.toFixed(3), p && p.longitude && p.longitude.toFixed(3), a && a.plate]);
      if (key === routeKey) return;
      routeKey = key;
      try { const r = await fetch(o.route, {credentials: 'same-origin'}); route = r.ok ? await r.json() : {note: 'The route could not be loaded.'}; }
      catch (e) { route = {note: 'The route could not be loaded.'}; routeKey = ''; }
      drawMap();
    }

    // ------------------------------------------------------------ sections
    function render() {
      const s = d.statuses, st = [['Verification', s.verification], ['Operator decision', s.assessment], ['Response', s.response],
        ['Ambulance', s.assignment], ['Journey', s.journey], ['Request', s.completion]];
      set('sit-status', st.map(x => `<div class="col-6 col-md-4 col-xl-2"><div class="em-stat h-100"><dt>${x[0]}</dt><dd>${E(x[1])}</dd></div></div>`).join(''));
      set('sit-todo', d.active && d.verification_tasks.length ? `<div class="em-todo mt-2" role="note"><h3 class="h6 mb-1"><i class="bi bi-exclamation-triangle-fill" aria-hidden="true"></i> Still to check</h3><ul class="mb-0">${d.verification_tasks.map(x => `<li>${E(x)}</li>`).join('')}</ul></div>` : '');
      const acc = $('sit-accept'); if (acc) acc.classList.toggle('d-none', !!d.accepted);
      set('sit-priority', `<div><b>Now:</b> ${E(d.priority.current)} ${d.priority.by_operator ? '(set by an operator)' : '(set automatically)'}</div><div class="text-muted">Automatic check suggests: ${E(d.priority.suggested)}. Advice only.</div>`);
      set('sit-chat', d.conversation.length ? `<ol class="list-unstyled mb-0">${d.conversation.map(m => `<li class="em-msg ${m.patient ? 'em-msg-patient' : 'em-msg-staff'}"><b>${E(m.from)}</b>${m.patient ? ' (patient)' : ''}${m.question ? ' asked' : ''} · ${tm(m.at)}<br>${E(m.text)}${m.delivery.length ? `<div class="text-muted">${m.delivery.map(E).join(' · ')}</div>` : ''}</li>`).join('')}</ol>` : '<p class="text-muted mb-0">No messages yet.</p>');
      set('sit-progress', d.progress.map(x => `<li class="mb-1 ${x.at ? '' : 'text-muted'}"><i class="bi ${x.at ? 'bi-check-circle-fill text-success' : 'bi-circle'}" aria-hidden="true"></i> <span class="visually-hidden">${x.at ? 'Done:' : 'Not yet:'}</span> ${E(x.label)}${x.at ? ' · ' + tm(x.at) : ''}${x.simulated ? ' <span class="badge badge-sim">SIMULATED</span>' : ''}</li>`).join(''));
      set('sit-actions', d.actions.map(a => confirming === a.status
        ? `<button class="btn btn-sm btn-danger" data-do="${a.status}">Yes: ${E(a.label)}</button><button class="btn btn-sm btn-outline-secondary" data-no="1">Go back</button>`
        : `<button class="btn btn-sm ${a.status === 'cancelled' ? 'btn-outline-danger' : 'btn-primary'}" data-ask="${a.status}">${E(a.label)}</button>`).join('') || '<span class="small text-muted">No step to record now.</span>');
      set('sit-recs', d.recommendations.map(r => `<li class="list-group-item"><b>${E(r.name)}</b>${r.distance_km != null ? ` · ${r.distance_km} km in a straight line` : ''}<br>Services on record: ${E(r.services.join(', ') || 'none')}<br><span class="text-muted">Beds: ${E(r.capacity)}${r.why.length ? '. Why: ' + r.why.map(E).join(', ') : ''}</span>${$('dsp-hospital') ? `<br><button type="button" class="btn btn-sm btn-outline-primary mt-1" data-hosp="${r.id}">Choose ${E(r.name)}</button>` : ''}</li>`).join('') || '<li class="list-group-item text-muted">No recommendation. Choose a hospital yourself.</li>');
      set('sit-events', d.events.map(e => `<li class="mb-2"><span class="text-muted">${tm(e.at)}</span> · <b>${E(e.by)}</b><br>${E(e.note || e.status)}</li>`).join('') || '<li>Nothing yet.</li>');
      set('sit-decisions', d.decisions.map(x => `<li><b>${E(x.label)}</b> · ${E(x.by)} · ${tm(x.at)}<br>${E(x.reason)}${x.notes ? '<br>Notes: ' + E(x.notes) : ''}${x.evidence.length ? '<br>Reviewed: ' + x.evidence.map(E).join(', ') : ''}</li>`).join('') || '<li>None.</li>');
      set('sit-notes', d.notifications.map(n => `<li>${tm(n.at)} · ${E(n.channel)} to ${E(n.to)}: ${E(n.title)} - <b>${E(n.status)}</b>${n.error ? ' ' + E(n.error) : ''}</li>`).join('') || '<li>None.</li>');
    }
    async function refresh() {
      const r = await fetch(o.feed, {credentials: 'same-origin'});
      if (!r.ok) { $('sit-live').textContent = 'could not update'; throw new Error('feed'); }
      const prev = d; d = await r.json(); render(); drawMap(); loadRoute();
      if (prev) {  // tell screen-reader users about important changes only, once each
        const news = [];
        if (prev.status !== d.status) news.push(`Response is now: ${d.statuses.response}.`);
        const n = d.conversation.filter(m => m.patient).length;
        if (seen !== null && n > seen) news.push('New message from the patient.');
        seen = n;
        if (news.length) announce(news.join(' '));
      } else seen = d.conversation.filter(m => m.patient).length;
    }

    // ------------------------------------------------------------ actions
    const say = (id, text, ok) => { const el = $(id); el.textContent = text; el.className = 'mt-1 fw-semibold ' + (ok ? 'text-success' : 'text-danger'); };
    $('sit-actions').onclick = async ev => {
      const b = ev.target.closest('button'); if (!b) return;
      if (b.dataset.ask) { confirming = b.dataset.ask; render(); return $('sit-actions').querySelector('[data-do]').focus(); }
      if (b.dataset.no) { const was = confirming; confirming = null; render(); const back = $('sit-actions').querySelector(`[data-ask="${was}"]`); return back && back.focus(); }
      b.disabled = true;
      try {
        await call('status/', {status: b.dataset.do, note: $('sit-note').value});
        $('sit-note').value = ''; say('sit-act-state', 'Saved.', true);
      } catch (e) { say('sit-act-state', 'NOT SAVED: ' + e.message, false); }
      confirming = null; $('sit-actions')._h = null; refresh().catch(() => render()); if (jm) jm.refresh(); $('sit-note').focus();
    };
    if ($('sit-note-btn')) $('sit-note-btn').onclick = async ev => {
      const b = ev.currentTarget; b.disabled = true;
      try { await call('note/', {text: $('sit-note').value}); $('sit-note').value = ''; say('sit-act-state', 'Note saved.', true); refresh().catch(() => {}); }
      catch (e) { say('sit-act-state', 'NOT SAVED: ' + e.message, false); $('sit-note').focus(); } finally { b.disabled = false; }
    };
    if ($('sit-msg')) $('sit-msg').onsubmit = async ev => {
      ev.preventDefault(); const b = ev.target.querySelector('button'); b.disabled = true;
      try { await call('message/', {text: $('sit-text').value}); $('sit-text').value = ''; say('sit-msg-state', 'Saved and sent to the patient\'s app.', true); refresh().catch(() => {}); }
      catch (e) { say('sit-msg-state', 'NOT SENT: ' + e.message, false); $('sit-text').focus(); } finally { b.disabled = false; }
    };
    $('sit-recs').onclick = ev => {
      const b = ev.target.closest('[data-hosp]'), sel = $('dsp-hospital'); if (!b || !sel) return;
      sel.value = b.dataset.hosp; if (sel.onchange) sel.onchange(); $('dispatch-panel').scrollIntoView({behavior: 'smooth'});
    };
    $('op-zoom').onclick = () => { const p = d && d.map.patient; if (map && p && p.latitude != null) map.setView([p.latitude, p.longitude], 17); };
    $('op-amb').onclick = () => { const s = jm && jm.state, pos = s ? s.position : d && d.map.ambulance && d.map.ambulance.pos; if (map && pos) map.setView(pos, 16); };
    $('op-fit').onclick = () => { if (map && d) fit(); };
    startMap();
    App.live(refresh, {interval: 5000, slowInterval: 10000,
      onStatus: s => { $('sit-live').textContent = s === 'live' ? 'live updates' : 'updating every few seconds'; }});
  }};
})();
