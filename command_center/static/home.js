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
    await post('/api/alerts/hide', {key, days});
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

// A label, a bar and a number. A busy processor or full memory is normal now and then, so those never turn red.
function usage(label, percent, high, full = Infinity) {
  const row = el('div', null, 'usage');
  const bar = el('div', null, 'meter');
  const fill = el('span', null, percent >= full ? 'full' : percent >= high ? 'high' : '');
  fill.style.width = `${percent}%`;
  bar.append(fill);
  row.append(el('span', label, 'sub'), bar, el('span', `${Math.round(percent)}%`, 'usage-number'));
  return row;
}

const none = text => el('p', text, 'muted home-none');

let latest = null;
let editing = null; // while editing: the apps in their new order
let shownApps = '';

// The apps on Command Center's own machine are reached under the name used for this page.
function browserUrl(text) {
  const url = new URL(text);
  if (['127.0.0.1', 'localhost'].includes(url.hostname)) url.hostname = location.hostname;
  return url.href;
}

async function post(url, data) {
  const response = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});
  const result = await response.json();
  if (!response.ok) throw Error(result.error || 'Request failed');
  return result;
}

function letterMark(app) {
  const color = [...app.name].reduce((sum, letter) => (sum * 31 + letter.codePointAt(0)) % 360, 7);
  const mark = el('span', app.name.trim()[0].toUpperCase(), 'app-mark');
  mark.style.background = `hsl(${color} 45% 32%)`;
  return mark;
}

function appMark(app) {
  if (!app.icon) return letterMark(app);
  const picture = el('img', null, 'app-mark');
  picture.alt = '';
  picture.draggable = false;
  picture.onerror = () => picture.replaceWith(letterMark(app));
  picture.src = `/api/apps/icon?name=${encodeURIComponent(app.name)}&v=${app.icon}`;
  return picture;
}

let dragged = null;
function appTile(app) {
  const tile = el(editing ? 'button' : 'a', null, `app-tile${editing && app.hidden ? ' off' : ''}`);
  const state = {up: 'up', down: 'down'}[app.status] || 'waiting';
  tile.append(appMark(app), el('span', app.name, 'app-name'), el('span', null, `app-dot ${state}`));
  tile.title = `${app.name}: ${{up: 'up', down: 'down', waiting: 'not checked yet'}[state]}`;
  if (!editing) {
    tile.href = browserUrl(app.url);
    tile.target = '_blank';
    tile.rel = 'noopener noreferrer';
    return tile;
  }
  tile.type = 'button';
  tile.draggable = true;
  tile.onclick = () => openApp(app);
  tile.ondragstart = event => { dragged = app; event.dataTransfer.setData('text/plain', app.name); event.dataTransfer.effectAllowed = 'move'; };
  tile.ondragend = () => { dragged = null; };
  tile.ondragover = event => { if (dragged && dragged !== app) { event.preventDefault(); tile.classList.add('target'); } };
  tile.ondragleave = () => tile.classList.remove('target');
  tile.ondrop = event => {
    event.preventDefault();
    if (!dragged || dragged === app) return;
    const from = editing.indexOf(dragged), to = editing.indexOf(app);
    editing.splice(from, 1);
    // Dropped on a later app it goes after it, and on an earlier one before it.
    editing.splice(editing.indexOf(app) + (from < to ? 1 : 0), 0, dragged);
    dragged.group = app.group;
    renderApps();
  };
  return tile;
}

// Groups appear in the order of their first app. Apps without a group come first.
function groupsOf(apps) {
  const groups = new Map([['', []]]);
  for (const app of apps) groups.set(app.group, [...(groups.get(app.group) || []), app]);
  return [...groups].filter(([, members]) => members.length);
}

function renderApps() {
  const all = editing || latest.apps;
  $('apps').hidden = !all.length;
  $('apps-help').hidden = $('cancel-apps').hidden = !editing;
  $('edit-apps').textContent = editing ? 'Save' : 'Edit';
  const key = JSON.stringify([!!editing, all]);
  if (key === shownApps) return; // nothing changed, so keep the pictures where they are
  shownApps = key;
  const shown = all.filter(app => editing || !app.hidden);
  $('app-tiles').replaceChildren(...(shown.length ? groupsOf(shown).flatMap(([group, members]) => {
    const tiles = el('div', null, 'app-tiles');
    tiles.append(...members.map(appTile));
    return group ? [el('h3', group, 'app-group'), tiles] : [tiles];
  }) : [none('All apps are hidden. Choose Edit to show some.')]));
}

