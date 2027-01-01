// The history window for one service or device. Used by the Home and Status pages.
(() => {
  const make = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const time = text => new Date(text).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'});

  window.howLong = seconds => {
    const minutes = Math.max(1, Math.round(seconds / 60));
    if (minutes < 60) return `${minutes} min`;
    if (minutes < 2880) return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
    return `${Math.floor(minutes / 1440)} d ${Math.floor(minutes % 1440 / 60)} h`;
  };
  window.lasted = (outage, now = Date.now()) =>
    howLong(((outage.ended_at ? new Date(outage.ended_at) : now) - new Date(outage.started_at)) / 1000);

  const dialog = make('dialog', null, 'history');
  document.body.append(dialog);
  dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });

  function timeline(data, days) {
    const end = new Date(data.now).getTime();
    const start = end - days * 86400000;
    const share = at => Math.min(100, Math.max(0, 100 * (new Date(at).getTime() - start) / (end - start)));
    const bar = make('div', null, 'timeline');
    bar.setAttribute('role', 'img');
    bar.setAttribute('aria-label', `The last ${days} days. Outages are listed below.`);
    const piece = (from, to, cls, title) => {
      const part = make('span', null, cls);
      part.style.left = `${from}%`;
      part.style.width = `${Math.max(0.5, to - from)}%`;
      part.title = title;
      bar.append(part);
    };
    if (new Date(data.since).getTime() > start) piece(0, share(data.since), 'unknown-time', `Not checked before ${time(data.since)}`);
    for (const outage of data.outages) {
      const to = outage.ended_at || data.now;
      if (new Date(to).getTime() > start) piece(share(outage.started_at), share(to), 'down-time', `Down ${time(outage.started_at)}, ${lasted(outage, new Date(data.now))}`);
    }
    const labels = make('div', null, 'timeline-labels sub');
    labels.append(make('span', `${days} days ago`), make('span', 'Now'));
    const box = make('div');
    box.append(bar, labels);
    return box;
  }

  window.showHistory = async name => {
    const close = make('button', 'Close');
    close.onclick = () => dialog.close();
    const head = make('div', null, 'dialog-header');
    const title = make('h2', 'History');
    head.append(title, close);
    const body = make('div', 'Loading…');
    dialog.replaceChildren(head, body);
    if (!dialog.open) dialog.showModal();
    try {
      const response = await fetch(`/api/history?name=${encodeURIComponent(name)}`);
      const data = await response.json();
      if (!response.ok) throw Error(data.error || 'Request failed');
      title.textContent = data.label;
      const facts = make('dl', null, 'history-facts');
      for (const [days, label] of [['1', 'Last 24 hours'], ['7', 'Last 7 days'], ['30', 'Last 30 days']]) {
        const fact = make('div');
        const percent = data.uptime[days];
        fact.append(make('dt', label), make('dd', percent == null ? '—' : `${percent}% up`));
        facts.append(fact);
      }
      const list = make('ul', null, 'history-list');
      for (const outage of data.outages) {
        const row = make('li');
        row.append(make('strong', outage.ended_at ? `Down for ${lasted(outage)}` : `Down now, for ${lasted(outage)}`),
          make('div', `${time(outage.started_at)}${outage.ended_at ? ` to ${time(outage.ended_at)}` : ''} · ${outage.detail}`, 'sub'));
        list.append(row);
      }
      body.replaceChildren(facts, timeline(data, 7), make('h3', 'Outages in the last 30 days'),
        data.outages.length ? list : make('p', 'None. It answered every time, apart from single missed checks.', 'muted'),
        make('p', data.since ? `Checked since ${time(data.since)}.` : 'Not checked yet.', 'sub'));
    } catch (error) {
      body.replaceChildren(make('p', `Could not load the history: ${error.message}`, 'muted'));
    }
  };
})();
