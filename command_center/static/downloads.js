const $ = id => document.getElementById(id);
let data = null;
let openRecent = false;

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function localTime(text) {
  const date = new Date(text);
  return isNaN(date) ? '' : date.toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'});
}

function size(bytes) {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (bytes >= 1000 && i < units.length - 1) { bytes /= 1000; i++; }
  return `${bytes >= 100 || i < 2 ? Math.round(bytes) : bytes.toFixed(1)} ${units[i]}`;
}

// The collector reaches the apps on its own machine. The browser needs that machine's name.
function appLink(kind, text, cls) {
  const app = data.apps[kind];
  const url = new URL(app.url);
  if (['127.0.0.1', 'localhost'].includes(url.hostname)) url.hostname = location.hostname;
  const pages = {radarr: '/activity/queue', sonarr: '/activity/queue', lidarr: '/activity/queue', seerr: '/requests'};
  const link = el('a', text, cls);
  link.href = url.href.replace(/\/$/, '') + (pages[kind] || (kind === 'plex' ? '/web' : ''));
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

const steps = ['requested', 'waiting', 'downloading', 'importing'];
const stepNames = {requested: 'Requested', waiting: 'Waiting', downloading: 'Downloading', importing: 'Importing'};

function itemRow(item) {
  const row = el('div', null, `media-row${item.problem ? ' stuck' : ''}`);
  const main = el('div', null, 'media-main');
  const facts = [data.apps[item.app]?.label];
  if (item.requested) facts.push('requested in Seerr');
  if (item.step === 'requested' && item.at) facts.push(`asked for ${localTime(item.at)}`);
  if (item.problem) facts.push(`since ${localTime(item.since)}`);
  main.append(el('div', item.title, 'asset-name'), el('div', facts.filter(Boolean).join(' · '), 'sub'));
  if (item.reason) main.append(el('div', item.reason, item.problem ? 'media-reason' : 'sub'));

  const progress = el('div', null, 'media-progress');
  const track = el('div', null, 'media-steps');
  const reached = steps.indexOf(item.step);
  track.append(...steps.map((step, i) => el('span', null, i < reached ? 'done' : i === reached ? (item.problem ? 'bad' : 'now') : '')));
  const label = [stepNames[item.step]];
  if (item.step === 'downloading' && item.percent != null) label.push(`${item.percent}%`);
  if (item.step === 'downloading' && item.timeleft && !item.problem) label.push(`${item.timeleft} left`);
  progress.append(track, el('div', label.join(' · '), 'sub'));
  row.append(main, progress);
  if (item.problem) row.append(appLink(item.app, `Open ${data.apps[item.app].label}`, 'button'));
  return row;
}

function folderRow(folder) {
  const row = el('div', null, 'media-row stuck');
  const main = el('div', null, 'media-main');
  main.append(el('div', folder.path, 'asset-name'), el('div', folder.ok
    ? `Only ${size(folder.free)} free. Downloads can fail when it fills up.` : 'This folder cannot be reached.', 'media-reason'));
  row.append(main);
  return row;
}

function recentRow(entry) {
  const row = el('div', null, 'media-row');
  const main = el('div', null, 'media-main');
  main.append(el('div', entry.title, 'asset-name'));
  if (entry.step === 'failed') main.append(el('div', entry.reason || 'Download failed. The app looks for another one.', 'sub'));
  const side = el('div', null, 'media-progress');
  side.append(el('span', entry.step === 'failed' ? 'failed' : 'added', `pill ${entry.step === 'failed' ? 'waiting' : 'up'}`),
    el('div', `${data.apps[entry.app]?.label || ''} · ${localTime(entry.at)}`, 'sub'));
  row.append(main, side);
  return row;
}

function appTile(kind, app) {
  const tile = el('div', null, `tile ${app.error ? 'offline' : app.notes.length ? 'noted' : 'online'}`);
  tile.append(appLink(kind, app.label, 'asset-name'));
  const text = app.error || app.notes[0] || (app.missing ? `${app.missing} wanted, not found yet` : 'Connected');
  tile.append(el('div', text, 'sub'));
  if (!app.error && app.notes.length > 1) {
    const more = el('details');
    more.append(el('summary', `${app.notes.length - 1} more`, 'sub'), ...app.notes.slice(1).map(note => el('div', note, 'sub')));
    tile.append(more);
  }
  return tile;
}

function render(running) {
  const notes = [];
  if (!running) notes.push('The collector is not running, so this page is not being updated.');
  if (data && data.paused) notes.push('SABnzbd is paused, so nothing is downloading.');
  $('notice').textContent = notes.join(' ');
  $('notice').hidden = !notes.length;
  $('setup').hidden = !!data;
  $('content').hidden = !data;
  if (!data) return;

  $('checked').textContent = `Updated ${localTime(data.at)}`;
  const stuck = data.items.filter(i => i.problem);
  const moving = data.items.filter(i => !i.problem && i.step !== 'requested')
    .sort((a, b) => steps.indexOf(b.step) - steps.indexOf(a.step) || (b.percent || 0) - (a.percent || 0));
  const requests = data.items.filter(i => !i.problem && i.step === 'requested');
  const folders = data.folders.filter(f => f.low || !f.ok);
  const active = moving.filter(i => i.step === 'downloading').length;
  const added = data.recent.filter(r => r.step === 'added');

  $('downloading').textContent = active;
  $('speed').textContent = data.speed > 1000 ? `${size(data.speed)}/s` : 'Nothing moving';
  $('stuck').textContent = stuck.length + folders.length;
  $('stuck').className = stuck.length + folders.length ? '' : 'calm';
  $('waiting').textContent = moving.filter(i => i.step === 'waiting').length + requests.length;
  $('added').textContent = `${added.length}${data.recent.length >= 80 ? '+' : ''}`;

  $('problems').hidden = !(stuck.length + folders.length);
  $('problem-rows').replaceChildren(...folders.map(folderRow), ...stuck.map(itemRow));
  $('progress-rows').replaceChildren(...moving.map(itemRow));
  $('progress-empty').hidden = !!moving.length;
  $('requests').hidden = !requests.length;
  $('request-rows').replaceChildren(...requests.map(itemRow));

  const query = $('filter').value.toLowerCase();
  const found = data.recent.filter(r => r.title.toLowerCase().includes(query));
  const shown = openRecent || query ? found : found.slice(0, 12);
  $('recent-rows').replaceChildren(...shown.map(recentRow));
  if (found.length > shown.length) {
    const more = el('button', `Show ${found.length - shown.length} more`, 'media-more');
    more.onclick = () => { openRecent = true; render(running); };
    $('recent-rows').append(more);
  }
  $('recent-empty').hidden = !!found.length;
  $('books').hidden = !data.newest_books.length;
  $('books').textContent = `Newest in Calibre-Web: ${data.newest_books.join('  ·  ')}`;

  $('apps').replaceChildren(...Object.entries(data.apps).map(([kind, app]) => appTile(kind, app)));
  $('space').textContent = data.folders.length
    ? `Free space: ${data.folders.map(f => `${f.path} ${f.ok ? size(f.free) : 'not reachable'}`).join(' · ')}` : '';
}

async function load() {
  try {
    const response = await fetch('/api/media');
    const answer = await response.json();
    if (!response.ok) throw Error(answer.error || 'Request failed');
    data = answer.data;
    render(answer.collector_running);
  } catch (error) {
    $('notice').textContent = `Could not load the downloads: ${error.message}`;
    $('notice').hidden = false;
  }
}

// While the page is open, ask the collector for fresh numbers more often than its usual round.
const refresh = () => fetch('/api/media/refresh', {method: 'POST'}).catch(() => {});

$('filter').oninput = load;
load().then(refresh).then(() => setTimeout(load, 5000));
setInterval(() => { if (!document.hidden) load().then(refresh); }, 20000);
