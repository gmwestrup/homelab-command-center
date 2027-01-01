const $ = id => document.getElementById(id);
let hosts = [];

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
const size = value => value >= 1e12 ? `${(value / 1e12).toFixed(1)} TB` : `${Math.round(value / 1e9)} GB`;
const kinds = {ssd: 'SSD', hdd: 'Spinning drives', mixed: 'Spinning drives with an SSD cache'};

function table(titles, rows) {
  const wrap = el('div', null, 'table-wrap'), made = el('table'), head = el('thead'), top = el('tr'), body = el('tbody');
  top.append(...titles.map(title => el('th', title)));
  head.append(top);
  body.append(...rows.map(cells => {
    const row = el('tr');
    row.append(...cells.map(cell => { const box = el('td'); box.append(cell ?? '–'); return box; }));
    return row;
  }));
  made.append(head, body);
  wrap.append(made);
  return wrap;
}

function named(title, note) {
  const box = el('div');
  box.append(el('div', title, 'asset-name'));
  if (note) box.append(el('div', note, 'sub'));
  return box;
}

function driveRow(drive) {
  const used = drive.cache ? `Cache for ${drive.volumes.join(', ')}` : drive.volumes.join(', ') || 'Not used by a volume';
  const speed = el('div');
  if (drive.wait == null) speed.textContent = 'Known after the next report';
  else {
    speed.append(el('span', drive.ops < 0.5 ? 'Resting' : `${Math.round(drive.wait * 10) / 10} ms`));
    if (drive.slow) speed.append(' ', el('span', 'slower than the others', 'pill bad'));
  }
  return [named(drive.name, drive.model), `${drive.ssd ? 'SSD' : 'Spinning'}, ${size(drive.size)}`, used,
    drive.busy == null ? '–' : `${Math.round(drive.busy)}%`, speed, drive.temp == null ? '–' : `${drive.temp} °C`];
}

function appRows(host) {
  const places = host.places.filter(place => $('media').checked || place.work);
  const kindOf = Object.fromEntries(host.volumes.map(volume => [volume.name, volume.kind]));
  const query = $('search').value.toLowerCase();
  return places.filter(place => `${place.app} ${place.folder} ${place.volume}`.toLowerCase().includes(query)).map(place => {
    const kind = kindOf[place.volume] || '';
    const pill = el('span', {ssd: 'SSD', hdd: 'spinning', mixed: 'spinning, with cache'}[kind] || 'not known', `pill ${kind === 'ssd' ? 'up' : kind && place.work ? 'waiting' : ''}`);
    return [el('span', place.app, 'asset-name'), named(place.folder, `${place.inside} in the app`), place.volume || '–', pill];
  });
}

function hostPanel(host) {
  const panel = el('section', null, 'panel drives');
  const head = el('div', null, 'panel-head');
  head.append(el('h2', host.name));
  panel.append(head);
  if (!host.known) {
    panel.append(el('p', 'This machine runs an older version of Command Center. Update its stack to see its drives.', 'muted drives-note'));
    return panel;
  }
  if (host.advice) panel.append(el('p', host.advice, 'drives-advice'));
  panel.append(el('h3', 'Volumes'));
  panel.append(host.volumes.length ? table(['Volume', 'Made of', 'RAID', 'Used', 'Free'], host.volumes.map(volume => [
    el('span', volume.name, 'asset-name'), kinds[volume.kind] || 'Not known', volume.raid ? volume.raid.level.toUpperCase().replace('RAID', 'RAID ') || 'Yes' : 'No',
    `${Math.round(volume.percent)}% of ${size(volume.total)}`, size(volume.free)])) : el('p', 'No volumes are visible. Mount the NAS at /host to see them.', 'muted drives-note'));
  panel.append(el('h3', 'Drives'));
  panel.append(host.drives.length ? table(['Drive', 'Type', 'Used for', 'Busy', 'Answers in', 'Temperature'], host.drives.map(driveRow))
    : el('p', 'No drives are visible.', 'muted drives-note'));
  panel.append(el('h3', 'Where your apps keep their files'));
  if (!host.places.length) panel.append(el('p', 'Not known. It needs CC_DOCKER=1, the Docker socket, and the NAS mounted at /host.', 'muted drives-note'));
  else {
    const rows = appRows(host);
    panel.append(rows.length ? table(['App', 'Folder', 'Volume', 'Drive'], rows) : el('p', 'Nothing matches.', 'muted drives-note'));
  }
  return panel;
}

const show = () => $('hosts').replaceChildren(...(hosts.length ? hosts.map(hostPanel) : [el('p', 'No machine has reported yet. Wait a few minutes.', 'muted')]));
$('media').onchange = show;
$('search').oninput = show;

async function load() {
  try {
    const response = await fetch('/api/drives');
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Request failed');
    $('notice').hidden = true;
    hosts = data;
    show();
  } catch (error) {
    $('notice').textContent = `Could not load the drives: ${error.message}`;
    $('notice').hidden = false;
  }
}
load();
setInterval(() => { if (!document.hidden) load(); }, 60000);
