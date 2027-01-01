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

function protection(volume) {
  const level = volume.raid?.level ? volume.raid.level.toUpperCase().replace('RAID', 'RAID ') : '';
  if (volume.raid?.missing) return el('span', 'A drive is missing', 'pill bad');
  if (volume.protected) return named('Protected', `${level}, ${volume.drives} drives`);
  if (volume.protected == null) return level || 'Not known';
  return named('Data is lost', volume.drives === 1 ? 'One drive, no copy' : level || 'No RAID');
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
  const seen = new Set();
  return places.filter(place => `${place.app} ${place.folder} ${place.volume}`.toLowerCase().includes(query)).map(place => {
    const kind = kindOf[place.volume] || '';
    const pill = el('span', {ssd: 'SSD', hdd: 'spinning', mixed: 'spinning, with cache'}[kind] || 'not known', `pill ${kind === 'ssd' ? 'up' : kind && place.work ? 'waiting' : ''}`);
    const name = el('div');
    name.append(el('div', place.app, 'asset-name'));
    const plan = host.targets.length && place.work && host.moves.find(move => move.app === place.app);
    if (plan && !plan.roots.length && !seen.has(place.app)) name.append(el('div', "In Docker's own storage", 'sub'));
    else if (plan && !seen.has(place.app)) {
      const button = el('button', 'How to move it', 'small');
      button.type = 'button';
      button.onclick = () => openMove(host, plan);
      name.append(button);
    }
    seen.add(place.app);
    return [name, named(place.folder, `${place.inside} in the app`), place.volume || '–', pill];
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
  const alone = host.volumes.filter(volume => volume.protected === false);
  if (alone.length) panel.append(el('p', `${alone.length === host.volumes.length ? 'None of the volumes here survives' : `${alone.map(volume => volume.name).join(', ')} ${alone.length === 1 ? 'does' : 'do'} not survive`} a failed drive. Keep a backup of what you cannot replace.`, 'drives-advice'));
  panel.append(el('h3', 'Volumes'));
  panel.append(host.volumes.length ? table(['Volume', 'Made of', 'If a drive fails', 'Used', 'Free'], host.volumes.map(volume => [
    el('span', volume.name, 'asset-name'), kinds[volume.kind] || 'Not known', protection(volume),
    `${Math.round(volume.percent)}% of ${size(volume.total)}`, size(volume.free)])) : el('p', 'No volumes are visible. Mount the NAS at /host to see them.', 'muted drives-note'));
  panel.append(el('h3', 'Drives'));
  panel.append(host.drives.length ? table(['Drive', 'Type', 'Used for', 'Busy', 'Answers in', 'Temperature'], host.drives.map(driveRow))
    : el('p', 'No drives are visible.', 'muted drives-note'));
  panel.append(el('h3', 'Where your apps keep their files'));
  if (!host.places.length) panel.append(el('p', 'Not known. It needs CC_DOCKER=1, the Docker socket, and the NAS mounted at /host.', 'muted drives-note'));
  else {
    const movable = host.moves.filter(move => move.roots.length).length;
    if (movable || host.done) {
      const all = movable + host.done;
      const box = el('div', null, 'progress');
      const bar = el('div', null, 'meter'), fill = el('span');
      fill.style.width = `${100 * host.done / all}%`;
      bar.append(fill);
      box.append(bar, el('span', `${host.done} of ${all} apps have their settings on SSDs`, 'sub'));
      panel.append(box);
    }
    if (host.left.length) panel.append(leftovers(host.left));
    const rows = appRows(host);
    panel.append(rows.length ? table(['App', 'Folder', 'Volume', 'Drive'], rows) : el('p', 'Nothing matches.', 'muted drives-note'));
  }
  return panel;
}

function leftovers(folders) {
  const box = el('details', null, 'left');
  box.append(el('summary', `${folders.length} old ${folders.length === 1 ? 'copy' : 'copies'} left after moving`));
  const list = el('ul');
  list.append(...folders.map(folder => el('li', folder)));
  box.append(el('p', 'When the apps have worked from their new place for a week or two, you can delete these in the file manager of your NAS.', 'sub'), list);
  return box;
}

// How to move one app. Command Center never moves anything itself.
let moving = null;
const quote = text => `'${text.replaceAll("'", "'\\''")}'`;
const parentOf = path => path.slice(0, path.lastIndexOf('/'));

// The clipboard of the browser works only over https, so there is an older way for a home network.
async function copyText(text, button) {
  let done = false;
  try { await navigator.clipboard.writeText(text); done = true; } catch {
    const area = el('textarea', text, 'off-screen');
    $('move-dialog').append(area);
    area.select();
    try { done = document.execCommand('copy'); } catch { /* the text can still be selected by hand */ }
    area.remove();
  }
  button.textContent = done ? 'Copied' : 'Select and copy it by hand';
  setTimeout(() => { button.textContent = 'Copy'; }, 2000);
}

function code(text) {
  const box = el('div', null, 'code');
  const button = el('button', 'Copy', 'small');
  button.type = 'button';
  button.onclick = () => copyText(text, button);
  box.append(el('pre', text), button);
  return box;
}

function step(title, ...content) {
  const item = el('li');
  item.append(el('strong', title), ...content.filter(Boolean));
  return item;
}

function showMove() {
  const {host, plan} = moving;
  const base = $('move-to').value.trim().replace(/\/+$/, '');
  const usable = /^\/[^\n]+$/.test(base) && !plan.roots.some(root => base === root || base.startsWith(`${root}/`) || root.startsWith(`${base}/`));
  $('move-error').textContent = usable ? '' : 'Enter a full path, such as /share/Volume7/Docker, that is not the folder it is in now.';
  const target = host.targets.find(item => item.volume === $('move-volume').value);
  $('move-note').textContent = target?.protected === false ? 'This volume is one drive without a copy, so make a backup of this folder now and then.' : '';
  if (!usable) return $('move-steps').replaceChildren();
  const steps = [];
  const places = plan.names.map(name => `${base}/${name}`);
  const stop = [plan.app, ...plan.with];
  steps.push(step(`Stop ${stop.length === 1 ? plan.app : 'these together'}`, el('p', `In Portainer, stop the stack of ${stop.join(', ')}. A database that is copied while it runs can be damaged.`)));
  steps.push(step('See how large it is', code(`sudo du -sh ${plan.roots.map(quote).join(' ')}`),
    plan.media && el('p', 'This folder also holds media or downloads. They move along.')));
  const copies = plan.roots.map((root, i) => `[ -e ${quote(places[i])} ] && echo 'Already there. Nothing was copied.' || sudo cp -a ${quote(root)} ${quote(places[i])}`);
  steps.push(step('Copy it', code([`sudo mkdir -p ${[...new Set(places.map(parentOf))].map(quote).join(' ')}`, ...copies, `sudo du -sh ${plan.roots.flatMap((root, i) => [root, places[i]]).map(quote).join(' ')}`].join('\n')),
    el('p', 'The sizes at the end should be nearly the same.')));
  const lines = el('div', null, 'table-wrap');
  lines.append(table(['Change this in the stack', 'To this'], plan.folders.map(folder => {
    const i = plan.roots.findIndex(item => folder === item || folder.startsWith(`${item}/`));
    return [el('code', folder), el('code', `${places[i]}${folder.slice(plan.roots[i].length)}`)];
  })));
  steps.push(step('Change the paths and start it', lines, el('p', `Update the stack in Portainer. Then open ${plan.app} and check that your settings are there.`)));
  steps.push(step('Put the old folder aside', code(plan.roots.map(root => `sudo mv ${quote(root)} ${quote(`${root}.old`)}`).join('\n')),
    el('p', 'Do this only when the app works. If something is wrong later, this is your way back.')));
  $('move-steps').replaceChildren(...steps);
  $('move-own').textContent = plan.own ? `${plan.own === 1 ? 'One folder of this app is' : `${plan.own} folders of this app are`} in Docker's own storage. That cannot be moved this way, so it is left out.` : '';
}

function openMove(host, plan) {
  moving = {host, plan};
  $('move-title').textContent = `Move ${plan.app}`;
  $('move-warning').textContent = /portainer/i.test(plan.app) ? 'You need Portainer to move the other apps, so leave it for last.'
    : /command-center/i.test(plan.app) ? 'This page stops working while you do this. Copy the steps somewhere first.' : '';
  $('move-volume').replaceChildren(...host.targets.map(target => { const option = el('option', `${target.volume}, ${size(target.free)} free`); option.value = target.volume; return option; }));
  let last = null;
  try { last = JSON.parse(localStorage.getItem('move-to')); } catch { /* only a convenience */ }
  const known = last && last.host === host.name && host.targets.find(target => target.volume === last.volume);
  $('move-volume').value = (known || host.targets[0]).volume;
  $('move-to').value = known ? last.folder : host.targets[0].folder;
  showMove();
  $('move-dialog').showModal();
  $('move-dialog').scrollTop = 0;
}
function keepChoice() {
  try { localStorage.setItem('move-to', JSON.stringify({host: moving.host.name, volume: $('move-volume').value, folder: $('move-to').value})); } catch { /* as above */ }
}
$('move-volume').onchange = () => { $('move-to').value = moving.host.targets.find(target => target.volume === $('move-volume').value).folder; keepChoice(); showMove(); };
$('move-to').oninput = () => { keepChoice(); showMove(); };
$('move-close').onclick = () => $('move-dialog').close();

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
