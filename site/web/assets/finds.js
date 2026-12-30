// What a merged result adds up to over its samples and specimens: a summary on the search page, and a full map in a window over it.
// On the full map, one mark stands for everything of its kind at one spot, so that a common species stays quick to draw and nothing hides another.
/** Returns what draws the summary and what opens the map. `showing` is told when the map opens and closes. The map waits for its answer before it opens. The search page hands over the small tools of its own that both use too. */
function mergedFinds({ E, F, many, some, tally, addUp, styled, source, recordLink, placeOf, placeParts, ask, land: readLand, open: opened, redraw, TYPE, showing }) {
  const MOST = 100; // entries written out for one spot
  const view = land => land.view || [110, 10, 770, 770]; // older editions don't say what the map shows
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
  const specimenItem = x => `<li><a href="${recordLink(x)}" ${away}>${styled(x.name)}</a><span>${[source(x) || (/^MM\d+$/.test(x.record) ? '' : E(x.record)), x.marks & TYPE && 'type', E((x.collected || '').replace(/T[\d:.]+Z?$/, '')), x.approximate && 'exact place kept private'].filter(Boolean).join(', ')}</span></li>`;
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
<div class="sea">${spots.length ? `<svg viewBox="${view(land).join(' ')}" role="group" aria-label="Map of the Americas, Oceania and Antarctica with every find"><path class="land" d="${land.paths.join('')}"/>${all.map(m => m.kind === 'yes' ? `<circle ${attributes(m)} cx="${m.x}" cy="${m.y}" r="${size(m.n)}"/>`
    : (r => `<path ${attributes(m)} d="M${m.x} ${m.y - r}l${r} ${r}l-${r} ${r}l-${r}-${r}z"/>`)(Number(size(m.n)) + 1)).join('')}</svg>` : '<p class="none">None of these finds has a spot on the map.</p>'}<div class="spot" hidden></div></div>
<p class="under-map">${[spots.length && 'Point at a mark for its details, or select it to keep them open. Larger marks hold more finds. Zoom with the mouse wheel or the buttons, and drag to move. Links open in a new window.',
      off.length && `Not on the map, because they have no exact place or are outside the map: ${off.map(([n, one]) => many(n, one)).join(' and ')}.`,
      hidden && 'Where a specimen’s exact place is private, its mark is at the approximate place its source shows.'].filter(Boolean).join(' ')}</p>`;
    if (!spots.length) return;
    zoomMap($in('svg'), { keys: false, wheel: true, moved: hide });
    reachable();
  }

  const kept = new Map(); // what was asked for → the finds, or a promise of them, or why they could not be loaded
  let ground = null; // the land, which every map shares
  /**
   * The finds of some sequences by region and of the specimens' records. The page is drawn again when they are here. Where the server added up
   * more sequences than are listed, `ids` is what it was asked, `question`, and the `finds` it answered with.
   */
  function load(ids, records) {
    const what = ids.question || JSON.stringify([ids, records.map(x => x.record)]);
    if (kept.has(what)) return kept.get(what);
    if (kept.size > 20) kept.delete(kept.keys().next().value);
    ground ||= readLand().catch(e => { ground = null; throw e; });
    const coming = Promise.all([ids.question ? ids.finds : ask('sequences/finds', { ...ids, records: records.map(x => x.record) }), ground]).then(([found, land]) => {
      return { land, studies: found.studies, samples: samplesOf(found).map(x => ({ ...x, place: placeOf(x.state, x.country) })), found: found.records };
    }).catch(e => ({ error: e.message })).then(x => { kept.set(what, x); return x; });
    kept.set(what, coming);
    coming.then(redraw);
    return coming;
  }
  /** The specimens of some records, as the page has them now: MycoMap.org's own names and places can come after the finds. */
  function specimensOf(found, records) {
    // A specimen can have several records. It counts once, at a spot if any of them has one.
    const one = new Map();
    for (const x of records) {
      const full = { ...x, ...found[x.record], ...(x.live && { name: x.name, place: x.place }) }, key = x.specimen || x.observation || x.record;
      if (!one.has(key) || (full.map && !one.get(key).map)) one.set(key, full);
    }
    return [...one.values()];
  }
  /** Forgets what could not be loaded, so that it is asked for again. */
  const retry = () => { for (const [what, x] of kept) if (x.error) kept.delete(what); };

  /** Forgets everything, when what the page shows comes from somewhere else than before. */
  const forget = () => { kept.clear(); ground = null; if (box.open) box.close(); };

  let opening = false;
  /** Opens the map for some sequences by region and the specimens' records. `title` is its heading. */
  async function openMap(title, ids, records) {
    if (opening) return;
    const mine = ++asking;
    pinned = null; spots = [];
    const wait = text => { box.innerHTML = `<div class="bar"><h2 id="finds-title">${E(title)}</h2><button type="button" class="b" data-close>Close</button></div><p class="none" role="status">${text}</p>`; };
    wait('Loading the map…');
    if (!box.open) {
      opening = true;
      await showing(true);
      opening = false;
      box.showModal();
    }
    const x = await load(ids, records);
    if (mine !== asking || !box.open) return;
    if (x.error) {
      wait(`${E(x.error)} <button type="button" class="lk" data-again>Try again</button>`);
      $in('[data-again]').onclick = () => { retry(); openMap(title, ids, records); };
      return;
    }
    studies = x.studies;
    draw(title, x.land, x.samples, specimensOf(x.found, records));
  }

  // ---------------------------------------------------------------- the summary

  const EXPAND = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7"/></svg>';
  const capital = x => x[0].toUpperCase() + x.slice(1);
  const rounded = n => n < 1e3 ? F(n) : n < 999500 ? `${Math.round(n / 1e3)}k` : `${(n / 1e6).toFixed(n < 9.95e6 ? 1 : 0).replace('.0', '')}m`;
  const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  /** The month in "2023-07-28" or, as GenBank writes it, "28-Jul-2023". */
  function monthOf(date) {
    const [, number, name] = /^\d{4}-(\d\d)|(?:^|-)([A-Z][a-z]{2})-\d{4}$/.exec(date || '') || [];
    return number ? Number(number) - 1 : name ? MONTHS.findIndex(x => x.startsWith(name)) : -1;
  }

  /** The small map: every find with a spot, drawn as close as they allow. All of it is one button for the full map. */
  function smallMap({ land, samples, specimens }) {
    const at = new Map();
    for (const [kind, list] of [['sp', specimens], ['yes', samples]]) for (const { map } of list) if (map) { const key = `${kind} ${map}`; at.set(key, { kind, x: map[0], y: map[1], n: (at.get(key)?.n || 0) + 1 }); }
    const all = [...at.values()].sort((a, b) => b.n - a.n);
    if (!all.length) return '';
    const [left, right, top, bottom] = [Math.min(...all.map(m => m.x)), Math.max(...all.map(m => m.x)), Math.min(...all.map(m => m.y)), Math.max(...all.map(m => m.y))];
    const [west, north, wide, high] = view(land);
    const side = Math.min(wide, high, Math.max(260, right - left + 70, bottom - top + 110)), inside = (middle, from, all) => Math.min(Math.max(middle - side / 2, from), from + all - side);
    const near = [inside((left + right) / 2, west, wide), inside((top + bottom) / 2, north, high), side, side], scale = side / 420;
    return `<button type="button" class="mini" data-finds aria-label="Open the full map of every find"><svg viewBox="${near.map(x => x.toFixed(1)).join(' ')}" aria-hidden="true"><path class="land" d="${land.paths.join('')}" style="stroke-width:${1.2 * scale}"/>${all.map(m => {
      const r = scale * Math.min(12, 3.2 + 1.2 * Math.sqrt(m.n));
      return m.kind === 'yes' ? `<circle class="yes" cx="${m.x}" cy="${m.y}" r="${r.toFixed(1)}" style="stroke-width:${scale}"/>` : `<path class="sp" d="M${m.x} ${(m.y - r).toFixed(1)}l${r.toFixed(1)} ${r.toFixed(1)}l-${r.toFixed(1)} ${r.toFixed(1)}l-${r.toFixed(1)}-${r.toFixed(1)}z" style="stroke-width:${scale}"/>`;
    }).join('')}</svg><span class="b">${EXPAND}Open the full map</span><span class="marks">${samples.some(x => x.map) ? '<span><i class="yes"></i>Samples</span>' : ''}${specimens.some(x => x.map) ? '<span><i class="sp"></i>Specimens</span>' : ''}</span></button>`;
  }

  /** A short list that opens to all of it. `key` names it among the page's open lines. */
  function listed(key, title, items, most, write, note = '') {
    if (!items.length && !note) return '';
    const all = opened(key);
    return `<section><h4>${title}</h4>${all && items.length > 12 ? `<div class="long" tabindex="0" role="group" aria-label="${title}">${items.map(write).join('')}</div>` : items.slice(0, all ? undefined : most).map(write).join('')}${items.length > most ? `<button type="button" class="lk" data-row="${E(key)}" aria-expanded="${all}">${all ? 'Show fewer' : `Show all ${F(items.length)}`}</button>` : ''}${note ? `<small>${note}</small>` : ''}</section>`;
  }
  const bars = (key, title, values, { most = 4, of, unit, write = x => E(capital(x)) }) => {
    const items = tally(values.filter(Boolean)), none = values.filter(x => !x).length, whole = of || items[0]?.[1];
    return listed(key, title, items, most, ([x, n]) => `<div class="mb"><span>${write(x)}</span><b>${F(n)}</b><i><u style="width:${Math.max(1.5, 100 * n / whole).toFixed(1)}%"></u></i></div>`, none ? `Not stated for ${F(none)} of ${many(values.length, unit)}` : '');
  };
  function months(specimens) {
    const count = MONTHS.map(() => 0), dated = specimens.map(x => monthOf(x.collected)).filter(m => m >= 0);
    if (!dated.length) return '';
    dated.forEach(m => count[m]++);
    const most = Math.max(...count);
    return `<section><h4>Specimens by month</h4><div class="months" role="img" aria-label="${count.map((n, i) => `${MONTHS[i]} ${F(n)}`).join(', ')}">${count.map((n, i) => `<span title="${MONTHS[i]}: ${many(n, 'specimen')}"><i style="height:${n ? Math.max(2, Math.round(56 * n / most)) : 0}px"></i>${MONTHS[i][0]}</span>`).join('')}</div>${dated.length < specimens.length ? `<small>No month for ${F(specimens.length - dated.length)} of ${many(specimens.length, 'specimen')}</small>` : ''}</section>`;
  }

  /** The totals and charts of a merged result. `checked` is how many samples were searched, once that is known. */
  function summary(key, ids, records, checked) {
    const x = load(ids, records);
    if (x instanceof Promise) return '<p class="adding" role="status">Adding up the samples and specimens…</p>';
    if (x.error) return `<p class="adding">The samples and specimens could not be added up. ${E(x.error)} <button type="button" class="lk" data-recount>Try again</button></p>`;
    const { samples } = x, specimens = specimensOf(x.found, records), studied = tally(samples.map(s => s.study)), reads = samples.reduce((n, s) => n + s.reads, 0), of = field => samples.map(s => s[field]);
    const places = [...samples, ...specimens].map(s => s.place).filter(Boolean), states = new Set(places.filter(p => placeParts(p)[0])).size, years = of('collected_from').filter(Boolean).map(d => d.slice(0, 4)).sort();
    const numbers = [[F(studied.length), studied.length === 1 ? 'study' : 'studies'], [F(samples.length), `${samples.length === 1 ? 'sample' : 'samples'}${checked ? `, of ${F(checked)} searched` : ''}`],
      samples.length && [rounded(reads), `${reads === 1 ? 'read' : 'reads'} of these sequences`, F(reads)], [F(specimens.length), specimens.length === 1 ? 'specimen' : 'specimens'],
      states && [F(states), states === 1 ? 'state or province' : 'states and provinces'], years.length && [years[0] === years.at(-1) ? years[0] : `${years[0]}–${years.at(-1)}`, 'samples collected']].filter(Boolean);
    const ecology = samples.length ? [bars(`${key}:material`, 'Sampled from', of('material_group'), { of: samples.length, unit: 'sample' }), bars(`${key}:habitat`, 'Habitat', of('habitat'), { of: samples.length, unit: 'sample' }),
      bars(`${key}:host`, 'Host', of('host'), { most: 3, of: samples.length, unit: 'sample', write: h => `<i>${E(h)}</i>` })] : [];
    const map = smallMap({ ...x, specimens });
    return `<dl class="totals">${numbers.map(([n, what, exact]) => `<div><dt>${what}</dt><dd${exact ? ` title="${exact}"` : ''}>${n}</dd></div>`).join('')}</dl>
<div class="parts${map ? '' : ' mapless'}">${map}<div class="charts">${[...ecology, bars(`${key}:places`, 'Observed in', places, { most: 5, write: p => E(/^(US|CA|MX)$/.test(p) ? `${p}, no state` : p.replace(/, (US|CA|MX)$/, '')) }), months(specimens),
      listed(`${key}:studies`, 'Studies with the most samples', studied, 4, ([id, n]) => `<div class="study"><a href="/studies/${encodeURIComponent(id)}" ${away}>${E(x.studies[id] || id)}</a><b>${F(n)}</b></div>`)].join('')}</div></div>`;
  }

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
  box.addEventListener('close', () => { asking++; box.innerHTML = ''; showing(false); });
  return { summary, openMap, retry, forget };
}
