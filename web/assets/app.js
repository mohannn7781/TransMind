const $ = (s) => document.querySelector(s);
let routes = [];
let selectedLevel = null;
const crowdClass = (level) => `crowd-${level.toLowerCase()}`;
async function api(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Something went wrong.');
  return data;
}
async function loadRoutes() {
  routes = await api('/api/routes');
  $('#route-select').innerHTML = routes.map(r => `<option value="${r.route_id}">${r.route_id} · ${r.name}</option>`).join('');
  updateStops();
}
function updateStops() {
  const route = routes.find(r => r.route_id === $('#route-select').value);
  $('#stop-select').innerHTML = route.stops.map(s => `<option value="${s.stop_id}">${s.name}</option>`).join('');
  selectedLevel = null;
  document.querySelectorAll('.crowd-options button').forEach(b => b.classList.remove('selected'));
  $('#send-report').disabled = true;
  loadPrediction();
}
async function loadPrediction() {
  if (!$('#route-select').value || !$('#stop-select').value) return;
  const target = $('#prediction');
  target.innerHTML = '<div class="loading"><span class="spinner"></span> Updating your ride…</div>';
  try {
    const p = await api(`/api/predict?route_id=${encodeURIComponent($('#route-select').value)}&stop_id=${encodeURIComponent($('#stop-select').value)}`);
    target.innerHTML = `<div class="prediction-panel"><div class="prediction-top"><div><div class="wait-label">EXPECTED WAIT</div><div class="wait-number">${p.wait_time_min}<small> min</small></div><div class="arrival">Next arrival in ${p.arrival_window}</div></div><span class="crowd-badge ${crowdClass(p.crowding_level)}">${p.crowding_level}</span></div><div class="occupancy"><div class="occupancy-head"><span>Estimated occupancy</span><b>${p.occupancy_pct}%</b></div><div class="bar ${p.occupancy_pct>=100?'overcrowded':p.occupancy_pct>=75?'high':''}"><i style="width:${Math.min(100,p.occupancy_pct)}%"></i></div></div><div class="prediction-meta"><span>${Math.round(p.confidence*100)}% confidence</span><span>${p.report_count?`${p.report_count} rider signal${p.report_count===1?'':'s'} · ${p.report_recency_min}m ago`:'Based on typical service patterns'}</span></div></div>`;
  } catch (e) { target.innerHTML = `<div class="loading">${e.message}</div>`; }
}
async function sendReport(type, value) {
  const message = $('#report-message');
  message.textContent = 'Sending…';
  try {
    const body = {route_id:$('#route-select').value,stop_id:$('#stop-select').value,report_type:type};
    if (type === 'crowding') body.crowding_level = value; else body.delay_min = Number(value);
    const result = await api('/api/reports', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    message.textContent = 'Thanks — your report updated this estimate.';
    if (type === 'crowding') { selectedLevel = null; document.querySelectorAll('.crowd-options button').forEach(b=>b.classList.remove('selected')); $('#send-report').disabled=true; }
    await loadPrediction();
  } catch (e) { message.textContent = e.message; }
}
async function loadHotspots() {
  const body = $('#hotspot-body'); body.innerHTML = '<tr><td colspan="5" class="loading"><span class="spinner"></span> Loading network…</td></tr>';
  try {
    const data = await api('/api/analytics/hotspots');
    const reportTotal = data.hotspots.reduce((n, p) => n + p.report_count, 0);
    $('#report-total').textContent = reportTotal;
    body.innerHTML = data.hotspots.map(p => `<tr><td class="route-stop"><b>${p.route_id} · ${p.route_name}</b><small>${p.stop_name}</small></td><td><span class="mini-bar"><i style="width:${Math.min(100,p.occupancy_pct)}%"></i></span>${p.occupancy_pct}%</td><td><span class="crowd-badge ${crowdClass(p.crowding_level)}">${p.crowding_level}</span></td><td>${p.wait_time_min} min</td><td>${p.report_count ? `${p.report_count} recent` : 'No recent reports'}</td></tr>`).join('');
  } catch (e) { body.innerHTML = `<tr><td colspan="5" class="loading">${e.message}</td></tr>`; }
}
document.querySelectorAll('.nav-link').forEach(button => button.addEventListener('click', () => {
  document.querySelectorAll('.nav-link').forEach(b => b.classList.toggle('active', b === button));
  document.querySelectorAll('.view').forEach(v => v.classList.toggle('hidden', v.id !== button.dataset.view));
  if (button.dataset.view === 'operator') loadHotspots();
}));
$('#route-select').addEventListener('change', updateStops);
$('#stop-select').addEventListener('change', loadPrediction);
document.querySelectorAll('.crowd-options button').forEach(button => button.addEventListener('click', () => {
  selectedLevel = button.dataset.level;
  document.querySelectorAll('.crowd-options button').forEach(b => b.classList.toggle('selected', b === button));
  $('#send-report').disabled = false;
}));
$('#send-report').addEventListener('click', () => selectedLevel && sendReport('crowding', selectedLevel));
$('#send-delay').addEventListener('click', () => { if ($('#delay-select').value) sendReport('delay', $('#delay-select').value); else $('#report-message').textContent = 'Choose a delay first.'; });
$('#refresh-hotspots').addEventListener('click', loadHotspots);
loadRoutes().catch(e => { $('#prediction').innerHTML = `<div class="loading">Could not connect to TransitMind: ${e.message}</div>`; });
