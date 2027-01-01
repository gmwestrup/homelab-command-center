const categories=['Unknown','Computer','NAS / Server','Network equipment','IoT','Security','Entertainment','Peripheral','Other'];
const statuses=['Active','Spare','Repair','Retired','Unknown'];
const $=id=>document.getElementById(id);
let assets=[], editing=null;
const specs=[['name','Friendly name','text'],['category','Category',categories],['manufacturer','Manufacturer','text'],['model','Model','text'],['serial','Serial number','text'],['location','Physical location','text'],['owner','Owner','text'],['status','Lifecycle status',statuses],['ip','IP address','text'],['mac','MAC address','text'],['purchase_date','Purchase date','date'],['warranty_end','Warranty ends','date'],['tags','Tags (comma-separated)','text'],['notes','Notes','textarea']];
function el(tag,value,cls){const node=document.createElement(tag);if(value!=null)node.textContent=value;if(cls)node.className=cls;return node;}
function localTime(text){const d=new Date(/[Z+]/.test(text)?text:text.replace(' ','T')+'Z');return isNaN(d)?text:d.toLocaleString([],{dateStyle:'medium',timeStyle:'short'});}
function options(select,values){for(const value of values){let o=el('option',value);o.value=value;select.append(o);}}
options($('category'),categories);options($('status'),statuses);
for(const [key,label,type] of specs){const wrap=el('label',label,key==='notes'?'wide':'');let field=el(Array.isArray(type)?'select':type==='textarea'?'textarea':'input');field.name=key;field.id='field-'+key;if(Array.isArray(type))options(field,type);else if(type!=='textarea')field.type=type;if(key==='name')field.required=true;wrap.append(field);$('fields').append(wrap);}
async function request(url,options){const response=await fetch(url,options);const data=await response.json();if(!response.ok)throw Error(data.error||'Request failed');return data;}
async function load(){try{[assets,watched]=[await request('/api/assets'),new Set(await request('/api/watched'))];render();showMatches();}catch(e){$('message').textContent=e.message;}}
let shown=[],watched=new Set();
// Only an asset with an address, its own or from a linked device, can be looked for.
const canWatch=a=>/\d+\.\d+\.\d+\.\d+/.test(a.ip)||linkedAssets.has(a.id);
let linkedAssets=new Set();
function showWatchButtons(){const off=shown.filter(a=>!watched.has(a.id)&&canWatch(a)).length,on=shown.filter(a=>watched.has(a.id)).length;$('watch-shown').hidden=!off;$('watch-shown').textContent=`Watch ${off} shown`;$('unwatch-shown').hidden=!on;$('unwatch-shown').textContent=`Stop watching ${on} shown`;}
async function setWatched(ids,watch){try{await postJson('/api/watched',{ids,watch});watched=new Set(await request('/api/watched'));render();$('message').textContent=watch?`Now watching ${ids.length===1?assets.find(a=>a.id===ids[0]).name:ids.length+' assets'}.`:'Stopped watching.';}catch(e){$('message').textContent=e.message;}}
$('watch-shown').onclick=()=>setWatched(shown.filter(a=>!watched.has(a.id)&&canWatch(a)).map(a=>a.id),true);
$('unwatch-shown').onclick=()=>setWatched(shown.filter(a=>watched.has(a.id)).map(a=>a.id),false);
function render(){const query=$('search').value.toLowerCase(),category=$('category').value,status=$('status').value;
 shown=assets.filter(a=>(!category||a.category===category)&&(!status||a.status===status)&&Object.values(a).join(' ').toLowerCase().includes(query));
 $('total').textContent=assets.length;$('unknown').textContent=assets.filter(a=>a.category==='Unknown').length;$('active').textContent=assets.filter(a=>a.status==='Active').length;
 const limit=new Date();limit.setDate(limit.getDate()+90);const dateLimit=limit.toISOString().slice(0,10);$('warranty').textContent=assets.filter(a=>a.warranty_end&&a.warranty_end<=dateLimit&&a.status!=='Retired').length;
 $('demo').hidden=!assets.some(a=>a.source==='DEMO');$('count').textContent=`Showing ${shown.length} of ${assets.length} assets`;$('rows').replaceChildren();$('empty').hidden=shown.length>0;showWatchButtons();
 for(const a of shown){let tr=el('tr'),first=el('td');first.append(el('div',a.name,'asset-name'),el('div',[a.manufacturer,a.model,a.tags].filter(Boolean).join(' · ')||'No additional details','sub'));tr.append(first,el('td',a.category),el('td',a.location||'—'),el('td',a.ip||a.mac||'—'));let state=el('td');state.append(el('span',a.status,'pill '+a.status.toLowerCase()));tr.append(state,el('td',a.source));let end=el('td'),button=el('button','Edit');button.onclick=()=>openEditor(a);end.className='row-actions';const eye=el('button',watched.has(a.id)?'Watching':'Watch',watched.has(a.id)?'on':'');eye.title=watched.has(a.id)?'Stop watching':'Check whether it is online';eye.onclick=()=>setWatched([a.id],!watched.has(a.id));end.append(eye,button);tr.append(end);$('rows').append(tr);}}
