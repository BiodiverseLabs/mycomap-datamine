// NEON's samples: what was found in those that fit, how two groups of them differ, and how many there are at each site.
{
const $ = id => document.getElementById(id), F = n => Number(n).toLocaleString('en-US');
const E = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const many = (n, one, more = `${one}s`) => `${F(n)} ${n === 1 ? one : more}`, capital = t => t ? t.charAt(0).toUpperCase() + t.slice(1) : '';
const styled = n => { const m = /^(.*?)( sp\. '.*| sp\..*| sect\. .*)$/.exec(n); return m ? `<i>${E(m[1])}</i>${E(m[2])}` : `<i>${E(n)}</i>`; };
const short = id => `DM ${id.slice(0, 4)} ${id.slice(4, 8)} ${id.slice(8, 12)}`;
const json = path => fetch(path).then(async r => { const body = await r.json(); if (!r.ok) throw new Error(body.error?.message || 'It did not load.'); return body; });
const FACETS = ['kind', 'site', 'plot', 'layer', 'surface', 'season', 'year'], CONTROLS = ['q', ...FACETS, 'of', 'least', 'compare', 'a', 'b'];
const KINDS = { soil: 'Soil', bed: 'Stream beds', water: 'Water of lakes, rivers and streams' };
const ANY = { kind: 'Soil, stream beds and water', site: 'Any site', plot: 'Any plot', layer: 'Any soil layer', surface: 'Any stream bed surface', season: 'Any season', year: 'Any year' };
const VALUES = { season: ['spring', 'summer', 'fall', 'winter'], layer: ['organic', 'mineral'], surface: ['rock', 'sand', 'silt', 'wood', 'plants'] };
const OTHERS = { season: 'all other seasons', layer: 'the other layer', surface: 'all other surfaces', year: 'all other years' };
const FROM = { mycomap: 'MycoMap specimen', genbank: 'GenBank type', unite: 'UNITE' };
const PAGE = 25, FIRST = 12;
let page = 1, sort = '', show = '', names = {}, job = 0, whole = false, opened = false, circles = new Map(), last;

/** A value as a sentence says it: "in fall", "in organic soil", "on rock", "in 2018". */
const inside = (of, v) => v === 'others' ? `in ${OTHERS[of]}` : of === 'layer' ? `in ${v} soil` : of === 'surface' ? `on ${v}` : `in ${v}`;
const label = (facet, v) => facet === 'kind' ? KINDS[v] : facet === 'site' ? `${v}, ${names[v]?.name || ''}` : facet === 'plot' ? `Plot ${v}` : facet === 'layer' ? `${capital(v)} soil` : capital(v);
const value = id => $(id).value.trim();

function options(select, any, values, chosen) {
  select.innerHTML = (any === null ? '' : `<option value="">${E(any)}</option>`) + values.map(([v, t]) => `<option value="${E(v)}">${E(t)}</option>`).join('');
  select.value = chosen;
  if (select.selectedIndex < 0) select.selectedIndex = 0;
}
/** The filters, each with how many samples there are under the others. */
function fill({ totals, sites }) {
  const of = value('compare');
  for (const f of FACETS) {
    const order = VALUES[f], chosen = value(f), held = Object.entries(totals[f]);
    if (chosen && !(chosen in totals[f])) held.push([chosen, 0]);
    held.sort(([a], [b]) => f === 'year' ? b.localeCompare(a) : order ? order.indexOf(a) - order.indexOf(b) : a.localeCompare(b));
    options($(f), ANY[f], held.map(([v, n]) => [v, `${label(f, v)} (${F(n)})`]), chosen);
    // A plot's number means nothing without its site, and what is compared can't also be a filter.
    $(f).hidden = f === of || !held.length || f === 'plot' && !value('site') || f === 'layer' && ['bed', 'water'].includes(value('kind')) || f === 'surface' && ['soil', 'water'].includes(value('kind'));
    $(f).classList.toggle('set', !!chosen);
  }
  for (const f of ['q', 'of', 'least']) $(f).classList.toggle('set', !!value(f));
  $('clear').hidden = !['q', 'of', 'least', ...FACETS].some(value);
  $('least').options[0].disabled = !!of;
}
/** The two groups that a comparison can have. */
function groups() {
  const of = value('compare');
  $('two').hidden = !of;
  if (!of) return;
  if (!value('least')) $('least').value = '0.1';  // a comparison never counts less
  const held = VALUES[of] || Object.keys(last?.totals.year || {}).sort().reverse(), all = held.map(v => [v, label(of, v)]);
  options($('a'), null, all, value('a') || (of === 'season' ? 'fall' : held[0]));
  options($('b'), null, [...(held.length > 2 ? [['others', OTHERS[of]]] : []), ...all.filter(([v]) => v !== value('a'))], value('b'));
}

function question(more = {}) {
  const q = new URLSearchParams(), of = value('compare');
  for (const c of CONTROLS) if (value(c) && (of || !['compare', 'a', 'b'].includes(c)) && c !== of && !$(c).disabled && !(c === 'plot' && !value('site'))) q.set(c, value(c));
  if (sort) q.set('sort', sort);
  if (of && show !== 'all') q.set('show', show || 'a');
  for (const [k, v] of Object.entries(more)) q.set(k, v);
  return q;
}
function keep() {
  const q = question();
  if (page > 1) q.set('page', page);
  if (value('compare')) q.set('show', show || 'a');
  history.replaceState(null, '', `${location.pathname}${q.size ? `?${q}` : ''}${location.hash}`);
}

const named = r => {
  if (r.name) return `<button type="button" class="link" data-name="${E(r.name)}" title="List its exact sequences">${styled(r.name)}</button><small>${FROM[r.source] || ''}${r.unsure ? `. In ${many(r.unsure, 'NEON sample')} another name is as close` : ''}</small>`;
  if (!r.closest_names) return '<small>No species name</small>';
  const [first, ...others] = r.closest_names;
  if (r.closest_source === 'nearest') return `<small>No species name. Nearest is ${styled(first)}, ${r.closest_identity}%</small>`;
  return `${styled(first)}${others.length ? `<small>or ${others.slice(0, 2).map(styled).join(' or ')}${others.length > 2 ? ` or ${others.length - 2} more` : ''}</small>` : ''}<small>${r.closest_identity}%, ${FROM[r.closest_source]}</small>`;
};
const link = id => `<a href="/sequences/${id}">${short(id)}</a>`;
const head = (key, text) => `<th class="r"${(sort || 'samples') === key ? ' aria-sort="descending"' : ''}><button type="button" data-k="${key}">${text}</button></th>`;
const share = (n, all) => all ? `${n && n / all < .001 ? 'under 0.1' : (100 * n / all).toFixed(1)}%` : '';

function table({ rows, samples, comparison: c }) {
  const list = value('of') === 'sequences', first = list ? '<th>Sequence</th><th>Closest species</th>' : '<th>Closest species</th>';
  const start = r => list ? `<td>${link(r.id)}</td><td>${named(r)}</td>` : `<td>${named(r)}</td>`;
  const end = r => list ? '' : `<td data-l="Commonest sequence">${link(r.commonest_sequence)}</td>`;
  const last = list ? '' : '<th>Commonest sequence</th>';
  if (!c) {
    $('t').tHead.innerHTML = `<tr>${first}${head('samples', 'Samples')}${head('sites', 'Sites')}<th class="r">Soil plots</th>${last}</tr>`;
    $('t').tBodies[0].innerHTML = rows.map(r => `<tr>${start(r)}<td class="r" data-l="Samples">${F(r.samples)} <small>${share(r.samples, samples)}</small></td><td class="r" data-l="Sites">${F(r.sites)}</td><td class="r" data-l="Soil plots">${F(r.plots)}</td>${end(r)}</tr>`).join('');
    return;
  }
  const cell = (n, expected, of, g) => `<td class="r" data-l="${capital(inside(c.of, g))}">${F(n)} of ${F(of)}<small>${F(expected)} if alike</small></td>`;
  $('t').tHead.innerHTML = `<tr>${first}<th class="r">Samples ${E(inside(c.of, c.a))}</th><th class="r">Samples ${E(inside(c.of, c.b))}</th>${head('sites', 'Sites')}<th></th>${last}</tr>`;
  $('t').tBodies[0].innerHTML = rows.map(r => `<tr>${start(r)}${cell(r.samples_a, r.expected_a, c.samples_a, c.a)}${cell(r.samples_b, r.expected_b, c.samples_b, c.b)}<td class="r" data-l="Sites">${F(r.sites)}</td><td>${r.clear && !(r.samples_a && r.samples_b) ? `<span class="only">Found only ${E(inside(c.of, r.clear === 'a' ? c.a : c.b))}</span>` : ''}</td>${end(r)}</tr>`).join('');
}
function verdict(c) {
  $('verdict').hidden = !c;
  if (!c) return;
  const what = value('of') === 'sequences' ? ['exact sequence'] : ['name'], A = inside(c.of, c.a), B = inside(c.of, c.b);
  if (!c.samples_a) { $('verdict').innerHTML = '<p><b>There is nothing to compare here.</b> No samples of the two groups come from the same place and are alike in everything else. Take away a filter, or compare other groups.</p>'; return; }
  const alike = { season: 'plot or stream, soil layer or surface, and year', layer: 'plot, season and year', surface: 'stream, season and year', year: 'plot or stream, soil layer or surface, and season' }[c.of];
  const chance = n => n < .1 ? 'none' : n < 10 ? String(n) : F(Math.round(n));
  const few = c.sites < c.rule.sites;
  $('verdict').innerHTML = `${few ? `<p><b>This is too few sites to call a difference clear.</b> That takes ${c.rule.sites} or more, so take what stands out here as a lead.</p>` : `<p><b>${many(c.clear_a, ...what)} ${c.clear_a === 1 ? 'is' : 'are'} clearly more frequent ${E(A)}, and ${F(c.clear_b)} ${E(B)}.</b> With the labels swapped at random, on average ${chance(c.chance_a)} and ${chance(c.chance_b)} would look as clear.</p>`}
<p>This sets ${many(c.samples_a, 'sample')} ${E(A)} beside ${F(c.samples_b)} ${E(B)}, from the same ${alike}, at ${many(c.sites, 'site')}. <a href="#limits">What “clearly” means</a></p>
<div class="pills" role="group" aria-label="Which to list"${few ? ' hidden' : ''}>${[['a', `More ${A} (${F(c.clear_a)})`], ['b', `More ${B} (${F(c.clear_b)})`], ['all', 'Everything, clear or not']].map(([k, t]) => `<button type="button" class="pill" data-show="${k}" aria-pressed="${(show || 'a') === k}">${E(t)}</button>`).join('')}</div>`;
}

function sites({ sites: list }) {
  $('st').tBodies[0].innerHTML = list.map(s => `<tr${value('site') === s.site ? ' class="on"' : ''}><td><button type="button" class="link" data-site="${s.site}">${E(s.name)}</button><small>${s.site}, ${E(s.kinds.map(k => ({ soil: 'soil', bed: 'stream bed', water: 'water' })[k]).sort().join(' and '))}</small></td><td>${E(s.state)}</td><td class="r" data-l="Samples">${F(s.samples)}</td><td class="r" data-l="Plots">${s.plots || '–'}</td><td data-l="Years">${s.years.length > 1 ? `${s.years[0]} to ${s.years.at(-1)}<small>${s.years.length} years</small>` : s.years[0]}</td>${[0, 1, 2, 3].map(i => `<td class="r${s.seasons[i] ? '' : ' zero'}" data-l="${['Winter', 'Spring', 'Summer', 'Fall'][i]}">${F(s.seasons[i])}</td>`).join('')}</tr>`).join('');
  // The whole list is long, so it opens when asked, and the site that is chosen shows anyway.
  const rows = [...$('st').tBodies[0].rows];
  if (!whole) rows.forEach((r, i) => { r.hidden = i >= FIRST && !r.classList.contains('on'); });
  $('more').hidden = whole || rows.length <= FIRST;
  $('more').textContent = `Show all ${rows.length} sites`;
  const missing = ['winter', 'spring', 'summer', 'fall'].map((w, i) => [w, list.filter(s => !s.seasons[i]).length]).filter(x => x[1]);
  $('sitesay').textContent = `${FACETS.some(f => !['site', 'plot'].includes(f) && value(f)) ? 'For the filters chosen above, apart from site and plot. ' : ''}${missing.length ? `Sampling is uneven: ${missing.map(([w, n], i) => `${i ? '' : 'of '}${i ? '' : `${many(list.length, 'site')}, `}${F(n)} ${n === 1 ? 'has' : 'have'} no ${w} samples`).join(', ')}.` : ''}`;
  const held = new Map(list.map(s => [s.site, s]));
  for (const [code, dot] of circles) {
    const n = held.get(code)?.samples || 0;
    dot.setAttribute('r', n ? (4 + Math.sqrt(n) * .42).toFixed(1) : 3.5);
    dot.classList.toggle('none', !n);
    dot.classList.toggle('on', value('site') === code);
  }
  const now = names[value('site')];
  $('pick').innerHTML = now ? `<span><b>${E(now.name)}</b> (${now.site}), ${E(now.state)}: ${many(held.get(now.site)?.samples || 0, 'sample')}</span> <button type="button" class="btn" id="all">Show all sites</button>` : 'Larger dots have more samples. Choose one to see that site alone.';
  if (now) $('all').onclick = () => { $('site').value = $('plot').value = ''; draw(); };
}

async function draw(to = 1) {
  const mine = ++job;
  page = to;
  $('found').setAttribute('aria-busy', true);
  const q = question();
  const answer = await json(`/api/v1/neon?${question({ limit: PAGE, offset: (page - 1) * PAGE })}`).catch(e => ({ failed: e.message }));
  if (mine !== job) return;
  $('found').removeAttribute('aria-busy');
  if (answer.failed) { $('n').textContent = answer.failed; $('t').hidden = $('file').hidden = $('pager').hidden = $('verdict').hidden = true; return; }
  last = answer;
  // At one or two sites nothing counts as clear, so an empty list would hide what there is.
  if (!show && answer.comparison?.samples_a && answer.comparison.sites < answer.comparison.rule.sites) { show = 'all'; opened = true; return draw(); }
  if (opened && answer.comparison?.sites >= answer.comparison?.rule.sites) { show = ''; opened = false; return draw(); }
  if (answer.total && !answer.rows.length && page > 1) return draw(Math.ceil(answer.total / PAGE));
  for (const s of answer.sites) names[s.site] ||= s;
  keep(); fill(answer); sites(answer); verdict(answer.comparison); table(answer);
  const { total, samples, comparison } = answer, list = value('of') === 'sequences', what = list ? 'exact sequence' : 'species name';
  $('n').textContent = `${total ? many(total, what) : `No ${what}`}${comparison ? '' : ` in ${many(samples, 'sample')}`}${total > PAGE ? `, ${F((page - 1) * PAGE + 1)} to ${F(Math.min(total, page * PAGE))} shown` : ''}`;
  $('which').textContent = list ? 'Only sequences with 0.1% of the reads or more in at least three NEON samples are listed. The closest species is a match of the DNA, not an identification.' : 'A name is that of the closest reference, 99.2% alike or more, and not an identification. Choose one to list its exact sequences.';
  $('t').hidden = $('file').hidden = !total;
  q.set('format', 'tsv'); q.set('limit', 5000);
  $('file').href = `/api/v1/neon?${q}`;
  $('file').textContent = total > 5000 ? 'Download the first 5,000 (TSV)' : 'Download the list (TSV)';
  const pages = Math.ceil(total / PAGE);
  $('pager').hidden = pages < 2;
  $('pager').innerHTML = `<button type="button" class="chip" ${page < 2 ? 'disabled' : ''}>‹ Previous</button><span>Page ${F(page)} of ${F(pages)}</span><button type="button" class="chip" ${page >= pages ? 'disabled' : ''}>Next ›</button>`;
  const [back, next] = $('pager').querySelectorAll('button'), go = n => { draw(n); $('n').scrollIntoView({ block: 'center' }); };
  back.onclick = () => go(page - 1); next.onclick = () => go(page + 1);
}

// ---------------------------------------------------------------- what people do

$('f').addEventListener('submit', e => { e.preventDefault(); draw(); });
$('f').addEventListener('change', e => { if (e.target.id === 'site') $('plot').value = ''; if (e.target.id !== 'q') draw(); });
let wait = 0;
$('q').addEventListener('input', () => { clearTimeout(wait); wait = setTimeout(draw, 450); });
$('clear').onclick = () => { for (const c of ['q', 'of', 'least', ...FACETS]) $(c).value = ''; draw(); };
$('compare').onchange = () => { $('a').innerHTML = $('b').innerHTML = ''; show = sort = ''; if (value('compare')) $(value('compare')).value = ''; groups(); draw(); };
$('more').onclick = () => { whole = true; sites(last); };
$('a').onchange = () => { groups(); draw(); };
$('b').onchange = () => draw();
$('verdict').addEventListener('click', e => { const k = e.target.closest('[data-show]')?.dataset.show; if (k) { show = k; opened = false; draw(); } });
$('t').addEventListener('click', e => {
  const key = e.target.closest('[data-k]')?.dataset.k, name = e.target.closest('[data-name]')?.dataset.name;
  if (key) { sort = key === 'samples' ? '' : key; draw(); }
  if (name) { $('q').value = name; $('of').value = 'sequences'; show = value('compare') ? 'all' : ''; draw(); $('found').scrollIntoView(); }
});
$('st').addEventListener('click', e => { const code = e.target.closest('[data-site]')?.dataset.site; if (code) { $('site').value = code; $('plot').value = ''; draw(); $('found').scrollIntoView(); } });

Promise.all([json('/api/v1/neon?limit=0'), json('/data/land.json')]).then(([all, land]) => {
  for (const s of all.sites) names[s.site] = s;
  last = all;
  $('held').innerHTML = [[all.samples, 'samples'], [all.sites.length, 'sites'], [all.sites.reduce((n, s) => n + s.plots, 0), 'soil plots'], [Object.keys(all.totals.year).length, `years, ${Object.keys(all.totals.year)[0]} to ${Object.keys(all.totals.year).at(-1)}`]].map(([n, t]) => `<li><b>${F(n)}</b>${t}</li>`).join('');
  const map = $('map'), view = zoomMap(map);
  // The map shows the part of the land that has sites, with some room around them.
  const xs = all.sites.map(s => s.map[0]), ys = all.sites.map(s => s.map[1]), [left, top] = [Math.min(...xs) - 60, Math.min(...ys) - 40];
  view.frame([left, top, Math.max(...xs) + 60 - left, Math.max(...ys) + 40 - top]);
  map.innerHTML = `<path class="land" d="${land.paths.join('')}"/>` + [...all.sites].sort((a, b) => b.samples - a.samples).map(s => `<circle cx="${s.map[0]}" cy="${s.map[1]}" r="4" data-site="${s.site}"><title>${E(s.name)}, ${E(s.state)}: ${many(s.samples, 'sample')}</title></circle>`).join('');
  circles = new Map([...map.querySelectorAll('circle')].map(c => [c.dataset.site, c]));
  map.addEventListener('click', e => { const code = e.target.dataset?.site; if (code) { $('site').value = code; $('plot').value = ''; draw(); } });
  // What the address asks for. The lists of choices have to be there first.
  const from = new URLSearchParams(location.search);
  fill(all);
  for (const c of ['q', 'of', 'least', 'compare', ...FACETS]) if (from.get(c)) { if (c === 'plot') options($(c), ANY[c], [[from.get(c), '']], from.get(c)); else $(c).value = from.get(c); }
  for (const c of ['a', 'b']) if (from.get(c)) options($(c), null, [[from.get(c), '']], from.get(c));
  groups();
  sort = ['sites', 'name'].includes(from.get('sort')) ? from.get('sort') : '';
  show = ['a', 'b', 'all'].includes(from.get('show')) ? from.get('show') : '';
  return draw(+from.get('page') > 0 ? Math.round(+from.get('page')) : 1);
}).catch(e => { $('n').textContent = e.message; });
}
