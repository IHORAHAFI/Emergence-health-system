// Patient: "Start my test" - choose how to measure a handled test request, then measure.
// Methods and devices come from /api/tests/<ref>/method/ (the server decides what can really measure each test).
(function () {
  window.TestMethod = {attach(ref) {
    const $ = id => document.getElementById(id), E = App.esc, box = $('tm-box');
    const base = `/api/tests/${encodeURIComponent(ref)}/`;
    let d = null, ble = null;
    async function api(path, method = 'GET', body) {
      const r = await fetch(base + path, {method, credentials: 'same-origin', body: body ? JSON.stringify(body) : undefined,
        headers: {'Content-Type': 'application/json', 'X-CSRFToken': App.csrf()}});
      const x = await r.json().catch(() => ({}));
      if (!r.ok) throw Object.assign(new Error([].concat(x.detail || Object.values(x)[0] || 'Something went wrong.').join(' ')), {status: r.status});
      return x;
    }
    const msg = (t, ok) => { $('tm-msg').innerHTML = t ? `<div class="alert alert-${ok ? 'success' : 'danger'} py-2 mb-0">${E(t)}</div>` : ''; };
    const FIELDS = {temperature: [['temperature_c', 'Temperature (°C)', 34, 42, 0.1]],
                    blood_pressure: [['systolic_mmhg', 'Systolic (top number)', 60, 250, 1], ['diastolic_mmhg', 'Diastolic (bottom number)', 35, 150, 1]],
                    respiratory: [['respiratory_rate', 'Breaths per minute', 5, 60, 1]]};

    function render() {
      const w = d.workflow, open = ['accepted', 'testing'].includes(d.status);
      box.classList.toggle('d-none', !open && !w.method);
      $('tm-stage').innerHTML = `<span class="badge text-bg-dark">${E(w.stage.replaceAll('_', ' '))}</span> ${E(w.stage_text)}`;
      if (!open) { $('tm-choose').innerHTML = ''; $('tm-run').innerHTML = w.method ? `<p class="mb-0">Method used: ${E(w.method_label)}.</p>` : ''; return; }
      const tests = w.tests.map(t => `<li><b>${E(t.label)}</b>: ${t.devices.length ? 'your device: ' + t.devices.map(x => E(x.name)).join(', ') : '<span class="text-muted">' + E(t.note) + '</span>'}</li>`).join('');
      $('tm-choose').innerHTML = `<ul class="mb-2">${tests}</ul><fieldset><legend class="form-label fs-6">How do you want to measure?</legend>`
        + w.methods.filter(m => m.available).map(m => `<label class="d-block border rounded p-2 mb-1 ${m.available ? '' : 'em-disabled'}"><input type="radio" name="tm-m" value="${m.code}" ${m.available ? '' : 'disabled'} ${w.method === m.code ? 'checked' : ''}>
            ${E(m.label)} <span class="badge text-bg-secondary">${E(m.source)}</span>${m.available ? '' : ' <span class="visually-hidden">Not available.</span><span class="small"> (not possible for this test)</span>'}
            ${m.app_only ? '<br><span class="small text-muted">Only in the mobile app (needs the phone camera and flashlight).</span>' : ''}</label>`).join('')
        + `</fieldset>${physicalDevices(w)}<button type="button" class="btn btn-primary mt-2" id="tm-go"></button>`;
      $('tm-go').onclick = choose;
      const label = () => {
        const m = (box.querySelector('[name=tm-m]:checked') || {}).value;
        $('tm-go').innerHTML = m === 'simulated' ? '<i class="bi bi-play-circle" aria-hidden="true"></i> Start Simulation'
          : (w.method ? 'Switch to this method' : 'Use this method');
      };
      box.querySelectorAll('[name=tm-m]').forEach(r => r.addEventListener('change', label));
      label();
      runPanel(w);
    }
    function physicalDevices(w) {
      const all = w.tests.flatMap(t => t.devices).filter((x, i, a) => a.findIndex(y => y.id === x.id) === i);
      if (all.length < 2) return '';
      return `<label class="form-label mt-2" for="tm-dev">Which device?</label><select id="tm-dev" class="form-select">${all.map(x => `<option value="${E(x.id)}" ${w.method_device === x.id ? 'selected' : ''}>${E(x.name)} (${E(x.type)})</option>`).join('')}</select>`;
    }
    async function choose() {
      const m = (box.querySelector('[name=tm-m]:checked') || {}).value;
      if (!m) return msg('Choose a method first.');
      if (m === 'phone') return msg('Open this request in the mobile app to use the phone camera.');
      try {
        d = await api('method/', 'POST', {method: m, device: $('tm-dev') ? $('tm-dev').value : ''});
        if (m === 'simulated') { location.href = `/patient/tests/${encodeURIComponent(ref)}/devices/`; return; }  // IoT devices page
        msg('Method chosen. Follow the steps below.', true); render();
      }
      catch (e) { msg(e.message); }
    }
    function runPanel(w) {
      const run = $('tm-run');
      if (!w.method) { run.innerHTML = ''; return; }
      if (w.last_failure) run.dataset.fail = w.last_failure;
      let h = `<h3 class="h6 mt-3">Measure now: ${E(w.method_label)}</h3>`;
      if (w.last_failure) h += `<div class="alert alert-warning py-2">The last attempt failed: ${E(w.last_failure)}. You can try again or choose another method above.</div>`;
      if (w.method === 'manual') {
        const fs = d.tests.filter(t => FIELDS[t]).flatMap(t => FIELDS[t]);
        h += `<p>Measure with your own instrument, then type exactly what it shows. This is saved as MANUAL ENTRY, not a sensor reading.</p><form id="tm-manual" class="row g-2">`
          + fs.map(f => `<div class="col-sm-4"><label class="form-label" for="tm-${f[0]}">${f[1]}</label><input id="tm-${f[0]}" name="${f[0]}" type="number" step="${f[4]}" min="${f[2]}" max="${f[3]}" class="form-control" required></div>`).join('')
          + '<div class="col-12"><button class="btn btn-primary">START TEST: send my values</button></div></form>';
      } else if (w.method === 'physical') {
        h += w.method_device.startsWith('usb-')
          ? '<p>Your USB board is sending. Keep it plugged in with the bridge running; the reading appears below automatically.</p>'
          : `<p>Turn your device on and keep it close, then press START TEST and take the measurement. Works in Chrome or Edge.</p>
             <button type="button" class="btn btn-primary" id="tm-ble">START TEST</button> <span id="tm-ble-state" role="status" class="ms-2"></span>`;
      } else if (w.method === 'simulated') {
        h += `<p>Virtual simulation: connect the required virtual IoT devices, then press Start Test. The values are <b>SIMULATED</b> demonstration data, not measurements of your body.</p>
          <a class="btn btn-primary" href="/patient/tests/${encodeURIComponent(ref)}/devices/"><i class="bi bi-cpu" aria-hidden="true"></i> Open IoT devices</a>`;
      } else if (w.method === 'phone') {
        h += '<p>Open this request in the mobile app and follow the camera steps there.</p>';
      }
      if (run._h !== h) { run.innerHTML = h; run._h = h; bindRun(w); }
    }
    function bindRun(w) {
      const f = $('tm-manual');
      if (f) f.onsubmit = async ev => {
        ev.preventDefault();
        const body = {source: 'manual'};
        new FormData(f).forEach((v, k) => { body[k] = Number(v); });
        try { await api('readings/', 'POST', body); msg('Values sent to the medical team.', true); f.reset(); refresh(); }
        catch (e) { msg(e.message); }
      };
      const b = $('tm-ble');
      if (b) b.onclick = async () => {
        const st = $('tm-ble-state'), dev = (w.tests.flatMap(t => t.devices).find(x => x.id === w.method_device) || {});
        const kind = {'Heart rate sensor': 'heart_rate', 'Digital thermometer': 'thermometer', 'Pulse oximeter': 'pulse_oximeter', 'Blood pressure monitor': 'blood_pressure'}[dev.type];
        const c = await BleHealth.check();
        if (!c.ok || !kind) { st.textContent = c.ok ? 'This device cannot be read in the browser. Use the mobile app.' : c.message; return; }
        try {
          if (ble) ble.disconnect();
          ble = await BleHealth.connect(kind, {
            onStatus: async (s) => {
              st.textContent = {connecting: 'Connecting...', connected: 'Connected. Take the measurement now.', reconnecting: 'Connection lost, retrying...'}[s] || s;
              if (s === 'disconnected') { st.textContent = 'The device disconnected. Press START TEST to try again.'; api('failure/', 'POST', {reason: 'Bluetooth device disconnected before a reading arrived'}).then(x => { d = x; render(); }).catch(() => {}); }
            },
            onReading: async (values, device) => {
              try { await api('readings/', 'POST', {...values, source: 'bluetooth', device: {device_identifier: device.id, kind, name: device.name || dev.name}}); st.textContent = 'Reading sent.'; refresh(); }
              catch (e) { st.textContent = 'Reading not saved: ' + e.message; }
            }});
        } catch (e) { st.textContent = e.name === 'NotFoundError' ? 'No device was chosen.' : 'Could not connect: ' + e.message; }
      };
    }
    async function refresh() {
      const keep = box.querySelector('[name=tm-m]:checked');
      d = await api('method/');
      if (keep && box.contains(document.activeElement)) return;  // never redraw under the patient's hand
      render();
    }
    App.live(refresh, {interval: 5000, slowInterval: 10000});
  }};
})();
