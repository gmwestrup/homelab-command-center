const $ = id => document.getElementById(id);
let data = null;
let selected = null;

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

const entryOf = ip => data.addresses[ip] || {state: 'free', assets: [], devices: []};

function nameOf(ip) {
  const {assets, devices} = entryOf(ip);
  const online = devices.find(device => device.online);
  if (online && online.name) return online.name;
  if (online && !assets.length) return online.hostname || 'Not identified';
  return assets.map(asset => asset.name).join(', ') || (devices[0] && (devices[0].name || devices[0].hostname)) || '';
}

const stateText = {online: 'Online', unknown: 'Online, not identified', offline: 'Not online now', conflict: 'Conflict', free: 'Free'};

function matches(ip, query) {
  const {assets, devices} = entryOf(ip);
  return [ip, ...assets.map(a => `${a.name} ${a.category}`), ...devices.map(d => `${d.mac} ${d.name} ${d.hostname} ${d.maker}`)]
    .join(' ').toLowerCase().includes(query);
}

function blockMap(block) {
  const box = el('div', null, 'map-block');
  const free = block.usable - block.used;
  const head = el('div', null, 'map-head');
  head.append(el('strong', block.range), el('span', `${block.used} in use · ${free} free`, 'sub'));
  const grid = el('div', null, 'map-grid');
  const query = $('filter').value.trim().toLowerCase();
  for (let i = 0; i < block.size; i++) {
    const last = block.start + i;
    const ip = `${block.prefix}.${last}`;
    const reserved = block.size > 2 && (i === 0 || i === block.size - 1);
    const {state} = entryOf(ip);
    const cell = el('button', String(last), reserved ? 'reserved' : state);
    cell.type = 'button';
    cell.disabled = reserved;
    const label = reserved ? `${ip} is reserved` : [ip, nameOf(ip), stateText[state]].filter(Boolean).join(' - ');
    cell.title = label;
    cell.setAttribute('aria-label', label);
    if (query && !matches(ip, query)) cell.classList.add('dim');
    if (ip === selected) cell.classList.add('selected');
    cell.onclick = () => { selected = selected === ip ? null : ip; render(); };
    grid.append(cell);
  }
  box.append(head, grid);
  return box;
}

function showDetail() {
  const box = $('detail');
  box.hidden = !selected;
  if (!selected) return;
  const {state, assets, devices} = entryOf(selected);
  const head = el('div', null, 'map-head');
  head.append(el('strong', selected), el('span', stateText[state], `pill ${{online: 'up', conflict: 'down', unknown: 'unknown'}[state] || 'waiting'}`));
  box.replaceChildren(head);
  for (const asset of assets) box.append(el('p', `Written on the asset ${asset.name} (${asset.category})`));
  for (const device of devices) {
    const about = [device.name || device.hostname || 'Not identified', device.mac, device.maker].filter(Boolean).join(' · ');
    box.append(el('p', about), el('p', device.online ? `Online. First seen here ${localTime(device.first_seen)}`
      : `Last seen ${localTime(device.last_seen)}`, 'sub'));
  }
  if (state === 'free') box.append(el('p', 'Nothing is recorded here, and nothing was seen in the last 30 days. Before you use it, check that your router does not hand it out.', 'sub'));
  if (state !== 'free') {
    const link = el('a', 'Open web page', 'button');
    link.href = `http://${selected}`;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    box.append(link);
  }
}

function issueRow(issue) {
  const row = el('div', null, 'media-row');
  const main = el('div', null, 'media-main');
  main.append(el('div', issue.text, 'asset-name'));
  row.append(main);
  if (issue.kind === 'moved') {
    const fix = el('button', `Use ${issue.ip}`);
    fix.onclick = () => useAddress([issue.asset_id]);
    row.append(fix);
  } else {
    const show = el('button', 'Show');
    show.onclick = () => { selected = issue.ip; render(); $('detail').scrollIntoView({block: 'center'}); };
    row.append(show);
  }
  return row;
}

async function useAddress(ids) {
  try {
    const response = await fetch('/api/network/use-address', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ids})});
    const result = await response.json();
    if (!response.ok) throw Error(result.error || 'Request failed');
    $('message').textContent = `Updated ${result.changed} ${result.changed === 1 ? 'asset' : 'assets'}.`;
    await load();
  } catch (error) {
    $('message').textContent = error.message;
  }
}

function render() {
  const entries = Object.entries(data.addresses);
  const unknown = entries.filter(([, entry]) => entry.devices.some(d => d.online) && !entry.devices.some(d => d.online && d.name)).length;
  $('online').textContent = entries.filter(([, entry]) => entry.devices.some(d => d.online)).length;
  $('unknown').textContent = unknown;
  $('unknown').className = unknown ? '' : 'calm';
  const free = data.blocks.reduce((sum, block) => sum + block.usable - block.used, 0);
  $('free').textContent = data.blocks.length ? free : '—';
  const next = data.blocks.flatMap(block => Array.from({length: block.size}, (_, i) => i)
    .filter(i => block.size <= 2 || (i > 0 && i < block.size - 1)).map(i => `${block.prefix}.${block.start + i}`)).find(ip => !data.addresses[ip]);
  $('free-note').textContent = next ? `First one: ${next}` : '';
  $('issue-count').textContent = data.issues.length;
  $('issue-count').className = 'calm';

  const notes = [];
  if (data.scan_error) notes.push(`The network could not be scanned: ${data.scan_error}`);
  else if (!data.scanning) notes.push('Scanning is off, so this page only knows what is written on your assets. Set CC_SCAN_NETWORKS to turn it on.');
  else if (!data.sweeping) notes.push('Only devices this machine talked to recently are shown as online. Set CC_SCAN_SWEEP=1 to find all of them.');
  $('notice').textContent = notes.join(' ');
  $('notice').hidden = !notes.length;
  $('checked').textContent = data.scanned_at ? `Scanned ${localTime(data.scanned_at)}` : '';

  const moved = data.issues.filter(issue => issue.kind === 'moved');
  $('issues').hidden = !data.issues.length && !$('message').textContent;
  $('fix-all').hidden = moved.length < 2;
  $('fix-all').textContent = `Update all ${moved.length} moved`;
  $('fix-all').onclick = () => useAddress(moved.map(issue => issue.asset_id));
  $('issue-rows').replaceChildren(...data.issues.map(issueRow));

  const arrivals = entries.flatMap(([ip, entry]) => entry.devices.filter(d => d.new).map(d => ({ip, ...d})))
    .sort((a, b) => b.first_seen.localeCompare(a.first_seen));
  $('arrivals').hidden = !arrivals.length;
  $('arrival-rows').replaceChildren(...arrivals.map(device => {
    const row = el('div', null, 'media-row');
    const main = el('div', null, 'media-main');
    main.append(el('div', device.hostname || device.ip, 'asset-name'),
      el('div', [device.ip, device.mac, device.maker].filter(Boolean).join(' · '), 'sub'));
    row.append(main, el('div', `First seen ${localTime(device.first_seen)}`, 'sub'));
    return row;
  }));
  $('maps').replaceChildren(...data.blocks.map(blockMap));
  showDetail();
}

async function load() {
  try {
    const response = await fetch('/api/network');
    const answer = await response.json();
    if (!response.ok) throw Error(answer.error || 'Request failed');
    data = answer;
    render();
  } catch (error) {
    $('notice').textContent = `Could not load the network: ${error.message}`;
    $('notice').hidden = false;
  }
}

$('filter').oninput = () => data && render();
load();
setInterval(() => { if (!document.hidden) load(); }, 60000);
