// Vital-sign graphs: one small line chart per measurement (each has its own unit - never two scales on one chart).
// Points show where each value came from by SHAPE as well as in the tooltip, so the source is never colour-only:
//   ● MEASURED (device)   ▲ SIMULATED   ■ MANUAL   ◆ PHONE ESTIMATE
// Colours: reference palette slot 1 (blue) and slot 2 (orange, blood pressure diastolic) - light and dark steps.
(function () {
  const dark = () => document.documentElement.dataset.bsTheme === 'dark';
  const C = () => dark() ? {s1: '#338ced', s2: '#e76624', text: '#9c9c9c', grid: 'rgba(239,239,239,.10)', surface: '#191919'}
                         : {s1: '#257de0', s2: '#f47230', text: '#666666', grid: 'rgba(25,25,25,.08)', surface: '#ffffff'};
  const SHAPE = {MEASURED: 'circle', SIMULATED: 'triangle', MANUAL_ENTRY: 'rect', MANUAL: 'rect', PHONE_ESTIMATE: 'rectRot', ESTIMATED: 'rectRot'};
  const NAME = {MEASURED: 'measured by a device', SIMULATED: 'SIMULATED (not a real measurement)', MANUAL_ENTRY: 'typed in by hand',
                MANUAL: 'typed in by hand', PHONE_ESTIMATE: 'phone camera estimate', ESTIMATED: 'phone camera estimate'};
  const CHARTS = [
    {key: 'hr', title: 'Heart rate', unit: 'bpm', series: [['heart_rate_bpm', 'Heart rate']]},
    {key: 'spo2', title: 'Oxygen saturation (SpO2)', unit: '%', series: [['spo2_pct', 'SpO2']]},
    {key: 'temp', title: 'Body temperature', unit: '°C', series: [['temperature_c', 'Temperature']]},
    {key: 'bp', title: 'Blood pressure', unit: 'mmHg', series: [['systolic_mmhg', 'Systolic'], ['diastolic_mmhg', 'Diastolic']]},
    {key: 'rr', title: 'Breathing rate', unit: 'breaths/min', series: [['respiratory_rate', 'Breathing rate']]},
  ];
  const fmt = s => new Date(s).toLocaleString([], {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});

  function build(container) {
    container.innerHTML = `<p class="small text-muted mb-2" id="vc-key">Point shape shows the source:
      ● measured by a device · ▲ SIMULATED · ■ typed in by hand · ◆ phone camera estimate. Hover or tap a point for the exact value and time.</p>
      <div class="row g-3">${CHARTS.map(c => `<div class="col-md-6 d-none" data-vc="${c.key}"><figure class="border rounded p-2 mb-0">
        <figcaption class="fw-semibold small mb-1">${c.title} <span class="text-muted fw-normal">(${c.unit})</span><span class="float-end text-muted fw-normal" data-vc-last></span></figcaption>
        <div style="height:190px"><canvas role="img" aria-label="${c.title} over time"></canvas></div></figure></div>`).join('')}</div>
      <p class="text-muted mb-0 d-none" data-vc-empty>No readings yet. Connect a device or start virtual devices.</p>`;
    return {charts: {}, container};
  }

  function render(state, rows) {
    const col = C();
    let any = false;
    for (const c of CHARTS) {
      const pts = rows.filter(r => c.series.some(([f]) => r[f] != null));
      const box = state.container.querySelector(`[data-vc="${c.key}"]`);
      box.classList.toggle('d-none', !pts.length);
      if (!pts.length) continue;
      any = true;
      const last = pts[pts.length - 1];
      box.querySelector('[data-vc-last]').textContent = 'last ' + c.series.map(([f]) => last[f]).filter(v => v != null).join('/') + ' ' + c.unit;
      const labels = pts.map(r => fmt(r.at));
      const datasets = c.series.map(([f, label], i) => ({
        label, data: pts.map(r => r[f] ?? null), spanGaps: true,
        borderColor: i ? col.s2 : col.s1, backgroundColor: i ? col.s2 : col.s1, borderWidth: 2, tension: .25,
        pointRadius: 4, pointHoverRadius: 7, pointHitRadius: 12, pointBorderColor: col.surface, pointBorderWidth: 2,
        pointStyle: pts.map(r => SHAPE[r.source] || 'circle')}));
      const prev = state.charts[c.key];
      if (prev) { prev.data.labels = labels; prev.data.datasets.forEach((d, i) => Object.assign(d, datasets[i])); prev._rows = pts; prev.update('none'); continue; }
      const chart = new Chart(box.querySelector('canvas'), {type: 'line', data: {labels, datasets},
        options: {responsive: true, maintainAspectRatio: false, animation: false, interaction: {mode: 'index', intersect: false},
          plugins: {legend: {display: c.series.length > 1, position: 'bottom', labels: {color: col.text, boxWidth: 12, usePointStyle: true}},
            tooltip: {callbacks: {
              title: items => fmt(chart._rows[items[0].dataIndex].at),
              label: item => `${item.dataset.label}: ${item.formattedValue} ${c.unit}`,
              footer: items => { const r = chart._rows[items[0].dataIndex]; return `Source: ${NAME[r.source] || r.source}${r.device ? '\nDevice: ' + r.device : ''}`; }}}},
          scales: {x: {ticks: {color: col.text, maxTicksLimit: 5, maxRotation: 0}, grid: {display: false}},
                   y: {ticks: {color: col.text, maxTicksLimit: 5}, grid: {color: col.grid}, border: {display: false}}}}});
      chart._rows = pts;
      state.charts[c.key] = chart;
    }
    state.container.querySelector('[data-vc-empty]').classList.toggle('d-none', any);
  }

  window.VitalsCharts = {
    // Drawn from data the page already has (My devices); call update(rows) on every refresh.
    attach(container) { const s = build(container); return {update: rows => window.Chart ? render(s, rows || []) : null}; },
    // Fetches its own data (staff patient page): url returns {series: [...]}; refreshed live, polling as fallback.
    fetching(container, url) {
      const s = build(container);
      App.live(async () => { const r = await fetch(url, {credentials: 'same-origin'}); if (r.ok && window.Chart) render(s, (await r.json()).series); },
               {interval: 10000, slowInterval: 20000});
    },
  };
})();
