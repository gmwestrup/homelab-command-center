// Old bookmarks to parts of the inventory, which used to be the first page.
function followOldLink() {
  if (['#inventory', '#discovery', '#lifecycle', '#exchange'].includes(location.hash)) location.replace(`/inventory${location.hash}`);
}
window.addEventListener('hashchange', followOldLink);
followOldLink();

const $ = id => document.getElementById(id);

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
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let i = 0;
  while (bytes >= 1000 && i < units.length - 1) { bytes /= 1000; i++; }
  return `${bytes >= 100 || i < 2 ? Math.round(bytes) : bytes.toFixed(1)} ${units[i]}`;
}

async function hide(key, days) {
  try {
    const response = await fetch('/api/alerts/hide', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({key, days})});
    const result = await response.json();
    if (!response.ok) throw Error(result.error || 'Request failed');
    $('message').textContent = '';
    await load();
  } catch (error) {
    $('message').textContent = error.message;
  }
}

function attentionRow(item) {
  const row = el('div', null, `media-row ${item.level === 'problem' && !item.hidden ? 'stuck' : 'minor'}`);
  const main = el('div', null, 'media-main');
  main.append(el('div', item.text, 'asset-name'), el('div', [item.area, item.since && `since ${localTime(item.since)}`].filter(Boolean).join(' · '), 'sub'));
  const actions = el('div', null, 'row-actions');
  if (item.key) {
    const button = el('button', item.hidden ? 'Show again' : 'Hide for a week');
    button.onclick = () => hide(item.key, item.hidden ? 0 : 7);
    actions.append(button);
  }
  const look = el('a', 'Look', 'button');
  look.href = item.link;
  actions.append(look);
  row.append(main, actions);
  return row;
}

function tile(label, value, note, link, bad) {
  const box = el('a', null, 'metric-link');
  box.href = link;
  box.append(el('small', label), el('strong', value, bad ? 'warn' : ''), el('span', note));
  return box;
}

function line(title, note, onclick) {
  const row = el(onclick ? 'button' : 'div', null, 'home-line');
  if (onclick) { row.type = 'button'; row.onclick = onclick; }
  row.append(el('span', title, 'asset-name'), el('span', note, 'sub'));
  return row;
}

const none = text => el('p', text, 'muted home-none');

let editing = false;
let latest = null;

// The apps on Command Center's own machine are reached under the name used for this page.
function browserUrl(text) {
  const url = new URL(text);
  if (['127.0.0.1', 'localhost'].includes(url.hostname)) url.hostname = location.hostname;
  return url.href;
}

function appTile(app) {
  const color = [...app.name].reduce((sum, letter) => (sum * 31 + letter.codePointAt(0)) % 360, 7);
  const tile = el(editing ? 'button' : 'a', null, `app-tile${editing && app.hidden ? ' off' : ''}`);
  const mark = el('span', app.name.trim()[0].toUpperCase(), 'app-mark');
  mark.style.background = `hsl(${color} 45% 32%)`;
  const state = {up: 'up', down: 'down'}[app.status] || 'waiting';
  const dot = el('span', null, `app-dot ${state}`);
  tile.append(mark, el('span', app.name, 'app-name'), dot);
  tile.title = `${app.name}: ${{up: 'up', down: 'down', waiting: 'not checked yet'}[state]}`;
  if (editing) {
    tile.type = 'button';
    tile.setAttribute('aria-pressed', String(!app.hidden));
    tile.onclick = () => { app.hidden = !app.hidden; renderApps(latest); };
  } else {
    tile.href = browserUrl(app.url);
    tile.target = '_blank';
    tile.rel = 'noopener noreferrer';
  }
  return tile;
}

function renderApps(data) {
  $('apps').hidden = !data.apps.length;
  $('apps-help').hidden = !editing;
  $('edit-apps').textContent = editing ? 'Done' : 'Edit';
  const shown = data.apps.filter(app => editing || !app.hidden);
  $('app-tiles').replaceChildren(...(shown.length ? shown.map(appTile) : [none('All apps are hidden. Choose Edit to show some.')]));
}

$('edit-apps').onclick = async () => {
  if (editing) {
    const hidden = latest.apps.filter(app => app.hidden).map(app => app.name);
    try {
      const response = await fetch('/api/home/apps', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({hidden})});
      if (!response.ok) throw Error((await response.json()).error || 'Request failed');
    } catch (error) {
      $('notice').textContent = `Could not save the apps: ${error.message}`;
      $('notice').hidden = false;
      return;
    }
  }
  editing = !editing;
  renderApps(latest);
};

