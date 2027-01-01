const $ = id => document.getElementById(id);
let data = null;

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

async function request(url, method = 'GET', body) {
  const options = {method};
  if (body) {
    options.headers = {'Content-Type': 'application/json'};
    options.body = JSON.stringify(body);
  }
  const response = await fetch(url, options);
  const result = await response.json();
  if (!response.ok) throw Error(result.error || 'Request failed');
  return result;
}

// Ports the browser can open.
const securePorts = new Set([443, 3001, 8443, 9443]);
function openLink(container, port) {
  const onThisMachine = !port.host || port.host === '127.0.0.1';
  const host = container.address || (onThisMachine ? location.hostname : port.host);
  const link = el('a', String(port.port));
  link.href = `${securePorts.has(port.port) ? 'https' : 'http'}://${host}:${port.port}`;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

// The address the collector uses to check a container: this machine, or the one it runs on.
const containerAddress = (container, port) => container.address || port.host || '127.0.0.1';
function watchTarget(container) {
  const port = container.published[0];
  const address = `${containerAddress(container, port)}:${port.port}`;
  if (container.is_database) return address;
  return `${securePorts.has(port.port) ? 'https' : 'http'}://${address}`;
}

function isWatched(container) {
  const here = container.address ? [container.address] : ['127.0.0.1', 'localhost', data.local_address, location.hostname];
  const addresses = new Set(container.published.flatMap(port =>
    [...here, port.host].filter(Boolean).map(host => `${host}:${port.port}`)));
  return data.services.some(service => addresses.has(service.target.replace(/^https?:\/\//, '').split('/')[0]));
}

// Two machines can run a container with the same name.
function watchName(container) {
  const taken = new Set(data.services.map(service => service.name.toLowerCase()));
  const name = container.name.slice(0, 60);
  return taken.has(name.toLowerCase()) ? `${container.name.slice(0, 30)} (${(container.host || 'this machine').slice(0, 25)})` : name;
}

function size(bytes) {
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let i = 0;
  while (bytes >= 1000 && i < units.length - 1) { bytes /= 1000; i++; }
  return `${bytes >= 100 || i < 3 ? Math.round(bytes) : bytes.toFixed(1)} ${units[i]}`;
}

function duration(seconds) {
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor(seconds % 86400 / 3600);
  return days ? `${days} d ${hours} h` : `${hours} h ${Math.floor(seconds % 3600 / 60)} min`;
}

function meter(percent, limit) {
  const bar = el('div', null, 'meter');
  const fill = el('span', null, percent >= limit ? 'full' : percent >= limit - 10 ? 'high' : '');
  fill.style.width = `${Math.min(100, percent)}%`;
  bar.append(fill);
  return bar;
}

function volumeRow(volume) {
  const row = el('div', null, 'volume');
  const head = el('div', null, 'volume-head');
  head.append(el('span', volume.name, 'asset-name'),
    el('span', `${size(volume.free)} free of ${size(volume.total)} · ${Math.round(volume.percent)}%`, 'sub'));
  row.append(head, meter(volume.percent, data.disk_limit));
  const raid = volume.raid;
  if (raid && raid.missing) row.append(el('span', `RAID is missing ${raid.missing} drive${raid.missing > 1 ? 's' : ''}`, 'pill bad'));
  if (raid && raid.action) row.append(el('span', {resync: 'RAID is syncing', recover: 'RAID is rebuilding', check: 'RAID check running'}[raid.action] || `RAID: ${raid.action}`, 'pill waiting'));
  return row;
}

function hostCard(host) {
  const card = el('article', null, 'host');
  const head = el('div', null, 'host-head');
  const raidBad = host.volumes.some(v => v.raid && v.raid.missing);
  const diskFull = host.volumes.some(v => v.percent >= data.disk_limit);
  const [text, pill] = host.late ? ['not reporting', 'bad'] : raidBad ? ['RAID problem', 'bad'] : diskFull ? ['disk full', 'bad'] : ['ok', 'up'];
  head.append(el('h3', host.name), el('span', text, `pill ${pill}`));
  card.append(head);
  const facts = el('dl', null, 'facts');
  const fact = (label, value) => { const d = el('div'); d.append(el('dt', label), el('dd', value)); facts.append(d); };
  if (host.cpu != null) fact('Processor', `${Math.round(host.cpu)}%`);
  if (host.memory_total && host.memory_used != null) fact('Memory', `${Math.round(100 * host.memory_used / host.memory_total)}% of ${(host.memory_total / 2 ** 30).toFixed(0)} GB`);
  if (host.cpu_temp != null) fact('Processor temp', `${host.cpu_temp} °C`);
  if (host.drive_temp != null) fact('Hottest drive', `${host.drive_temp} °C`);
  if (host.uptime != null) fact('Running for', duration(host.uptime));
  card.append(facts, ...host.volumes.map(volumeRow));
  if (!host.volumes.length) card.append(el('p', 'No volumes visible. Mount the NAS at /host to see them.', 'sub'));
  if (host.busy && !host.late) card.append(busyList(host.busy, 8, 1));
  const foot = el('div', null, 'host-foot');
  foot.append(el('span', `Reported ${localTime(host.seen_at)}`, 'sub'));
  if (host.source === 'agent') {
    const forget = el('button', 'Forget');
    forget.onclick = () => act(() => request(`/api/hosts/${encodeURIComponent(host.name)}`, 'DELETE'), `${host.name} removed.`);
    foot.append(forget);
  }
  card.append(foot);
  return card;
}

function deviceTile(device) {
  const online = {up: 'online', down: 'offline'}[device.status] || 'waiting';
  const tile = el('button', null, `tile ${online}`);
  tile.type = 'button';
  tile.onclick = () => showHistory(`asset:${device.id}`);
  tile.title = device.detail || 'Waiting for the first check';
  const place = device.location && !device.name.includes(device.location) ? device.location : device.ip;
  tile.append(el('div', device.name, 'asset-name'),
    el('div', online === 'online' ? [place, device.uptime < 100 ? `${device.uptime}% today` : ''].filter(Boolean).join(' · ')
      : online === 'offline' ? device.detail : 'Checking…', 'sub'));
  return tile;
}

function serviceRow(service) {
  const row = el('tr');
  const name = el('td');
  name.append(el('div', service.name, 'asset-name'), el('div', service.target, 'sub'));
  const status = el('td');
  status.append(el('span', service.status, `pill ${service.status}`));
  const history = el('td');
  const bars = el('button', null, 'bars');
  bars.type = 'button';
  bars.setAttribute('aria-label', `History of ${service.name}`);
  bars.onclick = () => showHistory(service.name);
  bars.append(...service.recent.map(result => el('span', null, result)));
  history.append(bars, el('div', service.uptime == null ? 'No checks yet' : `${service.uptime}% up`, 'sub'));
  const actions = el('td');
  if (service.source === 'page') {
    const remove = el('button', 'Remove');
    remove.onclick = () => act(() => request(`/api/services/${encodeURIComponent(service.name)}`, 'DELETE'),
      `${service.name} removed.`);
    actions.append(remove);
  } else {
    actions.append(el('span', 'From settings', 'sub'));
  }
  row.append(name, status, history, el('td', service.detail || 'Waiting for the first check'), actions);
  return row;
}

function containerRow(container, running) {
  const row = el('tr');
  const image = el('td', container.image_short);
  image.title = container.image;
  const status = el('td');
  const crashed = !running && /^Exited \((?!0\))/.test(container.status);
  const kind = container.health || (crashed ? 'crashed' : running ? 'running' : 'stopped');
  const pill = kind === 'unhealthy' || kind === 'crashed' ? 'bad' : kind;
  if (running) status.append(el('span', kind, `pill ${pill}`));
  status.append(el('div', container.status, 'sub'));
  const name = el('td');
  name.append(el('div', container.name, 'asset-name'));
  if (data.containers.some(other => other.host !== container.host)) name.append(el('div', container.host, 'sub'));
  row.append(name, image, status);
  if (running) {
    const links = el('td');
    links.append(...container.published.slice(0, 4).map(port => openLink(container, port)));
    const actions = el('td');
    if (isWatched(container)) actions.append(el('span', 'Watched', 'sub'));
    else if (container.published.length) {
      const watch = el('button', 'Watch');
      watch.onclick = () => act(() => watchContainer(container), `Now watching ${container.name}.`, true);
      actions.append(watch);
    }
    row.append(links, actions);
  }
  return row;
}

const watchContainer = container =>
  request('/api/services', 'POST', {name: watchName(container), target: watchTarget(container)});
const watchable = () => data.containers.filter(c => c.state === 'running' && c.published.length && !isWatched(c));

function render() {
  const {services, containers} = data;
  const up = services.filter(s => s.status === 'up').length;
  const down = services.filter(s => s.status === 'down').length;
  const running = containers.filter(c => c.state === 'running');
  const stopped = containers.filter(c => c.state !== 'running');
  $('services-up').textContent = up;
  $('services-note').textContent = `of ${services.length} watched`;
  $('services-down').textContent = down;
  $('containers-up').textContent = running.length;
  $('containers-note').textContent = `${stopped.length} stopped`;
  $('alerts').textContent = data.alerts_on ? 'On' : 'Off';
  $('alerts-note').textContent = data.alerts_on ? 'You are told when something breaks' : 'Set CC_ALERT_URL to turn on';
  $('test-alert').hidden = !data.alerts_on;
  $('checked').textContent = data.collector_at ? `Last checked ${localTime(data.collector_at)}` : '';
  const notes = [];
  if (!data.collector_running) notes.push('The collector is not running, so nothing is checked automatically.');
  if (data.containers_error) notes.push(`Containers could not be read: ${data.containers_error}`);
  if (data.backup && data.backup.error) notes.push(data.backup.error);
  $('backup').textContent = data.backup && data.backup.latest ? `Last backup: ${data.backup.latest}. ${data.backup.count} kept in ${data.backup.folder}` : '';
  $('notice').textContent = notes.join(' ');
  $('notice').hidden = !notes.length;

  $('services-down').className = down ? '' : 'calm';
  const order = {down: 0, waiting: 1, up: 2};
  const devices = [...data.devices].sort((a, b) => order[a.status] - order[b.status]);
  const offline = devices.filter(d => d.status === 'down').length;
  $('devices-up').textContent = devices.filter(d => d.status === 'up').length;
  $('devices-note').textContent = offline ? `${offline} offline` : `of ${devices.length} watched`;
  $('device-tiles').replaceChildren(...devices.map(deviceTile));
  $('devices-empty').hidden = !!devices.length;
  $('hosts').replaceChildren(...data.hosts.map(hostCard));
  $('certificates').hidden = !data.certificates.length;
  $('certificate-rows').replaceChildren(...data.certificates.map(item => {
    const row = el('div', null, 'home-line');
    const day = new Date(item.until).toLocaleDateString([], {dateStyle: 'medium'});
    const left = item.days < 0 ? `ended on ${day}` : `until ${day}, ${item.days} ${item.days === 1 ? 'day' : 'days'} left`;
    row.append(el('span', item.name, 'asset-name'), el('span', left + (item.own ? ' · made by the device itself' : ''), 'sub'));
    if (item.soon) row.append(el('span', item.days < 0 ? 'ended' : 'ends soon', 'pill waiting'));
    return row;
  }));
  $('hosts-empty').hidden = !!data.hosts.length;
  $('service-rows').replaceChildren(...services.map(serviceRow));
  $('service-table').hidden = !services.length;
  $('service-empty').hidden = !!services.length;

  const query = $('filter').value.toLowerCase();
  const matches = c => `${c.name} ${c.image} ${c.host}`.toLowerCase().includes(query);
  $('running-rows').replaceChildren(...running.filter(matches).map(c => containerRow(c, true)));
  $('stopped-rows').replaceChildren(...stopped.filter(matches).map(c => containerRow(c, false)));
  $('stopped-title').textContent = `Stopped containers (${stopped.filter(matches).length})`;
  $('stopped').hidden = !stopped.length;
  $('container-table').hidden = !containers.length;
  $('filter').hidden = !containers.length;
  $('watch-all').hidden = !watchable().length;
  $('containers-at').textContent = containers.length ? `As of ${localTime(data.containers_at)}` : '';
  $('container-empty').hidden = !!containers.length;
  $('container-empty').textContent = data.containers_on
    ? 'No containers recorded yet.' : 'The container list is off. Set CC_DOCKER=1 to turn it on.';
}

async function load() {
  try {
    data = await request('/api/status');
    render();
  } catch (error) {
    $('notice').textContent = `Could not load the status: ${error.message}`;
    $('notice').hidden = false;
  }
}

const wait = seconds => new Promise(resolve => setTimeout(resolve, seconds * 1000));

async function checkNow() {
  const before = data && data.collector_at;
  const {queued} = await request('/api/services/run', 'POST');
  for (let i = 0; queued && i < 20; i++) {
    await wait(1.5);
    await load();
    if (data.collector_at !== before) break;
  }
  await load();
}

async function act(action, done, check = false) {
  $('message').textContent = '';
  try {
    await action();
    $('message').textContent = done;
    await load();
    if (check) await checkNow();
  } catch (error) {
    $('message').textContent = error.message;
  }
}

$('filter').oninput = render;
$('show-add').onclick = () => { $('add-form').hidden = false; $('add-form').elements.name.focus(); };
$('cancel-add').onclick = () => { $('add-form').hidden = true; };
$('add-form').onsubmit = event => {
  event.preventDefault();
  const form = event.currentTarget;
  const values = Object.fromEntries(new FormData(form));
  act(async () => {
    await request('/api/services', 'POST', values);
    form.reset();
    form.hidden = true;
  }, `Now watching ${values.name}.`, true);
};
$('watch-all').onclick = () => {
  const list = watchable();
  act(async () => { for (const container of list) { await watchContainer(container); data.services = (await request('/api/status')).services; } },
    `Now watching ${list.length} more.`, true);
};
$('check-now').onclick = async event => {
  const button = event.currentTarget;
  button.disabled = true;
  button.textContent = 'Checking…';
  await act(checkNow, '');
  button.disabled = false;
  button.textContent = 'Check now';
};
$('test-alert').onclick = () => act(async () => {
  await request('/api/alerts/test', 'POST');
  for (let i = 0; i < 10; i++) {
    await wait(1.5);
    await load();
    if (data.alert_test_result) return;
  }
}, 'Sending…').then(() => {
  if (data.alert_test_result) $('message').textContent = data.alert_test_result;
});

// The sections fill in after the page opens, so go to the one in the address again.
load().then(() => { if (location.hash.length > 1) document.getElementById(location.hash.slice(1))?.scrollIntoView(); });
setInterval(() => { if (!document.hidden) load(); }, 30000);