$('edit-apps').onclick = async () => {
  if (!editing) {
    editing = latest.apps.map(app => ({...app}));
    return renderApps();
  }
  try {
    const order = groupsOf(editing).flatMap(([, members]) => members);
    await post('/api/home/apps', {apps: order.map(({name, hidden, group}) => ({name, hidden, group}))});
    editing = null;
    latest.apps = order;
    renderApps();
  } catch (error) {
    $('notice').textContent = `Could not save the apps: ${error.message}`;
    $('notice').hidden = false;
  }
};
$('cancel-apps').onclick = () => { editing = null; renderApps(); load(); };

// One app, while editing.
let chosen = null;
function neighbors() {
  const members = editing.filter(app => app.group === chosen.group);
  const place = members.indexOf(chosen);
  return [members[place - 1], members[place + 1]];
}

function openApp(app) {
  chosen = app;
  $('app-dialog-title').textContent = app.name;
  $('app-shown').checked = !app.hidden;
  $('app-group').value = app.group;
  const groups = new Set(editing.map(other => other.group).filter(Boolean));
  $('app-groups').replaceChildren(...[...groups].map(group => { const option = el('option'); option.value = group; return option; }));
  $('app-own-icon').hidden = !app.own_icon;
  $('app-error').textContent = '';
  const [before, after] = neighbors();
  $('app-earlier').disabled = !before;
  $('app-later').disabled = !after;
  if (!$('app-dialog').open) $('app-dialog').showModal();
}

function move(step) {
  const other = neighbors()[step < 0 ? 0 : 1];
  if (!other) return;
  const from = editing.indexOf(chosen), to = editing.indexOf(other);
  [editing[from], editing[to]] = [editing[to], editing[from]];
  renderApps();
  openApp(chosen);
}
$('app-earlier').onclick = () => move(-1);
$('app-later').onclick = () => move(1);
$('app-close').onclick = () => $('app-dialog').close();
$('app-shown').onchange = () => { chosen.hidden = !$('app-shown').checked; renderApps(); };
$('app-group').onchange = () => { chosen.group = $('app-group').value.trim().replace(/\s+/g, ' '); renderApps(); openApp(chosen); };

function readPicture(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1] || '');
    reader.onerror = () => reject(Error('The picture could not be read'));
    reader.readAsDataURL(file);
  });
}

// Pictures are saved right away, so Cancel does not undo them.
function setPicture(app, icon, own) {
  for (const row of [app, latest.apps.find(other => other.name === app.name)]) if (row) { row.icon = icon; row.own_icon = own; }
  renderApps();
  openApp(app);
}
$('app-choose').onclick = () => $('app-picture').click();
$('app-picture').onchange = async () => {
  const file = $('app-picture').files[0];
  $('app-picture').value = '';
  if (!file) return;
  try {
    if (file.size > 400_000) throw Error('Choose a picture smaller than 400 KB');
    setPicture(chosen, (await post('/api/apps/icon', {name: chosen.name, data: await readPicture(file)})).icon, true);
  } catch (error) {
    $('app-error').textContent = error.message;
  }
};
$('app-own-icon').onclick = async () => {
  try {
    await post('/api/apps/icon', {name: chosen.name, remove: true});
    setPicture(chosen, '', false);
    $('app-error').textContent = 'The app is asked for its picture. It appears here within a minute.';
  } catch (error) {
    $('app-error').textContent = error.message;
  }
};

const appNames = {radarr: 'Movie', sonarr: 'TV', lidarr: 'Music'};
function renderComing(events) {
  $('coming').hidden = !events;
  if (!events) return;
  const dayKey = date => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
  const days = new Map();
  for (let i = 0; i < 7; i++) { const date = new Date(); date.setDate(date.getDate() + i); days.set(dayKey(date), {date, i, events: []}); }
  for (const event of events) days.get(event.day || dayKey(new Date(event.at)))?.events.push(event);
  const rows = [];
  let left = 8;
  for (const {date, i, events: list} of days.values()) {
    if (!list.length || !left) continue;
    rows.push(el('h3', i === 0 ? 'Today' : i === 1 ? 'Tomorrow' : date.toLocaleDateString([], {weekday: 'long', month: 'short', day: 'numeric'})));
    for (const event of list.slice(0, left)) {
      const row = line(event.title, event.note);
      row.prepend(el('span', appNames[event.app], `kind ${event.app}`));
      if (event.have) row.append(el('span', '✓', 'have'));
      rows.push(row);
    }
    left -= Math.min(left, list.length);
  }
  const count = [...days.values()].reduce((sum, day) => sum + day.events.length, 0);
  if (count > 8) { const more = el('a', `${count - 8} more this week`, 'sub'); more.href = '/calendar'; rows.push(more); }
  $('coming-rows').replaceChildren(...(rows.length ? rows : [none('Nothing comes out in the next 7 days.')]));
}

