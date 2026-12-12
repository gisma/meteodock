const $ = id => document.getElementById(id);
let products = {}, stations = [], selected = new Set(), sources = [], archiveMetadata = {};
let commandTimer, commandSequence = 0;
const direct = () => $('source').value === 'stations';
const timeSource = () => !['dwd.icon-d2', 'dwd.icon-d2-forecast'].includes($('source').value);
function status(message, error = false) { $('status').textContent = message; $('status').className = error ? 'error' : ''; }
function busy(value) {
  document.querySelectorAll('button:not(#copy-command)').forEach(b => b.disabled = value);
}
async function post(path, payload) {
  const response = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  if (!response.ok) { const result = await response.json(); throw Error(result.error || 'Request failed'); }
  return response;
}
function clearResults() { $('table').replaceChildren(); $('metadata').replaceChildren(); }
function count() {
  $('selection-count').textContent = $('all-stations').checked ? 'Bulk selection: all matching stations.' : `${selected.size} stations selected.`;
  refreshCommand();
}
function renderStations() {
  const search = $('search').value.toLowerCase();
  const found = stations.filter(s => (s.station_id + ' ' + s.name).toLowerCase().includes(search));
  const box = $('stations'); box.replaceChildren();
  for (const station of found.slice(0, 150)) {
    const label = document.createElement('label'); label.className = 'check';
    const checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.checked = selected.has(station.station_id); checkbox.disabled = $('all-stations').checked;
    checkbox.addEventListener('change', () => { if (checkbox.checked) selected.add(station.station_id); else selected.delete(station.station_id); count(); });
    label.append(checkbox, document.createTextNode(`${station.station_id} · ${station.name} · ${station.elevation_m} m`)); box.append(label);
  }
  $('station-count').textContent = `${stations.length} stations in the provider catalogue. Showing ${Math.min(found.length, 150)} of ${found.length} matches.`;
  count();
}
function timeInputs(daily) {
  for (const id of ['start', 'end']) {
    const value = $(id).value;
    $(id).type = daily ? 'date' : 'text';
    $(id).value = daily ? value.slice(0, 10) : value;
  }
}
function updateProduct() {
  stations = []; selected.clear(); renderStations();
  const product = products[$('product').value];
  $('variables').replaceChildren();
  const all = document.createElement('option'); all.value = ''; all.selected = true; all.textContent = 'All native columns'; $('variables').append(all);
  const labels = { RSK:'Precipitation [mm]', SDK:'Sunshine duration [h]', NM:'Cloud cover [eighths]', UPM:'Relative humidity [%]', TXK:'Maximum air temperature [°C]', TNK:'Minimum air temperature [°C]', TMK:'Mean air temperature [°C]', TGK:'Minimum air temperature at 5 cm [°C]', VPM:'Vapour pressure [hPa]', PM:'Station-level air pressure [hPa]', TT_TU:'Air temperature [°C]', RF_TU:'Relative humidity [%]', TT_10:'Air temperature [°C]', RF_10:'Relative humidity [%]', TD_10:'Dew point [°C]', PP_10:'Station-level air pressure [hPa]', TM5_10:'Air temperature at 5 cm [°C]' };
  for (const value of product.suggested_variables) {
    const option = document.createElement('option'); option.value = value; option.textContent = value + (labels[value] ? ' · ' + labels[value] : ''); $('variables').append(option);
  }
  $('product-hint').textContent = `DWD ${product.group.replaceAll('_', ' ')} · native ${product.resolution.replaceAll('_', ' ')} observations`;
  timeInputs(product.resolution === 'daily'); clearResults(); refreshCommand();
}
function updateProducts() {
  $('product').replaceChildren();
  for (const [id, product] of Object.entries(products)) {
    if (product.resolution !== $('resolution').value) continue;
    const option = document.createElement('option'); option.value = id; option.textContent = product.group === 'kl' ? 'Daily climate observations (KL)' : product.group.replaceAll('_', ' '); $('product').append(option);
  }
  updateProduct();
}
function changeSource() {
  const id = $('source').value, isDirect = direct();
  $('station-options').hidden = !isDirect; $('stations-section').hidden = !isDirect;
  $('archive-options').hidden = isDirect; $('time-section').hidden = !timeSource();
  $('icon-field-options').hidden = id !== 'dwd.icon-d2';
  $('run-label').hidden = !['dwd.icon-d2', 'dwd.icon-d2-forecast'].includes(id);
  $('collect-label').hidden = !['dwd.radolan-yw', 'dwd.radolan-rw', 'dwd.stations-rs05'].includes(id);
  $('legacy-bbox-label').hidden = id !== 'dwd.stations-rs05'; $('collect-missing').checked = false;
  $('source-hint').textContent = sources.find(s => s.id === id).detail;
  $('csv').hidden = !isDirect; $('preview').textContent = isDirect ? 'Preview up to 100 rows' : 'Check selection and inspect bundle';
  $('command-action').querySelector('[value=read]').disabled = !isDirect;
  $('command-action').value = isDirect ? 'read' : 'export';
  if (isDirect) {
    $('time-hint').textContent = 'Daily products use provider reference dates. Subdaily products accept UTC timestamps, for example 2026-12-01T12:00Z. End is exclusive. Availability and station coverage vary.';
    updateProducts();
  } else {
    timeInputs(false);
    if (timeSource()) {
      const end = new Date(); end.setUTCHours(end.getUTCHours() - 1, id === 'dwd.radolan-rw' ? 50 : 0, 0, 0);
      const start = new Date(end.getTime() - 3600000);
      $('start').value = start.toISOString(); $('end').value = end.toISOString();
    }
    $('run').value = id === 'dwd.icon-d2-forecast' ? 'latest' : '';
    $('time-hint').textContent = id === 'dwd.radolan-rw' ? 'RW uses UTC hourly boundaries at HH:50. The lower boundary is exclusive and the upper boundary inclusive for interval-end selection.' : 'Use explicit UTC timestamps aligned to 5 minutes. The lower boundary is exclusive and the upper boundary inclusive for interval-end selection.';
  }
  clearResults(); status('Choose the source parameters, then inspect or download.'); refreshCommand();
}
function payload() {
  const selection = {};
  if (timeSource()) {
    selection.start = $('start').value; selection.end = $('end').value;
    if (!selection.start || !selection.end) throw Error('Choose a start and end.');
  }
  let result;
  if (direct()) {
    selection.periods = $('periods').value;
    if ($('all-stations').checked) selection.all_stations = 'true';
    else { if (!selected.size) throw Error('Choose stations to generate a command.'); selection.stations = [...selected].sort().join(','); }
    if ($('bbox').value.trim()) selection.bbox = $('bbox').value.trim();
    const variables = [...$('variables').selectedOptions].map(o => o.value).filter(Boolean);
    if (variables.length) selection.variables = variables.join(',');
    result = { product: $('product').value, selection };
  } else {
    const product = $('source').value;
    if (!timeSource()) {
      selection.run = $('run').value.trim();
      if (product === 'dwd.icon-d2') { selection.field = $('field').value; selection.lead_minutes = $('leads').value.trim(); }
    }
    result = { product, selection, archive: $('source-archive').value.trim(), collect_missing: $('collect-missing').checked };
    if (product === 'dwd.stations-rs05' && $('legacy-bbox').value.trim()) result.bbox = $('legacy-bbox').value.trim();
  }
  if ($('archive').checked) { if (!$('project').value.trim()) throw Error('Enter a project name.'); result.project = $('project').value.trim(); }
  return result;
}
function refreshCommand() {
  clearTimeout(commandTimer); const sequence = ++commandSequence;
  $('copy-command').disabled = true;
  commandTimer = setTimeout(async () => {
    try {
      const body = payload(); body.action = $('command-action').value; body.output = $('command-output').value.trim() || './meteodock-bundle';
      const response = await post('/api/command', body), result = await response.json();
      if (sequence !== commandSequence) return;
      $('command').value = result.command; $('command-note').textContent = 'Generated from this selection. The CLI writes to the output path below; browser downloads stay separate.'; $('copy-command').disabled = false;
    } catch (error) {
      if (sequence !== commandSequence) return;
      $('command').value = ''; $('command-note').textContent = error.message;
    }
  }, 160);
}
function showTable(data) {
  clearResults(); const table = document.createElement('table'), head = document.createElement('tr');
  for (const column of data.columns) { const th = document.createElement('th'); th.textContent = column; head.append(th); } table.append(head);
  for (const row of data.rows) { const tr = document.createElement('tr'); for (const column of data.columns) { const td = document.createElement('td'); td.textContent = row[column] ?? ''; tr.append(td); } table.append(tr); }
  $('table').append(table); const details = document.createElement('details'), summary = document.createElement('summary'), pre = document.createElement('pre');
  summary.textContent = 'Selection, coverage and provenance'; pre.textContent = JSON.stringify(data.metadata, null, 2); details.append(summary, pre); $('metadata').append(details);
  if (data.data_kind === 'bundle') status(`Bundle prepared for ${data.metadata.product}: ${data.rows.length} native payload files. Review the manifest below.`);
  else { const count = Object.values(data.metadata.row_counts_by_station).reduce((a, b) => a + b, 0); status(`${count.toLocaleString()} selected rows across ${Object.keys(data.metadata.row_counts_by_station).length} stations. Preview shows ${data.rows.length} rows. ${data.metadata.stations_without_rows.length} requested stations have no rows. Cross-period conflicts: ${data.metadata.conflicting_cross_period_rows}.`); }
}
$('load-stations').onclick = async () => {
  busy(true); status('Reading station metadata from DWD…');
  try { const response = await post('/api/stations', { product: $('product').value, selection: { periods: $('periods').value } }); stations = (await response.json()).stations; selected.clear(); renderStations(); status('Station list loaded. Choose stations and a period.'); }
  catch (error) { status(error.message, true); } finally { busy(false); }
};
$('inspect-archive').onclick = async () => {
  busy(true); status('Inspecting the selected archive…');
  try {
    const response = await post('/api/archive', { archive: $('source-archive').value.trim() });
    const result = await response.json(); archiveMetadata = result.products;
    const fields = archiveMetadata['dwd.icon-d2']?.description?.fields;
    if (fields) { $('field').replaceChildren(); for (const key of Object.keys(fields)) { const option = document.createElement('option'); option.value = option.textContent = key; $('field').append(option); } if (fields.TOT_PREC) $('field').value = 'TOT_PREC'; }
    const start = archiveMetadata['dwd.icon-d2-forecast']?.description?.status?.latest_complete_run_utc;
    if ($('source').value === 'dwd.icon-d2' && !$('run').value && start) $('run').value = start;
    const current = archiveMetadata[$('source').value];
    $('archive-summary').textContent = JSON.stringify(current || result, null, 2);
    status(current?.error || 'Archive metadata loaded. Export checks the exact requested coverage.', Boolean(current?.error)); refreshCommand();
  } catch (error) { status(error.message, true); } finally { busy(false); }
};
for (const action of ['preview', 'csv', 'bundle']) $(action).onclick = async () => {
  try {
    const body = payload(); busy(true); $('command-action').value = direct() && action !== 'bundle' ? 'read' : 'export'; refreshCommand();
    status('Preparing the selected data. Large selections can take time…'); if (action !== 'bundle') delete body.project;
    const response = await post('/api/' + action, body);
    if (action === 'preview') showTable(await response.json());
    else {
      const blob = await response.blob(), url = URL.createObjectURL(blob), link = document.createElement('a'); link.href = url;
      link.download = action === 'csv' ? 'dwd-observations.csv' : direct() ? 'dwd-project-bundle.zip' : 'meteodock-bundle.zip'; link.click(); setTimeout(() => URL.revokeObjectURL(url), 30000);
      status(body.project ? 'Bundle downloaded and retained in the configured project directory.' : 'Download prepared. Temporary export files have been removed.');
    }
  } catch (error) { status(error.message, true); } finally { busy(false); }
};
$('copy-command').onclick = async () => {
  try { await navigator.clipboard.writeText($('command').value); $('command-note').textContent = 'Command copied.'; }
  catch { $('command').focus(); $('command').select(); $('command-note').textContent = 'Command selected. Use Ctrl+C / Cmd+C to copy.'; }
};
$('source').onchange = changeSource; $('resolution').onchange = updateProducts; $('product').onchange = updateProduct;
$('periods').onchange = () => { stations = []; selected.clear(); renderStations(); };
$('search').oninput = renderStations; $('all-stations').onchange = renderStations;
$('archive').onchange = () => { $('project-label').hidden = !$('archive').checked; refreshCommand(); };
$('field').onchange = () => { const steps = archiveMetadata['dwd.icon-d2']?.description?.fields?.[$('field').value]?.steps; if (steps) $('leads').value = steps.join(','); refreshCommand(); };
document.addEventListener('input', event => { if (event.target.id !== 'search') refreshCommand(); });
document.addEventListener('change', refreshCommand);
const end = new Date(), start = new Date(end); start.setUTCDate(start.getUTCDate() - 7);
$('start').value = start.toISOString().slice(0, 10); $('end').value = end.toISOString().slice(0, 10);
fetch('/api/products').then(response => response.json()).then(data => {
  products = data.products; sources = data.sources;
  $('source').replaceChildren(); $('source-roadmap').replaceChildren();
  for (const source of sources) {
    const option = document.createElement('option'); option.value = source.id; option.textContent = source.title + (source.status === 'implemented' ? '' : ` · ${source.status.replaceAll('_', ' ')}`); option.disabled = source.status !== 'implemented'; $('source').append(option);
    if (source.status !== 'implemented') { const item = document.createElement('li'), title = document.createElement('strong'); title.textContent = `${source.title} · ${source.status.replaceAll('_', ' ')}`; item.append(title, document.createElement('br'), document.createTextNode(source.detail)); $('source-roadmap').append(item); }
  }
  $('source-archive').value = data.default_archive || '';
  if (data.project_archiving_available) { $('archive').disabled = false; $('archive-hint').textContent = 'Optional server-side snapshots are available. They are saved only with the project checkbox enabled.'; }
  changeSource();
}).catch(error => status(error.message, true));
