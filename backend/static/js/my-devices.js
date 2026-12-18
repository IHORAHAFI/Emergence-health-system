// Patient "My devices" page. Everything shown comes from /api/devices/; a device is only called "Receiving data"
// when the server really received a reading recently.
(function () {
  const $ = id => document.getElementById(id), E = App.esc;
  const QKEY = 'pending-device-readings';
  const t = s => new Date(s).toLocaleString([], {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit'});
  let data = null, ble = null;

  async function api(path, method = 'GET', body) {
    const r = await fetch('/api/' + path, {method, credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', 'X-CSRFToken': App.csrf()}, body: body ? JSON.stringify(body) : undefined});
    const d = r.status === 204 ? {} : await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error([].concat(d.detail || Object.values(d)[0] || 'Something went wrong.').join(' ')), {status: r.status});
    return d;
  }
  const say = (id, text, ok) => { $(id).innerHTML = text ? `<div class="alert alert-${ok ? 'success' : 'danger'} py-2 mb-0">${E(text)}</div>` : ''; };

  function render() {
    $('dev-consent-state').textContent = data.consent ? 'On: your readings are shared.' : 'Off: readings are not sent.';
    $('dev-consent-on').classList.toggle('d-none', data.consent);
    $('dev-consent-off').classList.toggle('d-none', !data.consent);
    const own = data.devices.filter(d => d.state !== 'simulated'), demo = data.devices.filter(d => d.state === 'simulated');
    const card = d => {
      const LIGHT = {VALID: ['success', 'OK'], INVALID: ['danger', 'Invalid'], NOT_CONNECTED: ['warning', 'Not connected']};
      const lights = d.sensors && d.sensors.length ? `<div class="d-flex flex-wrap gap-2 mt-2">${d.sensors.map(s => {
        const [c, word] = s.abnormal ? ['danger', 'Abnormal'] : (LIGHT[s.status] || ['secondary', s.status]);
        return `<div class="border rounded px-2 py-1 border-${c}"><i class="bi bi-circle-fill text-${c}" style="font-size:.65rem" aria-hidden="true"></i>
          <b>${E(s.label)}</b> ${s.value != null ? `<b>${E(s.value)}</b> ${E(s.unit)}` : '--'} <span class="badge text-bg-${c}">${word}</span>
          <div class="small text-muted">${E(s.note)}</div></div>`; }).join('')}</div>` : '';
      const vals = lights ? '' : d.latest ? d.latest.values.map(v => `${E(v.label)} <b>${E(v.value)}</b> ${E(v.unit)}`).join(' · ') : 'No reading yet';
      const btn = d.state === 'simulated' ? '' : d.kind === 'usb' ? `<button class="btn btn-sm btn-outline-danger" data-unpair="${E(d.identifier)}">Remove ${E(d.name)}</button>`
        : d.connected ? `<button class="btn btn-sm btn-outline-danger" data-bt="${d.id}" data-on="0">Disconnect ${E(d.name)}</button>`
        : `<button class="btn btn-sm btn-outline-primary" data-bt="${d.id}" data-on="1">Reconnect ${E(d.name)}</button>`;
      return `<li class="border rounded p-3 mb-2"><div class="d-flex flex-wrap justify-content-between gap-2"><div>
        <b>${E(d.type)}</b> ${d.simulated ? '<span class="badge badge-sim">SIMULATED</span>' : ''}<br>Device: ${E(d.name)} (${E(d.identifier)})</div>${btn}</div>
        <div class="mt-1"><span class="badge text-bg-${d.state === 'receiving' ? 'success' : d.state === 'disconnected' ? 'secondary' : 'warning'}">${E(d.state_display)}</span></div>
        ${lights}<div class="mt-1">${vals}${d.latest ? `${vals ? ' · ' : ''}${E(d.latest.source)} · last reading ${t(d.latest.at)}` : ''}</div>
        <div class="text-muted">${d.readings_sent} reading${d.readings_sent === 1 ? '' : 's'} sent${d.battery != null ? ` · battery ${d.battery}%` : ''}${d.errors && d.errors.length ? ` · <span class="text-danger">sensor problem: ${d.errors.map(E).join(', ')}</span>` : ''}</div></li>`;
    };
    $('dev-list').innerHTML = (own.map(card).join('') || '<li>No devices yet.</li>')
      + (demo.length ? `<li><details class="mt-2"><summary>Demo devices (${demo.length}, SIMULATED)</summary><ul class="list-unstyled mt-2">${demo.map(card).join('')}</ul></details></li>` : '');
    if ($('dev-hist')) $('dev-hist').innerHTML = data.history.sort((a, b) => b.at.localeCompare(a.at)).slice(0, 40).map(r =>
      `<tr><td>${t(r.at)}</td><td>${r.values.map(v => `${E(v.label)} ${E(v.value)} ${E(v.unit)}`).join(', ')}</td><td>${E(r.device)}</td><td>${E(r.source)}</td></tr>`).join('')
      || '<tr><td colspan="4">No readings yet.</td></tr>';
    if (data.pairing && !$('dev-pair-out').dataset.code) $('dev-pair-out').innerHTML = `<p class="mt-2">Waiting for board ${E(data.pairing.device_id)} to pair (code valid until ${t(data.pairing.expires)}).</p>`;
    queueNote();
  }
  // ------------------------------------------------ virtual devices (SIMULATED), same engine and card as the admin simulator
  const ICON = {thermometer: 'bi-thermometer-half', pulse_oximeter: 'bi-lungs', blood_pressure: 'bi-activity', heart_rate: 'bi-heart-pulse', respiratory: 'bi-wind'};
  const ago = s => { const m = Math.max(0, Math.round((Date.now() - new Date(s)) / 60000)); return m < 1 ? 'just now' : m < 60 ? `${m} min` : t(s); };
  function renderVirtual() {
    const v = data.virtual, sel = $('vk-scenario');
    if (!sel.options.length) sel.innerHTML = Object.entries(v.scenarios).map(([k, l]) => `<option value="${E(k)}">${E(l)}</option>`).join('');
    if (v.running && document.activeElement !== sel) sel.value = v.scenario;
    $('vk-start').innerHTML = v.running ? '<i class="bi bi-arrow-repeat" aria-hidden="true"></i> Restart' : '<i class="bi bi-play-fill" aria-hidden="true"></i> Start';
    $('vk-stop').classList.toggle('d-none', !v.running);
    const html = !v.running ? '' : v.devices.map(d => {
      const st = {connected: d.last_sent_at ? ['text-success', 'Receiving data'] : ['text-success', 'Connected'], disconnected: ['text-danger', 'Disconnected'],
                  off: ['text-muted', 'Switched off'], battery_empty: ['text-danger', 'Battery empty']}[d.state] || ['text-muted', d.state];
      const main = d.values[0], rest = d.values.slice(1);
      return `<div class="col-sm-6 col-lg-4"><section class="card p-3 h-100" aria-label="${E(d.name)}, simulated">
        <div class="d-flex gap-2 align-items-center"><span class="kpi-chip" aria-hidden="true"><i class="bi ${ICON[d.kind] || 'bi-cpu'}"></i></span>
          <div><div class="fw-bold">${E(d.name)}</div><div class="text-muted small">${E(d.device_id)}${d.last_sent_at ? ' · ' + ago(d.last_sent_at) : ''}</div></div></div>
        <div class="mt-2"><span class="fs-3 fw-bold">${main ? E(main.value) : '--'}</span> <span class="text-muted">${main ? E(main.unit) : ''}</span>${rest.map(x => ` <span class="text-muted">· ${E(x.value)} ${E(x.unit)}</span>`).join('')}</div>
        <div class="${st[0]} fw-semibold"><i class="bi bi-circle-fill" style="font-size:.6rem" aria-hidden="true"></i> ${st[1]}</div>
        <div class="d-flex justify-content-between text-muted small mt-1"><span>${d.last_sent_at ? new Date(d.last_sent_at).toLocaleTimeString() : 'no data yet'}</span><span>${d.transmissions} sent</span></div>
        <div class="d-flex align-items-center gap-2 mt-1"><div class="batt flex-grow-1 ${d.battery < 20 ? 'low' : ''}" role="img" aria-label="Battery ${d.battery}%"><span style="width:${d.battery}%"></span></div><span class="small text-muted">${d.battery}%</span></div>
        ${d.error ? `<div class="text-danger small mt-1">${E(d.error)}</div>` : ''}
        <div class="d-flex flex-wrap gap-2 mt-2">
          ${d.connected ? `<button class="btn btn-sm btn-outline-secondary" data-vd="${d.id}" data-a="disconnect"><i class="bi bi-plug" aria-hidden="true"></i> Disconnect</button>` : `<button class="btn btn-sm btn-outline-primary" data-vd="${d.id}" data-a="connect"><i class="bi bi-plug-fill" aria-hidden="true"></i> Connect</button>`}
          ${d.enabled ? `<button class="btn btn-sm btn-light" data-vd="${d.id}" data-a="disable"><i class="bi bi-power" aria-hidden="true"></i><span class="visually-hidden">Switch off ${E(d.name)}</span></button>` : `<button class="btn btn-sm btn-light" data-vd="${d.id}" data-a="enable"><i class="bi bi-power" aria-hidden="true"></i> On</button>`}
          ${d.battery < 100 ? `<button class="btn btn-sm btn-light" data-vd="${d.id}" data-a="recharge"><i class="bi bi-battery-charging" aria-hidden="true"></i><span class="visually-hidden">Recharge ${E(d.name)}</span></button>` : ''}
        </div></section></div>`;
    }).join('');
    if ($('vk-cards')._h !== html && !$('vk-cards').contains(document.activeElement)) { $('vk-cards').innerHTML = html; $('vk-cards')._h = html; }
  }
  $('vk-start').onclick = async () => { try { data.virtual = await api('devices/virtual/', 'POST', {action: 'start', scenario: $('vk-scenario').value}); say('vk-msg', 'Virtual devices are sending SIMULATED values.', true); renderVirtual(); } catch (e) { say('vk-msg', e.message); } };
  $('vk-stop').onclick = async () => { try { data.virtual = await api('devices/virtual/', 'POST', {action: 'stop'}); say('vk-msg', 'Virtual devices stopped. Their values stay in your history, marked SIMULATED.', true); renderVirtual(); } catch (e) { say('vk-msg', e.message); } };
  $('vk-cards').onclick = async ev => {
    const b = ev.target.closest('[data-vd]'); if (!b) return;
    b.disabled = true;
    try { data.virtual = await api(`devices/virtual/${b.dataset.vd}/`, 'POST', {action: b.dataset.a}); $('vk-cards')._h = null; b.blur(); renderVirtual(); }
    catch (e) { say('vk-msg', e.message); b.disabled = false; }
  };

  const graphs = window.VitalsCharts ? VitalsCharts.attach($('vc-box')) : null;
  async function refresh() { data = await api('devices/'); render(); renderVirtual(); if (graphs) graphs.update(data.series); }

  // ------------------------------------------------ consent
  $('dev-consent-on').onclick = async () => { try { await api('home-monitoring/consent/', 'POST'); say('dev-consent-msg', 'Sharing is on.', true); await refresh(); } catch (e) { say('dev-consent-msg', e.message); } };
  $('dev-consent-off').onclick = async () => {
    if (!confirm('Stop sharing readings? Readings already saved stay in your medical record.')) return;
    try { await api('home-monitoring/consent/', 'DELETE'); say('dev-consent-msg', 'Sharing stopped. New readings will not be sent.', true); await refresh(); } catch (e) { say('dev-consent-msg', e.message); }
  };

  // ------------------------------------------------ device list buttons
  $('dev-list').onclick = async ev => {
    const b = ev.target.closest('button'); if (!b) return;
    b.disabled = true;
    try {
      if (b.dataset.unpair) {
        if (!confirm('Remove this board from your account? Its saved readings stay.')) { b.disabled = false; return; }
        await api(`devices/usb/${encodeURIComponent(b.dataset.unpair)}/`, 'DELETE'); say('dev-msg', 'Board removed.', true);
      } else {
        await api(`devices/bluetooth/${b.dataset.bt}/`, 'POST', {connected: b.dataset.on === '1'});
        say('dev-msg', b.dataset.on === '1' ? 'Device allowed again. Connect it below to send readings.' : 'Device disconnected. It cannot send readings now.', true);
        if (b.dataset.on === '0' && ble) { ble.disconnect(); ble = null; }
      }
      await refresh();
    } catch (e) { say('dev-msg', e.message); b.disabled = false; }
  };

  // ------------------------------------------------ Bluetooth: connect, register, send every reading
  const queue = () => { try { return JSON.parse(localStorage.getItem(QKEY) || '[]'); } catch (e) { return []; } };
  const saveQueue = q => { try { localStorage.setItem(QKEY, JSON.stringify(q)); } catch (e) { /* private mode */ } };
  function queueNote() { const n = queue().length; $('dev-queue').textContent = n ? `${n} reading${n === 1 ? '' : 's'} waiting to be sent (no connection).` : ''; }
  async function send(item) {
    try { await api('home-monitoring/readings/', 'POST', item); return 'sent'; }
    catch (e) { return e.status ? 'refused:' + e.message : 'offline'; }  // no status = network problem: keep it
  }
  async function flush() {
    const q = queue(), left = [];
    for (const item of q) if ((await send(item)) === 'offline') left.push(item);
    saveQueue(left); queueNote();
    if (q.length !== left.length) refresh().catch(() => {});
  }
  $('dev-ble').onclick = async () => {
    const kind = $('dev-kind').value, state = $('dev-ble-state');
    const c = await BleHealth.check();
    if (!c.ok) { state.textContent = c.message; return; }
    if (data && !data.consent) { state.textContent = 'Switch on "Share my readings" first.'; return; }
    try {
      if (ble) ble.disconnect();
      ble = await BleHealth.connect(kind, {
        onStatus: async (s, device, extra) => {
          if (s === 'connected') {
            try {
              await api('devices/bluetooth/', 'POST', {device: {device_identifier: device.id, kind, name: device.name || BleHealth.PROFILES[kind].label}});
              state.textContent = `Connected to ${device.name || 'the device'}${extra && extra.battery != null ? ` (battery ${extra.battery}%)` : ''}. Take a measurement.`;
              refresh().catch(() => {});
            } catch (e) { state.textContent = 'Could not register the device: ' + e.message; }
          } else state.textContent = {connecting: 'Connecting...', reconnecting: 'Connection lost, trying again...', disconnected: 'The device disconnected.', closed: 'Disconnected.'}[s] || s;
        },
        onReading: async (values, device) => {
          const item = {...values, measured_at: new Date().toISOString(), device: {device_identifier: device.id, kind, name: device.name || BleHealth.PROFILES[kind].label}};
          const r = await send(item);
          if (r === 'offline') { saveQueue([...queue(), item]); queueNote(); state.textContent = 'No connection: the reading is kept and will be sent later.'; }
          else if (r.startsWith('refused:')) state.textContent = 'Reading not saved: ' + r.slice(8);
          else { state.textContent = 'Reading sent.'; refresh().catch(() => {}); }
        }});
    } catch (e) { state.textContent = e.name === 'NotFoundError' ? 'No device was chosen.' : 'Could not connect: ' + e.message; }
  };

  // ------------------------------------------------ USB board pairing
  $('dev-pair').onsubmit = async ev => {
    ev.preventDefault();
    try {
      const d = await api('devices/usb/pair/', 'POST', {device_id: $('dev-usb-id').value});
      $('dev-pair-out').dataset.code = '1';
      $('dev-pair-out').innerHTML = `<div class="alert alert-info mt-2 mb-0"><p class="mb-1">Your pairing code: <b class="fs-4" style="letter-spacing:.2em">${E(d.code)}</b> (valid 10 minutes)</p>
        <p class="mb-1">On the computer the board is plugged into, run:</p><code>${E(d.command)}</code>
        <p class="mb-0 mt-1">The board appears in "My devices" as soon as it sends data.</p></div>`;
    } catch (e) { $('dev-pair-out').innerHTML = `<div class="alert alert-danger mt-2 mb-0">${E(e.message)}</div>`; }
  };

  window.addEventListener('online', flush);
  App.live(async () => { await refresh(); if (navigator.onLine && queue().length) flush(); }, {interval: 5000, slowInterval: 10000});
})();