function renderPlaying(playing) {
  $('playing').hidden = !playing;
  if (!playing) return;
  const old = Date.now() - new Date(playing.at) > 180_000;
  $('playing-rows').replaceChildren(...(old ? [none('Checking…')] : playing.error ? [none(`Plex: ${playing.error}`)]
    : !playing.items.length ? [none('Nothing is playing in Plex.')] : playing.items.map(item => {
      const box = el('div', null, 'home-host');
      box.append(line(item.title, item.user));
      if (item.percent != null) { const bar = el('div', null, 'meter'); const fill = el('span'); fill.style.width = `${item.percent}%`; bar.append(fill); box.append(bar); }
      box.append(el('div', [item.state === 'paused' ? 'Paused' : 'Playing', item.player && `on ${item.player}`, item.converting && 'converting the video'].filter(Boolean).join(' · '), 'sub'));
      return box;
    })));
}

// Time and weather. The units follow the language of the browser: only US English uses Fahrenheit.
const american = navigator.language === 'en-US';
function showClock() {
  const now = new Date();
  $('clock').textContent = now.toLocaleTimeString([], {timeStyle: 'short'});
  $('date').textContent = now.toLocaleDateString([], {weekday: 'long', month: 'long', day: 'numeric'});
}
showClock();
setInterval(showClock, 1000);

const degrees = celsius => `${Math.round(american ? celsius * 9 / 5 + 32 : celsius)}°`;
const weatherMarks = [['clear-night', '🌙'], ['clear', '☀️'], ['partly-cloudy-day', '⛅'], ['partly-cloudy', '☁️'], ['cloudy', '☁️'], ['foggy', '🌫️'],
  ['possibly-thunder', '⛈️'], ['thunder', '⛈️'], ['possibly-rain', '🌦️'], ['rain', '🌧️'], ['possibly-s', '🌨️'], ['sleet', '🌨️'], ['snow', '❄️'], ['windy', '💨']];
const weatherMark = icon => (weatherMarks.find(([name]) => icon.startsWith(name)) || ['', ''])[1];

function renderWeather(weather) {
  $('weather').hidden = !weather;
  $('forecast').replaceChildren();
  if (!weather) return;
  const {current, days} = weather;
  $('weather-mark').textContent = current?.raining ? '🌧️' : weatherMark(weather.icon);
  $('temperature').textContent = current ? `${degrees(current.temp)}${american ? 'F' : 'C'}` : '';
  $('weather-text').textContent = current ? (current.raining ? 'Raining' : weather.conditions) : weather.message;
  const facts = [];
  if (current) {
    if (degrees(current.feels) !== degrees(current.temp)) facts.push(`Feels like ${degrees(current.feels)}`);
    if (current.humidity != null) facts.push(`Humidity ${Math.round(current.humidity)}%`);
    if (current.wind != null) {
      const speed = value => Math.round(american ? value * 2.23694 : value * 3.6);
      const from = current.direction == null ? '' : ` ${['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'][Math.round(current.direction / 45) % 8]}`;
      facts.push(speed(current.wind) || speed(current.gust || 0) ? `Wind${from} ${speed(current.wind)}${speed(current.gust || 0) > speed(current.wind) ? ` to ${speed(current.gust)}` : ''} ${american ? 'mph' : 'km/h'}` : 'No wind');
    }
    if (current.rain_day) facts.push(`Rain in 24 hours ${american ? `${(current.rain_day / 25.4).toFixed(2)} in` : `${current.rain_day.toFixed(1)} mm`}`);
  }
  $('weather-facts').textContent = facts.join(' · ');
  const today = new Date();
  const dayName = day => {
    const [month, number] = day.split('-').map(Number);
    if (month === today.getMonth() + 1 && number === today.getDate()) return 'Today';
    const date = new Date(today.getFullYear() + (month < today.getMonth() + 1 ? 1 : 0), month - 1, number);
    return date.toLocaleDateString([], {weekday: 'short'});
  };
  $('forecast').append(...days.slice(0, 4).map(day => {
    const box = el('div');
    box.title = day.conditions;
    box.append(el('small', dayName(day.day)), el('span', weatherMark(day.icon), 'mark'), el('span', [day.high, day.low].map(t => t == null ? '–' : degrees(t)).join(' / ')));
    if (day.chance >= 20) box.append(el('small', `${Math.round(day.chance)}% chance`));
    return box;
  }));
}

