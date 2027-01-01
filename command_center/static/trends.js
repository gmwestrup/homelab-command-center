const $ = id => document.getElementById(id);
const NS = 'http://www.w3.org/2000/svg';
let range = 'week';
try { range = localStorage.getItem('trend-range') || range; } catch { /* only a convenience */ }

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function svg(tag, attributes) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  return node;
}
const size = value => {
  const amount = Math.abs(value);
  return amount >= 1e12 ? `${(amount / 1e12).toFixed(1)} TB` : amount >= 1e10 ? `${Math.round(amount / 1e9)} GB` : `${(amount / 1e9).toFixed(1)} GB`;
};
const inWords = days => days < 1 ? 'Within a day' : days < 14 ? `In about ${Math.round(days)} day${Math.round(days) === 1 ? '' : 's'}`
  : days < 70 ? `In about ${Math.round(days / 7)} weeks` : `In about ${Math.round(days / 30.4)} months`;

// [title, place in a point, unit]
const measures = [['Processor', 1, '%'], ['Memory', 2, '%'], ['Processor temperature', 3, '°C']];

function axisTimes(start, end) {
  const times = [];
  const date = new Date(start * 1000);
  const add = options => { if (date / 1000 >= start) times.push([date / 1000, options.hour ? date.toLocaleTimeString([], options) : date.toLocaleDateString([], options)]); };
  if (range === 'day') {
    date.setMinutes(0, 0, 0);
    for (; date / 1000 <= end; date.setHours(date.getHours() + 1)) if (date.getHours() % 6 === 0) add({hour: 'numeric'});
  } else if (range === 'year') {
    date.setDate(1);
    date.setHours(0, 0, 0, 0);
    for (; date / 1000 <= end; date.setMonth(date.getMonth() + 1)) if (date.getMonth() % 3 === 0) add({month: 'short'});
  } else {
    date.setHours(0, 0, 0, 0);
    const every = range === 'week' ? 2 : 7;
    for (let i = 0; date / 1000 <= end; i++, date.setDate(date.getDate() + 1)) if (i % every === 1) add(range === 'week' ? {weekday: 'short'} : {month: 'short', day: 'numeric'});
  }
  return times;
}