function openEditor(asset){editing=asset||null;$('form-title').textContent=asset?'Edit asset':'Add asset';$('error').textContent='';for(const [key,,type] of specs){$('field-'+key).value=asset?.[key]??(Array.isArray(type)?(key==='status'?'Active':'Unknown'):'');}$('delete').hidden=!asset;$('delete').textContent='Delete';$('editor').showModal();$('field-name').focus();}
$('add').onclick=()=>openEditor();$('close').onclick=$('cancel').onclick=()=>$('editor').close();
$('delete').onclick=async()=>{if($('delete').textContent==='Delete'){$('delete').textContent='Click again to delete';return;}try{await request('/api/assets/'+encodeURIComponent(editing.id),{method:'DELETE'});$('editor').close();$('message').textContent='Asset deleted. Any linked devices are back in the review queue.';await Promise.all([load(),loadObservations()]);}catch(e){$('error').textContent=e.message;}};
for(const id of ['search','category','status'])$(id).addEventListener('input',render);
$('form').addEventListener('submit',async event=>{event.preventDefault();const data=Object.fromEntries(new FormData(event.target));data.source=editing?.source||'Manual';try{await request(editing?'/api/assets/'+encodeURIComponent(editing.id):'/api/assets',{method:editing?'PUT':'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});$('editor').close();$('message').textContent='Asset saved.';await load();}catch(e){$('error').textContent=e.message;}});
$('import').addEventListener('change',async()=>{const file=$('import').files[0];if(!file)return;try{const result=await request('/api/import',{method:'POST',headers:{'Content-Type':'text/csv'},body:await file.text()});$('message').textContent=`Imported ${result.added}; skipped ${result.skipped} duplicate IDs.`+(result.errors.length?'\n'+result.errors.join('\n'):'');await load();}catch(e){$('message').textContent=e.message;}finally{$('import').value='';}});
function postJson(url, data) {
  return request(url, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(data),
  });
}

// Waiting devices whose MAC address is written on exactly one asset.
let waiting = [];
function showMatches() {
  const count = waiting.filter(device =>
    assets.filter(asset => asset.mac.toLowerCase().replaceAll('-', ':').includes(device.mac)).length === 1).length;
  $('link-matching').hidden = !count;
  $('link-matching').textContent = `Link ${count} by MAC address`;
}
$('link-matching').onclick = async () => {
  try {
    const {linked} = await request('/api/discovery/link-matching', {method: 'POST'});
    $('observation-message').textContent = `Linked ${linked} devices to the asset with the same MAC address.`;
    await loadObservations();
  } catch (error) {
    $('observation-message').textContent = error.message;
  }
};

async function loadObservations() {
  try {
    const devices = await request('/api/discovery');
    const pending = devices.filter(device => !device.asset_id).length;
    $('observation-count').textContent = devices.length ? `${pending} awaiting identification · ${devices.length} interfaces` : '';
    waiting = devices.filter(device => !device.asset_id);
    linkedAssets = new Set(devices.map(device => device.asset_id).filter(Boolean));
    showWatchButtons();
    showMatches();
    $('observation-table').hidden = !devices.length;
    $('observation-empty').hidden = !!devices.length;
    $('observation-rows').replaceChildren(...devices.map(device => {
      const row = el('tr');
      const identity = el('td');
      identity.append(el('div', device.hostname || device.mac, 'asset-name'));
      if (device.hostname) identity.append(el('div', device.mac, 'sub'));
      const imported = el('td', localTime(device.seen_at));
      imported.append(el('div', device.source, 'sub'));
      const actions = el('td');
      const review = el('button', device.asset_id ? 'View' : 'Review');
      review.onclick = () => openReview(device);
      actions.append(review);
      row.append(identity, el('td', device.network), el('td', device.ip), imported,
        el('td', device.asset_name || 'Awaiting review'), actions);
      return row;
    }));
  } catch (error) {
    $('observation-message').textContent = error.message;
  }
}

const importDialog = $('observation-import');
const reviewDialog = $('observation-review');
let reviewedDevice = null;
let historyRequest = 0;

document.querySelectorAll('[data-close]').forEach(button => {
  button.onclick = () => $(button.dataset.close).close();
});

$('open-observation-import').onclick = () => {
  $('observation-import-error').textContent = '';
  importDialog.showModal();
};
$('observation-import-form').onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const {file, network, source} = Object.fromEntries(new FormData(form));
  const submit = event.submitter;
  submit.disabled = true;
  $('observation-import-error').textContent = '';
  try {
    if (file.size > 1_000_000) throw Error('Choose a CSV file of 1 MB or less.');
    const result = await postJson('/api/discovery/import', {network, source, csv: await file.text()});
    const details = result.errors.slice(0, 20);
    if (result.rejected > details.length) details.push(`${result.rejected - details.length} more rejected rows.`);
    $('observation-message').textContent = [
      `Imported ${result.added} observations · ${result.skipped} duplicate rows · ${result.rejected} rejected rows`,
      ...details,
    ].join('\n');
    form.elements.file.value = '';
    importDialog.close();
    await loadObservations();
  } catch (error) {
    $('observation-import-error').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
};

options($('review-category'), categories);
function updateReviewAction() {
  const creating = $('review-action').value === 'create';
  $('review-existing').hidden = creating;
  $('review-asset').disabled = creating;
  $('review-new').hidden = !creating;
  $('review-new').querySelectorAll('input, select').forEach(field => {
    field.disabled = !creating || !!reviewedDevice?.asset_id;
  });
}
$('review-action').onchange = updateReviewAction;

async function openReview(device, isOpen = false) {
  reviewedDevice = device;
  const requestId = ++historyRequest;
  const form = $('observation-review-form');
  form.reset();
  $('review-interface').textContent = [device.mac, device.network, device.hostname].filter(Boolean).join(' · ');
  $('review-linked').hidden = !device.asset_id;
  $('review-linked').textContent = device.asset_name ? `Linked to ${device.asset_name}` : '';
  $('review-assignment').hidden = !!device.asset_id;
  $('review-confirm').hidden = !!device.asset_id;
  $('review-unlink').hidden = !device.asset_id;
  $('review-close').textContent = device.asset_id ? 'Close' : 'Cancel';
  $('observation-review-error').textContent = '';
  const select = $('review-asset');
  const placeholder = el('option', 'Choose an asset');
  placeholder.value = '';
  select.replaceChildren(placeholder, ...assets.map(asset => {
    const option = el('option', [asset.name, asset.serial, asset.location, asset.mac].filter(Boolean).join(' · '));
    option.value = asset.id;
    return option;
  }));
  $('review-action').value = assets.length ? 'link' : 'create';
  updateReviewAction();
  $('observation-history').replaceChildren();
  $('history-status').textContent = 'Loading history…';
  if (!isOpen) reviewDialog.showModal();
  try {
    const history = await request(`/api/discovery/${device.id}/history`);
    if (requestId !== historyRequest) return;
    $('history-status').textContent = '';
    $('observation-history').replaceChildren(...history.links.map(item => el('li',
      `${localTime(item.at)} · ${item.action === 'linked' ? 'Linked to' : 'Unlinked from'} ${item.asset_name}`)),
      ...history.observations.map(item => el('li',
      [localTime(item.imported_at), item.source, item.ip, item.hostname].filter(Boolean).join(' · '))));
  } catch (error) {
    if (requestId === historyRequest) $('history-status').textContent = error.message;
  }
}

$('review-unlink').onclick = async () => {
  const device = reviewedDevice;
  try {
    await request(`/api/discovery/${device.id}/unlink`, {method: 'POST'});
    await loadObservations();
    // Show the same device again so it can be linked to another asset right away.
    await openReview({...device, asset_id: null, asset_name: null}, true);
  } catch (error) {
    $('observation-review-error').textContent = error.message;
  }
};

$('observation-review-form').onsubmit = async event => {
  event.preventDefault();
  const device = reviewedDevice;
  if (!device || device.asset_id) return;
  const values = Object.fromEntries(new FormData(event.currentTarget));
  const payload = $('review-action').value === 'create' ? {new_asset: values} : {asset_id: values.asset_id};
  const submit = $('review-confirm');
  submit.disabled = true;
  $('observation-review-error').textContent = '';
  try {
    await postJson(`/api/discovery/${device.id}/identify`, payload);
    if (reviewedDevice === device) reviewDialog.close();
    $('observation-message').textContent = 'Device identity confirmed.';
    await Promise.all([load(), loadObservations()]);
  } catch (error) {
    if (reviewedDevice === device) $('observation-review-error').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
};

$('restore').onclick = () => {
  $('restore-file').value = '';
  $('restore-message').textContent = '';
  $('restore-confirm').disabled = true;
  $('restore-dialog').showModal();
};
$('restore-file').onchange = () => { $('restore-message').textContent = ''; $('restore-confirm').disabled = !$('restore-file').files.length; };
$('restore-confirm').onclick = async () => {
  $('restore-confirm').disabled = true;
  $('restore-message').textContent = 'Restoring…';
  try {
    const result = await request('/api/restore', {method: 'POST', headers: {'Content-Type': 'application/vnd.sqlite3'}, body: $('restore-file').files[0]});
    $('restore-dialog').close();
    await Promise.all([load(), loadObservations()]);
    $('message').textContent = `The backup was restored, with ${result.assets} assets. What was here before is in the backups folder as ${result.kept}.`;
  } catch (error) {
    $('restore-message').textContent = error.message;
    $('restore-confirm').disabled = false;
  }
};

// A label with a QR code leads here with ?asset=…
load().then(() => {
  const wanted = new URLSearchParams(location.search).get('asset');
  if (!wanted) return;
  const asset = assets.find(item => item.id === wanted);
  history.replaceState(null, '', '/inventory');
  if (asset) openEditor(asset);
  else $('message').textContent = 'The asset on this label is no longer in the register.';
});
loadObservations();

// These menu links lead to parts of this page, so the highlight follows the address.
function markMenu() {
  const links = [...document.querySelectorAll('aside nav a')];
  const current = links.find(link => link.hash && link.hash === location.hash) || links.find(link => link.hash === '#inventory');
  for (const link of links) link.classList.toggle('active', link === current);
}
window.addEventListener('hashchange', markMenu);
markMenu();