function renderIndexers(indexers) {
  $('indexers').hidden = !indexers;
  if (!indexers) return;
  const list = indexers.list || [];
  const rows = indexers.error ? [none(`Prowlarr: ${indexers.error}`)] : [];
  rows.push(...list.map(item => {
    const row = line(item.name, item.until ? `Failed. Next try ${localTime(item.until)}` : item.on ? '' : 'Switched off');
    row.append(el('span', null, `status-dot ${item.until ? 'down' : item.on ? 'up' : ''}`));
    row.title = item.until ? 'Not working' : item.on ? 'Working' : 'Switched off in Prowlarr';
    return row;
  }));
  $('indexer-rows').replaceChildren(...(rows.length ? rows : [none('Prowlarr has no indexers.')]));
}

// Slideshow
let slides = [];
let place = 0;
let paused = matchMedia('(prefers-reduced-motion: reduce)').matches;
let photoUrl = '';
function showSlide() {
  const photo = slides[place];
  $('slide').hidden = !photo;
  $('slide-pause').textContent = paused ? 'Play' : 'Pause';
  if (!photo) return;
  $('slide-picture').src = `/api/slides/${photo.file}`;
  const [year, month, number] = photo.day.split('-').map(Number);
  const day = year ? new Date(year, month - 1, number).toLocaleDateString([], {dateStyle: 'long'}) : '';
  $('slide-day').textContent = day;
  $('slide-picture').alt = day ? `Photo from ${day}` : 'Photo';
  $('slide').href = browserUrl(`${photoUrl}/photos/${photo.id}`);
}
function stepSlide(step) {
  if (!slides.length) return;
  place = (place + step + slides.length) % slides.length;
  showSlide();
}
$('slide-next').onclick = () => stepSlide(1);
$('slide-previous').onclick = () => stepSlide(-1);
$('slide-pause').onclick = () => { paused = !paused; showSlide(); };
setInterval(() => { if (!paused && !document.hidden) stepSlide(1); }, 12000);

function renderPhotos(photos) {
  $('photos').hidden = !photos;
  if (!photos) return;
  photoUrl = photos.url.replace(/\/$/, '');
  if (JSON.stringify(photos.slides) !== JSON.stringify(slides)) { slides = photos.slides; place = 0; showSlide(); }
  for (const id of ['slide-previous', 'slide-pause', 'slide-next']) $(id).hidden = slides.length < 2;
  const {library} = photos;
  const facts = library ? [`${library.photos.toLocaleString()} photos`, `${(library.videos || 0).toLocaleString()} videos`, library.size && size(library.size), library.people && `${library.people} ${library.people === 1 ? 'person' : 'people'}`] : [];
  $('photos-text').textContent = photos.error ? `Immich: ${photos.error}` : facts.filter(Boolean).join(' · ') || 'Getting the first photos…';
}

function render(data) {
  renderWeather(data.weather);
  renderIndexers(data.indexers);
  renderPhotos(data.photos);
  if (!editing) { latest = data; renderApps(); }
  renderComing(data.coming);
  renderPlaying(data.playing);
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
    box.append(line(host.name, host.late ? 'Not reporting' : ''));
    if (host.late) return box;
    if (host.cpu != null) box.append(usage('Processor', host.cpu, 90));
    if (host.memory != null) box.append(usage('Memory', host.memory, 90));
    if (host.raid) box.append(el('div', `${{resync: 'The RAID is syncing', recover: 'The RAID is rebuilding', check: 'A RAID check is running'}[host.raid] || `RAID: ${host.raid}`}. That keeps the drives busy.`, 'sub busy-note'));
    if (host.disk) box.append(usage('Fullest disk', host.disk.percent, data.disk_limit - 10, data.disk_limit),
      el('div', `${host.disk.name}, ${size(host.disk.free)} free`, 'sub usage-note'));
    if (host.busy) box.append(busyList(host.busy, 3, 3));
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

// The collector measures this machine and asks Plex within seconds, and the next look shows the result.
async function refresh() {
  if (document.hidden) return;
  await load();
  try { await post('/api/home/refresh', {}); } catch { return; }
  setTimeout(load, 5000);
}
refresh();
setInterval(refresh, 30000);
