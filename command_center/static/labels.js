const $ = id => document.getElementById(id);
const perSheet = {p30: 30, p10: 10, p1: 1};
let assets = [];
const chosen = new Set();

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

const shown = () => {
  const query = $('search').value.toLowerCase();
  return assets.filter(asset => [asset.name, asset.location, asset.category, asset.tags, asset.serial].join(' ').toLowerCase().includes(query));
};

function label(asset) {
  const box = el('div', null, 'label');
  const code = el('img');
  code.alt = '';
  code.src = `/api/qr/${encodeURIComponent(asset.id)}?base=${encodeURIComponent(location.origin)}`;
  const text = el('div');
  text.append(el('strong', asset.name), el('span', [asset.manufacturer, asset.model].filter(Boolean).join(' ')),
    el('span', asset.location), el('span', asset.serial ? `S/N ${asset.serial}` : ''));
  box.append(code, text);
  return box;
}

function showPreview() {
  const paper = $('paper').value, count = perSheet[paper];
  $('skip-box').hidden = count === 1;
  $('skip').max = count - 1;
  const skip = count === 1 ? 0 : Math.min(count - 1, Math.max(0, Math.floor(Number($('skip').value)) || 0));
  const labels = [...Array(skip).fill(null), ...assets.filter(asset => chosen.has(asset.id))];
  const sheets = [];
  for (let i = 0; chosen.size && i < labels.length; i += count) {
    const sheet = el('div', null, `sheet ${paper}`);
    sheet.append(...labels.slice(i, i + count).map(asset => asset ? label(asset) : el('div', null, 'label used')));
    sheets.push(sheet);
  }
  $('sheets').replaceChildren(...(sheets.length ? sheets : [el('p', 'Choose one or more assets above.', 'muted')]));
  $('print').disabled = !chosen.size;
  const pages = count === 1 ? '' : `, ${sheets.length} ${sheets.length === 1 ? 'sheet' : 'sheets'}`;
  $('count').textContent = chosen.size ? `${chosen.size} chosen${pages}` : 'Nothing chosen yet';
}

function showChoices() {
  const list = shown();
  $('assets').replaceChildren(...list.map(asset => {
    const row = el('label', null, 'check');
    const box = el('input');
    box.type = 'checkbox';
    box.checked = chosen.has(asset.id);
    box.onchange = () => { if (box.checked) chosen.add(asset.id); else chosen.delete(asset.id); showPreview(); };
    row.append(box, el('span', asset.name), el('span', asset.location, 'sub'));
    return row;
  }));
  if (!list.length) $('assets').append(el('p', assets.length ? 'No matching assets.' : 'Add assets to the inventory first.', 'muted'));
}

$('all').onclick = () => { for (const asset of shown()) chosen.add(asset.id); showChoices(); showPreview(); };
$('none').onclick = () => { chosen.clear(); showChoices(); showPreview(); };
$('search').oninput = showChoices;
$('paper').onchange = showPreview;
$('skip').oninput = showPreview;
// The codes have to be loaded before the page is printed.
$('print').onclick = async () => {
  await Promise.all([...$('sheets').querySelectorAll('img')].map(image => image.decode().catch(() => {})));
  window.print();
};

if (['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)) {
  $('notice').textContent = 'A phone cannot open this address. Before you print, open Command Center with the address of your NAS or computer, such as http://192.168.x.10:8080.';
  $('notice').hidden = false;
}
fetch('/api/assets').then(async response => {
  const data = await response.json();
  if (!response.ok) throw Error(data.error || 'Request failed');
  assets = data.filter(asset => asset.status !== 'Retired').sort((a, b) => a.name.localeCompare(b.name, undefined, {numeric: true}));
  showChoices();
  showPreview();
}).catch(error => {
  $('notice').textContent = `Could not load the assets: ${error.message}`;
  $('notice').hidden = false;
});