function graph(title, unit, points, data) {
  const figure = el('figure', null, 'graph');
  const values = points.map(point => point[1]);
  const average = values.reduce((sum, value) => sum + value, 0) / values.length;
  const head = el('figcaption');
  head.append(el('span', title), el('span', `${Math.round(average)}${unit} on average`, 'average'));
  figure.append(head);
  const width = 420, height = 130, left = 30, right = 6, top = 8, bottom = 20;
  const low = unit === '%' ? 0 : Math.floor((Math.min(...values) - 3) / 10) * 10;
  const high = unit === '%' ? 100 : Math.max(low + 20, Math.ceil((Math.max(...values) + 3) / 10) * 10);
  const x = at => left + (width - left - right) * (at - data.start) / (data.end - data.start);
  const y = value => top + (height - top - bottom) * (1 - (value - low) / (high - low));
  const picture = svg('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img',
    'aria-label': `${title}: ${Math.round(average)}${unit} on average, from ${Math.round(Math.min(...values))} to ${Math.round(Math.max(...values))}${unit} in this time. The numbers are in the table below.`});
  for (const value of [low, (low + high) / 2, high]) {
    picture.append(svg('line', {x1: left, x2: width - right, y1: y(value), y2: y(value), class: 'grid-line'}));
    const label = svg('text', {x: left - 6, y: y(value) + 3.5, 'text-anchor': 'end'});
    label.textContent = value;
    picture.append(label);
  }
  for (const [at, text] of axisTimes(data.start, data.end)) {
    const label = svg('text', {x: Math.min(width - 14, Math.max(left + 10, x(at))), y: height - 4, 'text-anchor': 'middle'});
    label.textContent = text;
    picture.append(label);
  }
  // The line is broken where nothing was reported.
  const gap = 3.5 * Math.max(data.step, 600);
  const path = points.map(([at, value], i) => `${i && at - points[i - 1][0] <= gap ? 'L' : 'M'}${x(at).toFixed(1)} ${y(value).toFixed(1)}`).join('');
  picture.append(svg('path', {d: path, class: 'line'}));
  if (points.length === 1) picture.append(svg('circle', {cx: x(points[0][0]), cy: y(points[0][1]), r: 4, class: 'mark'}));
  const cross = svg('line', {y1: top, y2: height - bottom, class: 'cross', visibility: 'hidden'});
  const mark = svg('circle', {r: 4, class: 'mark', visibility: 'hidden'});
  picture.append(cross, mark);
  const box = el('div', null, 'plot');
  const tip = el('div', null, 'tip');
  tip.hidden = true;
  box.append(picture, tip);
  const when = at => new Date(at * 1000).toLocaleString([], range === 'year' ? {dateStyle: 'medium'} : {weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'});
  box.onpointermove = event => {
    const area = picture.getBoundingClientRect();
    const at = data.start + (data.end - data.start) * ((event.clientX - area.left) / area.width * width - left) / (width - left - right);
    const near = points.reduce((best, point) => Math.abs(point[0] - at) < Math.abs(best[0] - at) ? point : best);
    for (const node of [cross, mark]) node.setAttribute('visibility', 'visible');
    cross.setAttribute('x1', x(near[0]));
    cross.setAttribute('x2', x(near[0]));
    mark.setAttribute('cx', x(near[0]));
    mark.setAttribute('cy', y(near[1]));
    tip.hidden = false;
    tip.replaceChildren(el('strong', `${Math.round(near[1])}${unit}`), el('span', when(near[0])));
    tip.style.left = `${Math.min(area.width - tip.offsetWidth, Math.max(0, x(near[0]) / width * area.width - tip.offsetWidth / 2))}px`;
  };
  box.onpointerleave = () => {
    tip.hidden = true;
    for (const node of [cross, mark]) node.setAttribute('visibility', 'hidden');
  };
  figure.append(box);
  return figure;
}

function numbers(host) {
  const more = el('details');
  more.append(el('summary', 'Show the numbers', 'sub'));
  more.ontoggle = () => {
    if (!more.open || more.querySelector('table')) return;
    const table = el('table'), head = el('tr'), body = el('tbody'), top = el('thead');
    head.append(...['Time', ...measures.map(measure => measure[0])].map(text => el('th', text)));
    // Newest first.
    for (const point of [...host.points].reverse().slice(0, 400)) {
      const row = el('tr');
      row.append(el('td', new Date(point[0] * 1000).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'})),
        ...measures.map(([, place, unit]) => el('td', point[place] == null ? '–' : `${Math.round(point[place])}${unit}`)));
      body.append(row);
    }
    top.append(head);
    table.append(top, body);
    const wrap = el('div', null, 'table-wrap numbers');
    wrap.append(table);
    more.append(wrap);
  };
  return more;
}

function spark(line) {
  if (line.length < 2) return el('span', '–', 'sub');
  const values = line.map(point => point[1]);
  const low = Math.min(...values), high = Math.max(...values, low + 1);
  const start = line[0][0], end = line[line.length - 1][0];
  const picture = svg('svg', {viewBox: '0 0 120 28', class: 'spark', role: 'img', 'aria-label': `From ${values[0].toFixed(0)}% to ${values[values.length - 1].toFixed(0)}% full`});
  picture.append(svg('path', {class: 'line', d: line.map(([at, value], i) =>
    `${i ? 'L' : 'M'}${(3 + 114 * (at - start) / (end - start)).toFixed(1)} ${(25 - 22 * (value - low) / (high - low)).toFixed(1)}`).join('')}));
  return picture;
}

function diskRow(disk) {
  const row = el('tr'), name = el('td'), line = el('td'), full = el('td');
  name.append(el('div', disk.name, 'asset-name'), el('div', disk.host, 'sub'));
  line.append(spark(disk.line));
  if (disk.full_in != null && disk.full_in <= 42) full.append(el('span', inWords(disk.full_in), 'pill waiting'));
  else full.textContent = disk.full_in != null ? inWords(disk.full_in) : disk.pace == null ? `Known after 7 days (${Math.floor(disk.known_days)} so far)` : 'Not in the next 2 years';
  const change = disk.week == null ? '–' : Math.abs(disk.week) < 1e8 ? 'No change' : `${disk.week > 0 ? '+' : '−'}${size(disk.week)}`;
  row.append(name, el('td', `${Math.round(disk.percent)}%`), line, el('td', size(disk.free)), el('td', change), full);
  return row;
}

function weekLine(item) {
  const row = el('div', null, 'week-line');
  row.append(el('span', item.area, 'sub'), el('span', item.text),
    el('span', {good: '', check: 'Check', problem: 'Problem'}[item.level], `level ${item.level}`));
  return row;
}

function hostPanel(host, data) {
  const panel = el('section', null, 'panel');
  const head = el('div', null, 'panel-head');
  head.append(el('h2', host.name));
  const graphs = el('div', null, 'graphs');
  for (const [title, place, unit] of measures) {
    const points = host.points.filter(point => point[place] != null).map(point => [point[0], point[place]]);
    if (points.length) graphs.append(graph(title, unit, points, data));
  }
  panel.append(head, graphs);
  if (host.points.length) panel.append(numbers(host));
  else graphs.append(el('p', 'Nothing was recorded in this time yet. New numbers come every few minutes.', 'muted'));
  return panel;
}

async function load() {
  for (const button of document.querySelectorAll('[data-range]')) button.setAttribute('aria-pressed', String(button.dataset.range === range));
  try {
    const response = await fetch(`/api/trends?range=${encodeURIComponent(range)}`);
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Request failed');
    $('notice').hidden = true;
    const day = data.summary_day;
    $('week-note').textContent = day ? `Also sent as a message every ${day[0].toUpperCase()}${day.slice(1)}.` : 'To get this as a message every week, see Help.';
    $('week').replaceChildren(...(data.week.length ? data.week.map(weekLine) : [el('p', 'Nothing to report yet.', 'muted home-none')]));
    $('disks').replaceChildren(...data.disks.map(diskRow));
    $('disks-empty').hidden = !!data.disks.length;
    $('hosts').replaceChildren(...data.hosts.map(host => hostPanel(host, data)));
  } catch (error) {
    $('notice').textContent = `Could not load the trends: ${error.message}`;
    $('notice').hidden = false;
  }
}

for (const button of document.querySelectorAll('[data-range]')) {
  button.onclick = () => {
    range = button.dataset.range;
    try { localStorage.setItem('trend-range', range); } catch { /* as above */ }
    load();
  };
}
if (!document.querySelector(`[data-range="${CSS.escape(range)}"]`)) range = 'week';
load();
