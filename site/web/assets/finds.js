// The full map of a merged result: every sample and specimen of it that has a spot, in a window of its own over the search page.
// One mark stands for everything of its kind at one spot, so that a common species stays quick to draw and nothing hides another.
/** Makes the window, and returns what opens it. The search page hands over the small tools of its own that the map uses too. */
function findsMap({ E, F, many, some, tally, addUp, styled, source, recordLink, placeOf, ask, TYPE }) {
  const MOST = 100; // entries written out for one spot
  const box = Object.assign(document.createElement('dialog'), { className: 'finds' });
  box.setAttribute('aria-labelledby', 'finds-title');
  document.body.append(box);
  let spots = [], studies = {}, pinned = null, leaving = 0, asking = 0;
  const away = 'target="_blank" rel="noopener"';

  const month = x => (x || '').slice(0, 7);
  /** The samples at a spot by study, those with the most samples there first. */
  const byStudy = samples => [...samples.reduce((m, x) => m.set(x.study, [...(m.get(x.study) || []), x]), new Map())].sort((a, b) => b[1].length - a[1].length);
  const sampleItem = ([id, list]) => {
    const dates = [...new Set(list.map(x => month(x.collected_from)).filter(Boolean))].sort();
    return `<li><a href="/studies/${encodeURIComponent(id)}" ${away}>${E(studies[id] || id)}</a><span>${[many(list.length, 'sample'), some(tally(list.flatMap(x => x.material || x.habitat || [])).map(x => E(x[0])), 3, 'kind'),
      dates.length > 1 ? `${dates[0]} to ${dates.at(-1)}` : dates[0]].filter(Boolean).join(', ')}</span></li>`;
  };
  const specimenItem = x => `<li><a href="${recordLink(x)}" ${away}>${styled(x.name)}</a><span>${[E(x.record), x.marks & TYPE && 'type', E((x.collected || '').replace(/T[\d:.]+Z?$/, '')), source(x).replace('<a ', `<a ${away} `), x.approximate && 'exact place kept private'].filter(Boolean).join(', ')}</span></li>`;
  function card(spot) {
    const { samples, specimens } = spot, kinds = byStudy(samples), place = addUp([...samples, ...specimens].filter(x => x.place).map(x => [x.place, 1]))[0]?.[0];
    const list = (title, items, write) => items.length ? `<h3>${title}</h3><ul>${items.slice(0, MOST).map(write).join('')}</ul>${items.length > MOST ? `<p>And ${F(items.length - MOST)} more.</p>` : ''}` : '';
    return `<b>${E(place || 'Place not stated')}</b>${list(many(samples.length, 'public sample'), kinds, sampleItem)}${list(many(specimens.length, 'specimen'), specimens, specimenItem)}`;
  }

  const $in = x => box.querySelector(x);
  function show(mark, pin = false) {
    clearTimeout(leaving);
    if (pinned && !pin) return;
    const tip = $in('.spot'), all = $in('.sea').getBoundingClientRect(), at = mark.getBoundingClientRect();
    box.querySelectorAll('.on').forEach(x => x.classList.remove('on'));
    mark.classList.add('on');
    pinned = pin ? mark : null;
    if (tip.dataset.at !== mark.dataset.at) { tip.innerHTML = card(spots[mark.dataset.at]); tip.scrollTop = 0; }
    tip.dataset.at = mark.dataset.at;
    tip.hidden = false;
    // Beside the mark, on the side with more room, and inside the map.
    const right = at.right - all.left + 8, left = at.left - all.left - 8 - tip.offsetWidth;
    tip.style.left = `${Math.max(8, right + tip.offsetWidth + 8 <= all.width ? right : Math.max(left, Math.min(right, all.width - tip.offsetWidth - 8)))}px`;
    tip.style.top = `${Math.max(8, Math.min(at.top - all.top - 12, all.height - tip.offsetHeight - 8))}px`;
  }
  function hide() {
    clearTimeout(leaving);
    pinned = null;
    const tip = $in('.spot');
    if (tip) { tip.hidden = true; delete tip.dataset.at; }
    box.querySelectorAll('.on').forEach(x => x.classList.remove('on'));
  }
  /** Time to move the mouse from a mark into its card, where the links are. */
  const leave = () => { clearTimeout(leaving); if (!pinned) leaving = setTimeout(hide, 350); };

  const marks = () => [...box.querySelectorAll('svg [data-at]')].filter(m => getComputedStyle(m).display !== 'none').sort((a, b) => spots[a.dataset.at].x - spots[b.dataset.at].x || spots[a.dataset.at].y - spots[b.dataset.at].y);
  function reachable() {
    box.querySelectorAll('svg [tabindex="0"]').forEach(m => m.setAttribute('tabindex', -1));
    marks()[0]?.setAttribute('tabindex', 0);
  }

  function draw(title, land, samples, specimens) {
    const at = new Map(), here = x => { const key = String(x.map); if (!at.has(key)) at.set(key, { x: x.map[0], y: x.map[1], samples: [], specimens: [] }); return at.get(key); };
    samples.filter(x => x.map).forEach(x => here(x).samples.push(x));
    specimens.filter(x => x.map).forEach(x => here(x).specimens.push(x));
    spots = [...at.values()];
    const size = n => Math.min(13, 3.4 + 1.5 * Math.sqrt(n)).toFixed(1);
    // Large marks first, so that small ones lie on top of them.
    const all = spots.flatMap((s, i) => [['sp', s.specimens.length], ['yes', s.samples.length]].filter(x => x[1]).map(([kind, n]) => ({ kind, n, i, ...s }))).sort((a, b) => b.n - a.n);
    const label = m => E(`${many(m.n, m.kind === 'sp' ? 'specimen' : 'public sample')}, ${(m.samples[0] || m.specimens[0]).place || 'place not stated'}`);
    const attributes = m => `class="${m.kind}" data-at="${m.i}" tabindex="-1" role="button" aria-label="${label(m)}"`;
    const off = [[samples, 'sample'], [specimens, 'specimen']].map(([list, one]) => [list.filter(x => !x.map).length, one]).filter(x => x[0]), hidden = specimens.some(x => x.map && x.approximate);
    const kinds = [['yes', samples.filter(x => x.map).length, 'public sample'], ['sp', specimens.filter(x => x.map).length, 'specimen']].filter(x => x[1]);
    box.innerHTML = `<div class="bar"><h2 id="finds-title">${E(title)}</h2>${kinds.map(([kind, n, one]) => `<label><input type="checkbox" data-kind="${kind}" checked><i class="${kind}"></i>${many(n, one)}</label>`).join('')}<button type="button" class="b" data-close>Close</button></div>
<div class="sea">${spots.length ? `<svg viewBox="110 10 770 770" role="group" aria-label="Map of the USA, Canada and Mexico with every find"><path class="land" d="${land.paths.join('')}"/>${all.map(m => m.kind === 'yes' ? `<circle ${attributes(m)} cx="${m.x}" cy="${m.y}" r="${size(m.n)}"/>`
    : (r => `<path ${attributes(m)} d="M${m.x} ${m.y - r}l${r} ${r}l-${r} ${r}l-${r}-${r}z"/>`)(Number(size(m.n)) + 1)).join('')}</svg>` : '<p class="none">None of these finds has a spot on the map.</p>'}<div class="spot" hidden></div></div>
<p class="under-map">${[spots.length && 'Point at a mark for its details, or select it to keep them open. Larger marks hold more finds. Zoom with the mouse wheel or the buttons, and drag to move. Links open in a new window.',
      off.length && `Not on the map, because they have no exact place or are outside the USA, Canada and Mexico: ${off.map(([n, one]) => many(n, one)).join(' and ')}.`,
      hidden && 'Where a specimen’s exact place is private, its mark is at the approximate place its source shows.'].filter(Boolean).join(' ')}</p>`;
    if (!spots.length) return;
    zoomMap($in('svg'), { keys: false, wheel: true, moved: hide });
    reachable();
  }

  /** Opens the map for some sequences by region and the specimens' records. `title` is its heading. */
  const open = async (title, ids, records) => {
    const mine = ++asking;
    pinned = null; spots = [];
    const wait = text => { box.innerHTML = `<div class="bar"><h2 id="finds-title">${E(title)}</h2><button type="button" class="b" data-close>Close</button></div><p class="none" role="status">${text}</p>`; };
    wait('Loading the map…');
    if (!box.open) box.showModal();
    try {
      const [found, land] = await Promise.all([ask('sequences/finds', { ...ids, records: records.map(x => x.record) }), fetch('/data/land.json').then(r => { if (!r.ok) throw new Error('The map could not be loaded.'); return r.json(); })]);
      if (mine !== asking || !box.open) return;
      studies = found.studies;
      // A specimen can have several records. It counts once, at a spot if any of them has one.
      const one = new Map();
      for (const x of records) {
        const full = { ...x, ...found.records[x.record] }, key = x.observation || x.record;
        if (!one.has(key) || (full.map && !one.get(key).map)) one.set(key, full);
      }
      draw(title, land, samplesOf(found).map(x => ({ ...x, place: placeOf(x.state, x.country) })), [...one.values()]);
    } catch (e) {
      if (mine !== asking) return;
      wait(`${E(e.message)} <button type="button" class="lk" data-again>Try again</button>`);
      $in('[data-again]').onclick = () => open(title, ids, records);
    }
  };

  box.addEventListener('click', e => {
    const mark = e.target.closest('.yes, .sp');
    if (e.target.closest('[data-close]') || e.target === box) box.close();
    else if (mark?.dataset.at) { if (pinned === mark) hide(); else show(mark, true); }
    else if (e.target.closest('svg')) hide();
  });
  box.addEventListener('pointerover', e => {
    if (e.pointerType === 'touch') return;
    const mark = e.target.closest('[data-at]:not(.spot)');
    if (mark) show(mark); else if (e.target.closest('.spot')) clearTimeout(leaving); else leave();
  });
  box.addEventListener('pointerleave', leave);
  box.addEventListener('focusin', e => { if (e.target.matches('svg [data-at]:focus-visible')) show(e.target); });
  box.addEventListener('change', e => { const { kind } = e.target.dataset; if (kind) { hide(); $in('.sea').classList.toggle(`no-${kind}`, !e.target.checked); reachable(); } });
  box.addEventListener('keydown', e => {
    if (!e.target.matches('svg [data-at]')) return;
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); show(e.target, true); $in('.spot a')?.focus(); return; }
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const all = marks(), next = all[(all.indexOf(e.target) + step + all.length) % all.length];
    pinned = null;
    e.target.setAttribute('tabindex', -1); next.setAttribute('tabindex', 0); next.focus({ preventScroll: true });
  });
  // Escape closes a card that is kept open first, and then the window.
  box.addEventListener('cancel', e => { if (pinned) { e.preventDefault(); const mark = pinned; hide(); mark.focus(); } });
  box.addEventListener('close', () => { asking++; box.innerHTML = ''; });
  return open;
}