function render(data) {
  if (!editing) { latest = data; renderApps(data); }
  const open = data.items.filter(item => !item.hidden);
  const hidden = data.items.filter(item => item.hidden);
  const problems = open.filter(item => item.level === 'problem').length;
  const checks = open.length - problems;
  const state = problems ? 'bad' : checks ? 'check' : 'good';
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  $('checked').textContent = data.checked_at ? `Last checked ${localTime(data.checked_at)}` : '';
  $('banner').hidden = false;
  $('banner').className = `banner ${state}`;
  $('banner-mark').textContent = {bad: '!', check: 'i', good: '✓'}[state];
  $('banner-title').textContent = problems ? plural(problems, 'problem needs attention', 'problems need attention')
    : checks ? plural(checks, 'thing to check', 'things to check') : 'All good';
  $('banner-text').textContent = problems && checks ? `And ${plural(checks, 'thing', 'things')} to check when you have time.`
    : problems ? '' : checks ? 'Nothing is broken.' : hidden.length ? `Apart from ${plural(hidden.length, 'problem', 'problems')} that you have hidden.`
      : 'Everything that is being watched is working.';

  $('attention').hidden = !data.items.length;
  $('attention-rows').replaceChildren(...open.map(attentionRow));
  $('hidden').hidden = !hidden.length;
  $('hidden-title').textContent = `Hidden for now (${hidden.length})`;
  $('hidden-rows').replaceChildren(...hidden.map(attentionRow));

  const {services, devices, network, downloads} = data;
  const tiles = [
    tile('Services up', `${services.up}/${services.total}`, services.total ? 'Apps and web pages' : 'None added yet', '/status#services', services.up < services.total),
    tile('Devices online', `${devices.up}/${devices.total}`, devices.total ? 'That you watch' : 'None watched yet', '/status#devices', devices.up < devices.total)];
  if (network) tiles.push(tile('On the network', network.online, network.unknown ? `${network.unknown} not identified` : 'All identified', '/network'));
  if (downloads) tiles.push(tile('Downloading', downloads.active.length, downloads.speed > 1000 ? `${size(downloads.speed)}/s` : `${downloads.waiting} waiting`, '/downloads'));
  $('tiles').replaceChildren(...tiles);

  $('hosts').replaceChildren(...(data.hosts.length ? data.hosts.map(host => {
    const box = el('div', null, 'home-host');
    const facts = host.late ? 'Not reporting' : [host.cpu != null && `Processor ${Math.round(host.cpu)}%`, host.memory != null && `Memory ${host.memory}%`].filter(Boolean).join(' · ');
    box.append(line(host.name, facts));
    if (host.disk) {
      const {percent} = host.disk;
      const bar = el('div', null, 'meter');
      const fill = el('span', null, percent >= data.disk_limit ? 'full' : percent >= data.disk_limit - 10 ? 'high' : '');
      fill.style.width = `${percent}%`;
      bar.append(fill);
      box.append(bar, el('div', `Fullest disk: ${host.disk.name}, ${Math.round(percent)}% used, ${size(host.disk.free)} free`, 'sub'));
    }
    return box;
  }) : [none('Nothing reported yet.')]));

  $('downloads').hidden = !downloads;
  if (downloads) {
    const rows = downloads.active.map(item => line(item.title, [item.percent != null && `${item.percent}%`, item.timeleft && `${item.timeleft} left`].filter(Boolean).join(' · ')));
    if (downloads.recent.length) rows.push(el('h3', 'Recently added'), ...downloads.recent.map(item => line(item.title, localTime(item.at))));
    $('download-rows').replaceChildren(...(rows.length ? rows : [none('Nothing downloading, and nothing added this week.')]));
  }

  const {worst, recent} = data.reliability;
  $('worst-rows').replaceChildren(...(worst.length ? worst.map(item =>
    line(item.label, `${plural(item.count, 'outage', 'outages')}${item.uptime == null ? '' : ` · ${item.uptime}% up`}`, () => showHistory(item.name)))
    : [none('Nothing dropped out.')]));
  $('event-rows').replaceChildren(...(recent.length ? recent.map(item =>
    line(item.label, item.ended_at ? `${localTime(item.started_at)} · ${lasted(item)}` : `Down now · ${lasted(item)}`, () => showHistory(item.name)))
    : [none('No outages.')]));
}

async function load() {
  try {
    const response = await fetch('/api/home');
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Request failed');
    $('notice').hidden = true;
    render(data);
  } catch (error) {
    $('notice').textContent = `Could not load the overview: ${error.message}`;
    $('notice').hidden = false;
  }
}

load();
setInterval(() => { if (!document.hidden) load(); }, 30000);
