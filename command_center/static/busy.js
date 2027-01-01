// What keeps a NAS busy. Used by the Home and Status pages.
function busyList(busy, count, least) {
  const node = (tag, text, cls) => { const made = document.createElement(tag); if (text != null) made.textContent = text; if (cls) made.className = cls; return made; };
  const bytes = value => value >= 1e9 ? `${(value / 1e9).toFixed(1)} GB` : `${Math.round(value / 1e6)} MB`;
  const list = node('div', null, 'busy');
  list.append(node('div', 'Working hardest', 'busy-title'));
  const tasks = busy.tasks.filter(task => task.cpu >= least || task.disk >= 5e6).slice(0, count);
  for (const task of tasks) {
    const row = node('div', null, 'busy-row');
    row.append(node('span', task.kind === 'rest' ? 'The NAS itself, outside of containers' : task.name),
      node('span', [`${Math.round(task.cpu)}%`, task.memory && `${bytes(task.memory)} memory`, task.disk >= 1e6 && `${bytes(task.disk)}/s disk`].filter(Boolean).join(' · '), 'sub'));
    if (task.kind === 'program') row.title = 'A program of the NAS itself, not a container';
    list.append(row);
  }
  if (!tasks.length) list.append(node('div', 'Nothing is working hard right now.', 'sub'));
  if (busy.wait >= 20) list.append(node('div', `${Math.round(busy.wait)}% of the processor's time goes to waiting for the drives.`, 'sub busy-note'));
  return list;
}
