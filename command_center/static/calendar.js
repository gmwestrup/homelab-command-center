const $ = id => document.getElementById(id);
const kinds = {radarr: 'Movies', sonarr: 'TV', lidarr: 'Music'};
let days = new Map(); // {'2031-02-03': [event, …]}
let events = [];
let month = new Date();
let chosen = '';
let off = [];
try { off = JSON.parse(localStorage.getItem('calendar-off')) || []; } catch { /* the choice is only a convenience */ }

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

const keyOf = date => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
const dateOf = key => new Date(...key.split('-').map((n, i) => n - (i === 1)));

function showDay(key) {
  chosen = key;
  for (const cell of $('days').children) cell.setAttribute('aria-pressed', String(cell.dataset.day === key));
  $('day-title').textContent = dateOf(key).toLocaleDateString([], {weekday: 'long', month: 'long', day: 'numeric'});
  const list = days.get(key) || [];
  $('day-rows').replaceChildren(...(list.length ? list.map(event => {
    const row = el('div', null, 'home-line');
    const time = event.at ? new Date(event.at).toLocaleTimeString([], {timeStyle: 'short'}) : '';
    row.append(el('span', null, `kind-dot ${event.app}`), el('span', event.title, 'asset-name'),
      el('span', [event.note, time, event.have && 'in your library'].filter(Boolean).join(' · '), 'sub'));
    return row;
  }) : [el('p', 'Nothing comes out on this day.', 'muted home-none')]));
}

function showMonth() {
  days = new Map();
  for (const event of events.filter(item => !off.includes(item.app))) {
    const key = event.day || keyOf(new Date(event.at));
    days.set(key, [...(days.get(key) || []), event]);
  }
  const first = new Date(month.getFullYear(), month.getMonth(), 1);
  const now = new Date();
  const distance = (first.getFullYear() - now.getFullYear()) * 12 + first.getMonth() - now.getMonth();
  $('month-title').textContent = first.toLocaleDateString([], {month: 'long', year: 'numeric'});
  $('previous').disabled = distance <= -2;
  $('next').disabled = distance >= 3;
  const cells = [];
  const date = new Date(first);
  date.setDate(1 - first.getDay());
  do {
    for (let i = 0; i < 7; i++, date.setDate(date.getDate() + 1)) {
      const key = keyOf(date);
      const list = days.get(key) || [];
      const cell = el('button', null, `calendar-day${date.getMonth() === first.getMonth() ? '' : ' other'}${key === keyOf(now) ? ' today' : ''}`);
      cell.type = 'button';
      cell.dataset.day = key;
      cell.setAttribute('aria-label', `${date.toLocaleDateString([], {month: 'long', day: 'numeric'})}, ${list.length} ${list.length === 1 ? 'release' : 'releases'}`);
      cell.append(el('span', date.getDate(), 'number'));
      for (const event of list.slice(0, 3)) cell.append(el('span', event.title, `event ${event.app}${event.have ? ' had' : ''}`));
      if (list.length > 3) cell.append(el('span', `+${list.length - 3} more`, 'event more'));
      cell.onclick = () => showDay(key);
      cells.push(cell);
    }
  } while (date.getMonth() === first.getMonth());
  $('days').replaceChildren(...cells);
  const inMonth = key => dateOf(key).getMonth() === first.getMonth() && dateOf(key).getFullYear() === first.getFullYear();
  showDay(chosen && inMonth(chosen) ? chosen : distance === 0 ? keyOf(now) : keyOf(first));
}

function showKinds() {
  const used = Object.keys(kinds).filter(kind => events.some(event => event.app === kind));
  $('kinds').replaceChildren(...used.map(kind => {
    const label = el('label', null, 'check');
    const box = el('input');
    box.type = 'checkbox';
    box.checked = !off.includes(kind);
    box.onchange = () => {
      off = box.checked ? off.filter(other => other !== kind) : [...off, kind];
      try { localStorage.setItem('calendar-off', JSON.stringify(off)); } catch { /* as above */ }
      showMonth();
    };
    label.append(box, el('span', null, `kind-dot ${kind}`), kinds[kind]);
    return label;
  }));
}

const step = n => () => { month = new Date(month.getFullYear(), month.getMonth() + n, 1); showMonth(); };
$('previous').onclick = step(-1);
$('next').onclick = step(1);
$('today').onclick = () => { month = new Date(); chosen = keyOf(month); showMonth(); };

for (let i = 0; i < 7; i++) $('weekdays').append(el('span', new Date(2023, 0, 1 + i).toLocaleDateString([], {weekday: 'short'})));

async function load() {
  try {
    const response = await fetch('/api/calendar');
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Request failed');
    $('notice').hidden = true;
    $('setup').hidden = !!data;
    $('month').hidden = !data;
    if (!data) return;
    events = data.events;
    $('checked').textContent = `Updated ${new Date(data.at).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'})}`;
    showKinds();
    showMonth();
  } catch (error) {
    $('notice').textContent = `Could not load the calendar: ${error.message}`;
    $('notice').hidden = false;
  }
}

load();
setInterval(() => { if (!document.hidden) load(); }, 600000);
