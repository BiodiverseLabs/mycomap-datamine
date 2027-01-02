// One study: what the catalog knows of it, its papers, the samples that have been searched, and the sequences found in them.
{
const $ = id => document.getElementById(id), F = n => Number(n).toLocaleString('en-US');
const E = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const many = (n, one, more = `${one}s`) => `${F(n)} ${n === 1 ? one : more}`, capital = t => t ? t.charAt(0).toUpperCase() + t.slice(1) : '';
const short = id => `DM ${id.slice(0, 4)} ${id.slice(4, 8)} ${id.slice(8, 12)}`;
const styled = n => { const m = /^(.*?)( sp\. '.*| sp\..*| sect\. .*)$/.exec(n); return m ? `<i>${E(m[1])}</i>${E(m[2])}` : `<i>${E(n)}</i>`; };
const ncbi = (kind, id) => `https://www.ncbi.nlm.nih.gov/${kind}/${encodeURIComponent(id)}`;
const paperLink = p => p.library_id ? `https://library.mycomap.org/works/${encodeURIComponent(p.library_id)}` : `https://doi.org/${encodeURI(p.doi).replaceAll('#', '%23')}`;
const json = path => fetch(path).then(async r => { const body = await r.json(); if (!r.ok) throw Object.assign(new Error(body.error?.message || 'It did not load.'), body.error); return body; });
const STATUS = { ready: 'Ready for processing', check: 'Still unclear', not: 'Likely another marker', other: 'Likely not fungal' };
const PAGE = 25, SIZES = [25, 50, 100], KINDS = { negative: 'Negative control', positive: 'Mock community or other positive control' };

const REGIONS = ['ITS1', 'ITS2', ...LOCI.windows];
let regions = ['ITS1', 'ITS2']; // those with reads in this study's searched samples
let s;

const paper = p => `<a class="pap" href="${E(paperLink(p))}"><span class="t">${E(p.title)}</span><small>${E((p.authors || []).join(', '))}${p.author_count > (p.authors || []).length ? ` and ${many(p.author_count - p.authors.length, 'other')}` : ''}</small><small>${p.confirmed ? '' : 'Probable match, not confirmed. '}<i>${E(p.journal)}</i>${p.journal ? ', ' : ''}${E(p.year)}</small>${p.library_id ? '<span class="go l"><img src="/assets/library-logo.png" alt="">Library</span>' : '<span class="go">Publisher ↗</span>'}</a>`;
/** A state opens on the Places map; a country, for samples that name no state, lists its studies. */
const placeLink = p => `<a href="${s.countries.includes(p) ? `/studies#${new URLSearchParams({ place: p })}` : `/places#${new URLSearchParams({ state: p })}`}">${E(p)}</a>`;
const folded = (list, most) => list.length > most ? `${list.slice(0, most).join(', ')} <details><summary>and ${list.length - most} more</summary> ${list.slice(most).join(', ')}</details>` : list.join(', ');
const day = r => r.collected_from ? r.collected_from + (r.collected_to && r.collected_to !== r.collected_from ? ` to ${r.collected_to}` : '') : '';

function searchedRow(r) {
  const where = [r.state, r.country].filter(Boolean).join(', ');
  return `<tr><td>${E(where || 'Place not stated')}${r.ecoregion ? `<small>${E(r.ecoregion)}</small>` : ''}</td><td data-l="Collected">${E(day(r) || 'Not stated')}</td>
<td data-l="Sampled from">${E(capital([r.material || r.material_group, r.habitat, r.host_common_name || r.host].filter(Boolean).join(', ')) || 'Not stated')}${r.submitted_words ? `<small>Submitted as “${E(r.submitted_words)}”</small>` : ''}</td>
${onlyITS() ? regions.map(g => `<td class="r" data-l="${g} reads">${readsOf(r, g) ? F(readsOf(r, g)) : '–'}</td>`).join('') : `<td data-l="Reads by region">${regions.filter(g => readsOf(r, g)).map(g => `<span class="rr">${LOCI.region(g)} <b>${F(readsOf(r, g))}</b></span>`).join(' ') || '–'}</td>`}
<td data-l="Archive">${/^SAM/.test(r.id) ? `<a href="${ncbi('biosample', r.id)}">${E(r.id)}</a> ` : ''}${ARCHIVE.run(r.run, E(r.run))}</td></tr>`;
}
/** A sample's reads of one region. */
const readsOf = (r, g) => r[`${g.toLowerCase()}_reads`] || 0;
const onlyITS = () => regions.every(g => LOCI.of(g) === 'ITS');
/** The control samples the submitter deposited, as far as their labels say. An edition without this count says nothing. */
function controls() {
  if (s.controls?.length) {
    const n = kind => s.controls.filter(c => c.kind === kind).length;
    return `<div><dt>Control samples</dt><dd><a href="#controls">${[n('negative') && many(n('negative'), 'negative'), n('positive') && many(n('positive'), 'positive or mock', 'positive or mock')].filter(Boolean).join(', ')}</a></dd></div>`;
  }
  if (s.negative_controls === undefined) return '';
  const held = [s.negative_controls && many(s.negative_controls, 'negative control'), s.mock_communities && many(s.mock_communities, 'mock community', 'mock communities')].filter(Boolean);
  return `<div><dt>Control samples</dt><dd>${held.join(', ') || '<small>None labelled in the archive</small>'}</dd></div>`;
}
const read = c => c.runs_read > 0;
function controlRow(c) {
  const count = n => read(c) ? F(n || 0) : '<small>Not read</small>';
  return `<tr><td>${KINDS[c.kind]}${c.step ? `<small>Checks: ${E(c.step)}</small>` : ''}</td><td data-l="Labelled">${c.words ? `“${E(c.words)}”` : 'Not stated'}${c.doubt ? `<small>Uncertain. ${E(c.doubt)}.</small>` : ''}</td>
<td class="r" data-l="Reads opened">${count(c.reads_opened)}</td><td class="r" data-l="With a complete ITS1">${count(c.its1_reads)}</td><td class="r" data-l="With a complete ITS2">${count(c.its2_reads)}</td>
<td data-l="Archive">${/^SAM/.test(c.biosample) ? `<a href="${ncbi('biosample', c.biosample)}">${E(c.biosample)}</a> ` : ''}${ARCHIVE.run(c.run, E(c.run))}${c.runs > 1 ? `<small>and ${many(c.runs - 1, 'other')}</small>` : ''}</td></tr>`;
}
/** The study's own controls, one row each. Nothing here says what a sequence in a control means: that is for the reader. */
function controlList() {
  if (!s.controls?.length) return '';
  const unread = s.controls.filter(c => !read(c)).length;
  return `<section id="controls"><div class="in"><h2>Control samples</h2><p class="sub">Samples that the submitter labelled as controls. Negative controls are blanks, meant to hold no sample. Mock communities are known mixtures. Other controls may have been run and not labelled.</p>
<p class="note">Counts are from the first 10,000 reads of each file in the archive.${unread ? ` ${unread === s.controls.length ? 'None of these has been read yet.' : `${F(unread)} of the ${F(s.controls.length)} ${unread === 1 ? 'has' : 'have'} not been read yet.`}` : ''}</p>
<table class="stack"><thead><tr><th>Kind</th><th>Labelled</th><th class="r">Reads opened</th><th class="r">Complete ITS1</th><th class="r">Complete ITS2</th><th>Archive</th></tr></thead><tbody id="controlled">${s.controls.slice(0, PAGE).map(controlRow).join('')}</tbody></table>
${s.controls.length > PAGE ? `<button type="button" class="btn more" id="allcontrols">Show all ${F(s.controls.length)}</button>` : ''}</div></section>`;
}
// ---------------------------------------------------------------- lists: pages, sorting, and filters that are kept in the address

/** Page numbers under a list. `at` is {page, size, total}, `go` is called with a page and a size. */
function pager(box, { page, size, total }, go) {
  const pages = Math.max(1, Math.ceil(total / size)), what = box.dataset.of;
  box.hidden = total <= SIZES[0];
  box.innerHTML = `<button type="button" class="chip" ${page < 2 ? 'disabled' : ''}>‹ Previous</button><label>Page <input type="number" inputmode="numeric" min="1" max="${pages}" value="${page}" aria-label="Page of ${what}"> of ${F(pages)}</label><button type="button" class="chip" ${page >= pages ? 'disabled' : ''}>Next ›</button><label class="size"><select aria-label="${capital(what)} on a page">${SIZES.map(n => `<option value="${n}" ${n === size ? 'selected' : ''}>${n} a page</option>`).join('')}</select></label>`;
  const [back, next] = box.querySelectorAll('button'), number = box.querySelector('input');
  back.onclick = () => go(page - 1, size);
  next.onclick = () => go(page + 1, size);
  number.onchange = () => go(Math.min(pages, Math.max(1, Math.round(+number.value) || 1)), size);
  // Stays near the row that is at the top now.
  box.querySelector('select').onchange = e => go(Math.floor((page - 1) * size / e.target.value) + 1, +e.target.value);
}
const range = ({ page, size, total }) => total > size ? `, ${F((page - 1) * size + 1)} to ${F(Math.min(total, page * size))} shown` : '';
/** Column heads that sort. `order` is a column's key, with a minus sign for the largest or last first. */
function markOrder(table, order) {
  for (const th of table.tHead.rows[0].cells) {
    const key = th.querySelector('button')?.dataset.k;
    if (key && key === order.replace('-', '')) th.setAttribute('aria-sort', order[0] === '-' ? 'descending' : 'ascending'); else th.removeAttribute('aria-sort');
  }
}
const sorter = (key, label, right) => `<th${right ? ' class="r"' : ''}><button type="button" data-k="${key}">${label}</button></th>`;
/** The order after a click on a head: the other way round if it is the one in use, and otherwise `first`. */
const turned = (order, key, first) => order.replace('-', '') === key ? (order[0] === '-' ? key : `-${key}`) : first + key;
/** Fills controls from the address, and writes them there. `controls` is {name in the address: control}; what is not chosen is left out. */
const from = new URLSearchParams(location.search);
function restore(controls) {
  for (const [name, c] of Object.entries(controls)) if (from.get(name) && (c.tagName !== 'SELECT' || [...c.options].some(o => o.value === from.get(name)))) c.value = from.get(name);
}
function keep(values) {
  const now = new URLSearchParams(location.search);
  for (const [name, v] of Object.entries(values)) if (v) now.set(name, v); else now.delete(name);
  history.replaceState(null, '', `${location.pathname}${now.size ? `?${now}` : ''}${location.hash}`);
}
const whole = (name, otherwise) => +from.get(name) > 0 ? Math.round(+from.get(name)) : otherwise;
const sizeFrom = name => SIZES.includes(whole(name, PAGE)) ? whole(name, PAGE) : PAGE;
const mark = controls => { for (const c of controls) c.classList.toggle('set', !!c.value.trim()); };
const choose = (id, label, options) => `<select id="${id}" aria-label="${label}">${options.map(([v, t]) => `<option value="${E(v)}">${E(t)}</option>`).join('')}</select>`;

// ---------------------------------------------------------------- the samples searched

const NONE = 'Not stated';
/** Each filter of the samples: its control, its name in the address, what it is about, and a sample's value. */
const BY = [['sp', 'place', 'place', r => r.state || r.country], ['sm', 'sampled', 'kind of sample', r => capital(r.material || r.material_group)], ['sh', 'habitat', 'habitat', r => capital(r.habitat)],
  ['so', 'host', 'host', r => r.host], ['sy', 'year', 'year', r => r.collected_from?.slice(0, 4)]];
const ORDERS = { place: r => [r.state, r.country].filter(Boolean).join(', '), collected: r => r.collected_from || '', sampled: r => [r.material || r.material_group, r.habitat, r.host].filter(Boolean).join(', '), its1: r => r.its1_reads || 0, its2: r => r.its2_reads || 0, reads: r => Math.max(...regions.map(g => readsOf(r, g))) };
let samples = { page: 1, size: PAGE, order: '', listed: [] };

function samplesSection() {
  const selects = BY.map(([id, , about, of]) => {
    const n = new Map();
    for (const r of s.searched) { const v = of(r) || NONE; n.set(v, (n.get(v) || 0) + 1); }
    // One value for all of them leaves nothing to choose.
    const values = [...n].sort((a, b) => (a[0] === NONE) - (b[0] === NONE) || (about === 'year' ? b[0].localeCompare(a[0]) : b[1] - a[1] || a[0].localeCompare(b[0])));
    return values.length < 2 ? '' : choose(id, capital(about), [['', `Any ${about}`], ...values.map(([v, m]) => [v, `${v} (${F(m)})`])]);
  }).join('');
  const held = regions.filter(g => s.searched.some(r => readsOf(r, g)));
  const form = s.searched.length < 6 ? '' : `<form class="filters" id="sf"><input id="sq" type="search" placeholder="Search places, habitats, hosts, submitted words and accessions" aria-label="Search the samples">${selects}${held.length > 1 ? choose('sr', 'Region', [['', onlyITS() ? 'Any ITS region' : 'Any region'], ...held.map(g => [`${g.toLowerCase()}_reads`, `With ${LOCI.region(g)} reads`])]) : ''}<button type="button" class="btn" id="sc" hidden>Clear filters</button></form>`;
  return `<section id="samples" class="cream"><div class="in"><h2>${s.searched.length === 1 ? 'The sample searched' : 'Samples searched'}</h2>${form}
<div class="bar"><p id="sn" role="status"></p><button type="button" class="btn" id="sd">Download these samples (CSV)</button></div>
<table class="stack" id="st"><thead><tr>${sorter('place', 'Place')}${sorter('collected', 'Collected')}${sorter('sampled', 'Sampled from')}${onlyITS() ? sorter('its1', 'ITS1 reads', 1) + sorter('its2', 'ITS2 reads', 1) : sorter('reads', 'Reads by region')}<th>Archive</th></tr></thead><tbody></tbody></table><div class="pager" id="sg" data-of="samples"></div></div></section>`;
}
/** Finds the samples that fit and shows a page of them. */
function drawSamples(page = 1) {
  const value = id => $(id)?.value || '', words = value('sq').toLowerCase().split(/\s+/).filter(Boolean), { order } = samples, key = ORDERS[order.replace('-', '')];
  let list = s.searched.filter(r => words.every(w => r.words.includes(w)) && BY.every(([id, , , of]) => !value(id) || (of(r) || NONE) === value(id)) && (!value('sr') || r[value('sr')]));
  // A sample that doesn't say comes last either way.
  if (key) list = list.map(r => [key(r), r]).sort(([a], [b]) => (a === '') - (b === '') || (order[0] === '-' ? -1 : 1) * (typeof a === 'number' ? a - b : a.localeCompare(b))).map(x => x[1]);
  samples = { ...samples, listed: list, total: list.length, page: Math.min(page, Math.max(1, Math.ceil(list.length / samples.size))) };
  const { size, total } = samples;
  $('st').tBodies[0].innerHTML = list.slice((samples.page - 1) * size, samples.page * size).map(searchedRow).join('');
  $('st').hidden = $('sd').hidden = !total;
  $('sn').textContent = !total ? 'No sample fits all of these filters.' : `${total < s.searched.length ? `${F(total)} of ${many(s.searched.length, 'sample')} fit` : many(total, 'sample')}${range(samples)}`;
  markOrder($('st'), order);
  pager($('sg'), samples, (p, n) => { samples.size = n; drawSamples(p); $('samples').scrollIntoView(); });
  const controls = [$('sq'), ...BY.map(([id]) => $(id)), $('sr')].filter(Boolean);
  mark(controls);
  if ($('sc')) $('sc').hidden = !controls.some(c => c.value);
  keep({ sample: value('sq').trim(), ...Object.fromEntries(BY.map(([id, name]) => [name, value(id)])), its: value('sr'), order, samples: samples.page > 1 ? samples.page : '', rows: size === PAGE ? '' : size });
}
/** One cell of a CSV file. A leading = + @ or - could run as a formula in a spreadsheet, so it gets an apostrophe. */
const cell = v => { let t = String(v ?? ''); if (/^[=+@-]/.test(t)) t = `'${t}`; return /[",\n]/.test(t) ? `"${t.replaceAll('"', '""')}"` : t; };
const COLUMNS = ['id', 'run', 'country', 'state', 'latitude', 'longitude', 'ecoregion', 'collected_from', 'collected_to', 'material', 'material_group', 'habitat', 'host', 'host_common_name', 'submitted_words'];
function startSamples() {
  for (const r of s.searched) r.words = [r.id, r.run, r.country, r.state, r.ecoregion, r.material, r.material_group, r.habitat, r.host, r.host_common_name, r.submitted_words, r.collected_from].filter(Boolean).join(' ').toLowerCase();
  restore(Object.fromEntries([['sample', $('sq')], ...BY.map(([id, name]) => [name, $(id)]), ['its', $('sr')]].filter(x => x[1])));
  if (Object.hasOwn(ORDERS, (from.get('order') || '').replace('-', ''))) samples.order = from.get('order');
  samples.size = sizeFrom('rows');
  $('sf')?.addEventListener('input', () => drawSamples());
  $('sf')?.addEventListener('submit', e => e.preventDefault());
  if ($('sc')) $('sc').onclick = () => { $('sf').reset(); drawSamples(); $('sq').focus(); };
  $('st').tHead.onclick = e => { const k = e.target.closest('button')?.dataset.k; if (k) { samples.order = turned(samples.order, k, /^(its|reads)/.test(k) ? '-' : ''); drawSamples(); } };
  $('sd').onclick = () => {
    const columns = [...COLUMNS, ...regions.map(g => `${g.toLowerCase()}_reads`)];
    const text = [columns, ...samples.listed.map(r => columns.map(c => r[c]))].map(r => r.map(cell).join()).join('\n');
    const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(new Blob([text], { type: 'text/csv' })), download: `${s.id}-samples.csv` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  drawSamples(whole('samples', 1));
}

// ---------------------------------------------------------------- the sequences found

/** What the study's own controls held of one sequence, or nothing if none of that kind was read. */
const own = q => [['negative', 'negative'], ['positive', 'positive or mock']].filter(([k]) => q[`own_${k}_runs`] > 0)
  .map(([k, label]) => `${many(q[`own_${k}_reads`], 'read')} in ${F(q[`own_${k}_runs`])} ${label}`).join('<br>') || 'Not seen';
const hasOwn = () => s.controls?.some(read), can = what => s.filters?.includes(what);
const outOf = (n, of) => n ? `${F(n)}${of ? ` of ${F(of)}` : ''}` : '–';
const checked = q => s.checked_against.by_region?.[q.region] || s.checked_against;
const FROM = { mycomap: 'MycoMap specimen', genbank: 'GenBank type', unite: 'UNITE' };
const same = q => q.specimen_name ? `Same bases as ${many(q.specimens, 'specimen')}` : '';
/** The names of the closest reference, and how close it is. Several names can be equally close. */
function closest(q) {
  if (!can('names')) return q.specimen_name ? `${styled(q.specimen_name)}<small>${many(q.specimens, 'specimen')} in all</small>` : 'None';
  const names = q.closest_names || [], alike = `${q.closest_identity}%`, extra = same(q) && `<small>${same(q)}</small>`;
  if (q.closest_source === 'nearest') return `<small>No species name. Nearest is ${styled(names[0])}, ${alike}</small>${extra}`;
  if (!names.length) return `<small>${q.likely_error ? 'Not looked for' : 'No species name'}</small>${extra}`;
  const others = names.slice(1);
  return `${styled(names[0])}${others.length ? `<small>or ${others.length < 3 ? others.map(styled).join(' or ') : `<details><summary>${F(others.length)} other names as close</summary>${others.map(styled).join(', ')}</details>`}</small>` : ''}<small>${alike}, ${FROM[q.closest_source]}</small>${extra}`;
}
const sequenceRow = q => `<tr><td><a href="/sequences/${q.id}?region=${q.region}">${short(q.id)}</a>${q.likely_error ? '<span class="tag">Likely error</span>' : ''}</td><td data-l="${can('names') ? 'Closest species' : 'Specimens with the same bases'}">${closest(q)}</td><td data-l="Region">${LOCI.region(q.region)}${q.fungal ? `<small>${LOCI.fungal(q.fungal)}</small>` : ''}</td><td class="r" data-l="Reads here">${F(q.reads_here)}</td><td class="r" data-l="Samples here">${F(q.samples_here)}</td>
<td class="r" data-l="All studies with it">${F(q.studies)}</td><td class="r" data-l="All samples with it">${F(q.samples)}</td>${hasOwn() ? `<td data-l="In this study’s controls">${own(q)}</td>` : ''}<td class="r" data-l="All negative controls with it">${outOf(q.negative_controls, checked(q).negative_controls)}</td><td class="r" data-l="All mock communities with it">${outOf(q.mock_communities, checked(q).mock_communities)}</td></tr>`;

/** The choices of each filter: its control, its name in the address, a label, and [value, text, what it asks of the API]. */
const ASK = () => [
  ['qr', 'region', 'Region', [['', onlyITS() ? 'Both ITS regions' : 'All regions'], ...regions.map(g => [g, LOCI.region(g), { region: g }])]],
  can('names') && ['qn', 'named', 'Closest species', [['', 'With or without a species name'], ['species', 'With a species name (99.2% or closer)', { named: 'species' }], ['identical', 'With a 100% match', { named: 'species', min_identity: 100 }], ['mycomap', 'Named by a MycoMap specimen', { named: 'mycomap' }],
    ['genbank', 'Named by a GenBank type', { named: 'genbank' }], ['unite', 'Named by UNITE', { named: 'unite' }], ['nearest', 'Nearest species 95 to 99.2% alike', { named: 'nearest' }], ['none', 'Without a species name', { named: 'none' }]]],
  can('columns') && ['qh', 'here', 'Samples here', [['', 'In any number of samples here'], ...[2, 5, 10, 50, 100].filter(n => n <= s.searched.length).map(n => [`${n}`, `In ${n} or more samples here`, { min_samples_here: n }])]],
  can('columns') && ['qd', 'reads', 'Reads here', [['', 'Any number of reads here'], ...[10, 100, 1000, 10000].map(n => [`${n}`, `${F(n)} or more reads here`, { min_reads_here: n }])]],
  can('columns') && ['qs', 'studies', 'Studies', [['', 'In any number of studies'], ...[2, 5, 10, 50, 100].map(n => [`${n}`, `In ${n} or more studies`, { min_studies: n }])]],
  can('columns') && ['qc', 'controls', 'Controls', [['', 'In controls or not'], ...(hasOwn() ? [['own', 'Not in this study’s negative controls', { own_controls: 'hide' }]] : []), ['negative', 'Not in any negative control', { negative_controls: 'hide' }], ['any', 'Not in any control or mock community', { negative_controls: 'hide', mock_communities: 'hide' }]]],
  regions.some(g => LOCI.of(g) === 'ITS') && ['qe', 'errors', 'Likely errors', [['', 'Likely errors shown'], ['hide', 'Likely errors hidden', { likely_errors: 'hide' }]]],
].filter(Boolean);
const API_ORDER = { name: 'name', reads: 'reads_here', here: 'samples_here', studies: 'studies', samples: 'samples' };
let sequences = { page: 1, size: PAGE, order: '-reads', total: 0 }, all = null, job = 0, ask = [];

function sequencesSection() {
  const head = (key, label) => can('columns') ? sorter(key, label, 1) : `<th class="r">${label}</th>`;
  return `<section id="sequences"><div class="in"><h2>Sequences found</h2><p class="sub">Only sequences also found in at least one other searched sample are listed. ${onlyITS() ? '' : 'Regions are counted apart, because sequences of different regions can’t be compared. '}Likely errors are marked. The check for chimeras is on each sequence’s own page.${s.checked_against.negative_controls ? ` The last columns say in how many of the ${F(s.checked_against.negative_controls)} ${onlyITS() ? '' : 'ITS '}negative controls searched (blanks) and ${F(s.checked_against.mock_communities)} mock communities (known mixtures made in a laboratory) each one also turned up, whichever study they belong to.` : ''}${hasOwn() ? ' “In this study’s controls” is about <a href="#controls">its own controls</a>, and counts only the first 10,000 reads of each.' : ''}</p>
${can('names') ? '<p class="sub">The closest species is a match of the DNA, not an identification. It is given at 99.2% or closer: from MycoMap’s specimens first, then GenBank’s types, then UNITE.</p>' : ''}
<form class="filters" id="qf">${can('names') ? '<input id="qq" type="search" placeholder="Closest species, genus or sequence ID" aria-label="Search by closest species, genus or sequence ID">' : ''}${ask.map(([id, , label, options]) => choose(id, label, options)).join('')}<button type="button" class="btn" id="qx" hidden>Clear filters</button></form>
<p class="note" id="errornote" hidden>“Likely error” means a sequence one base away has at least 200 times as many reads over all samples searched. Some are real close relatives.</p>
<div class="bar"><p id="found" role="status">Loading the sequences…</p><a class="btn" id="file" download="${E(s.id)}-sequences.tsv" hidden>Download</a></div>
<table class="stack" id="t" hidden><thead><tr><th>Sequence</th>${can('names') ? sorter('name', 'Closest species') : '<th>Specimens with the same bases</th>'}<th>Region</th>${head('reads', 'Reads here')}${head('here', 'Samples here')}${head('studies', 'All studies')}${head('samples', 'All samples')}${hasOwn() ? '<th>In this study’s controls</th>' : ''}<th class="r">All negative controls</th><th class="r">All mock communities</th></tr></thead><tbody id="list"></tbody></table><div class="pager" id="qg" data-of="sequences" hidden></div></div></section>`;
}
/** Asks for one page of the sequences that fit the filters. */
async function drawSequences(page = 1) {
  const mine = ++job, path = `/api/v1/studies/${encodeURIComponent(s.id)}/sequences`, { size, order } = sequences, text = $('qq')?.value.trim() || '';
  const only = new URLSearchParams(text ? { q: text } : {});
  for (const [id, , , options] of ask) for (const [k, v] of Object.entries(options.find(o => o[0] === $(id).value)?.[2] || {})) only.set(k, v);
  const filtered = only.size > 0;
  if (order !== '-reads') { only.set('sort', API_ORDER[order.replace('-', '')]); only.set('order', order[0] === '-' ? 'descending' : 'ascending'); }
  const controls = [$('qq'), ...ask.map(([id]) => $(id))].filter(Boolean);
  mark(controls);
  $('qx').hidden = !filtered;
  keep({ q: text, ...Object.fromEntries(ask.map(([id, name]) => [name, $(id).value])), sort: order === '-reads' ? '' : order, page: page > 1 ? page : '', size: size === PAGE ? '' : size });
  $('sequences').setAttribute('aria-busy', true);
  const answer = await json(`${path}?${only}${only.size ? '&' : ''}limit=${size}&offset=${(page - 1) * size}`).catch(e => ({ failed: e.message }));
  if (mine !== job) return;
  $('sequences').removeAttribute('aria-busy');
  if (answer.failed) { $('found').textContent = answer.failed; $('t').hidden = $('file').hidden = $('qg').hidden = true; return; }
  const { total, sequences: rows } = answer;
  // An address can name a page that the list no longer has.
  if (total && !rows.length && page > 1) return drawSequences(Math.ceil(total / size));
  sequences = { ...sequences, page, total };
  if (!filtered) all = total;
  $('list').innerHTML = rows.map(sequenceRow).join('');
  $('found').textContent = total ? `${filtered && all ? `${F(total)} of ${many(all, 'sequence')} fit` : `${many(total, 'sequence')}${filtered ? ' fit' : ''}`}${range(sequences)}` : filtered ? 'No repeated sequence in this study fits all of these filters.' : `No repeated ${onlyITS() ? 'ITS ' : ''}sequence was found in this study.`;
  // An edition made without the flags answers null, and then there is nothing to hide.
  if (rows.some(q => LOCI.of(q.region) === 'ITS') && !rows.some(q => typeof q.likely_error === 'boolean') && !$('qe').value) $('qe').hidden = true;
  $('errornote').hidden = !$('qe')?.value && !rows.some(q => q.likely_error);
  $('t').hidden = $('file').hidden = !total;
  $('file').href = `${path}?${only}${only.size ? '&' : ''}limit=5000&format=tsv`;
  $('file').textContent = total > 5000 ? 'Download the first 5,000 (TSV)' : 'Download the list (TSV)';
  if (can('columns')) markOrder($('t'), order);
  pager($('qg'), sequences, (p, n) => { sequences.size = n; drawSequences(p); $('found').scrollIntoView({ block: 'center' }); });
}
function startSequences() {
  let wait = 0;
  const box = $('qq');
  if (box) {
    const names = q => json(`/api/v1/studies/${encodeURIComponent(s.id)}/names?limit=8&q=${encodeURIComponent(q)}`).then(a => a.names.map(n => [n.name, n.sequences, capital(n.rank)])).catch(() => null);
    const suggest = genusBox(box, [], () => { clearTimeout(wait); drawSequences(); }, { unit: 'sequences', find: names, active: t => /^\p{L}[^\d]/u.test(t), none: 'No species found here has a name like that' });
    if (from.get('q')) suggest.set(from.get('q'));
    box.addEventListener('input', () => { clearTimeout(wait); wait = setTimeout(() => drawSequences(), 450); });
  }
  restore(Object.fromEntries(ask.map(([id, name]) => [name, $(id)])));
  if (can('columns') && Object.hasOwn(API_ORDER, (from.get('sort') || '').replace('-', ''))) sequences.order = from.get('sort');
  sequences.size = sizeFrom('size');
  $('qf').addEventListener('change', e => { if (e.target !== box) drawSequences(); });
  $('qf').addEventListener('submit', e => { e.preventDefault(); clearTimeout(wait); drawSequences(); });
  $('qx').onclick = () => { $('qf').reset(); if (box) { box.value = ''; box.dispatchEvent(new Event('input')); clearTimeout(wait); box.focus(); } drawSequences(); };
  $('t').tHead.onclick = e => { const k = e.target.closest('button')?.dataset.k; if (k) { sequences.order = turned(sequences.order, k, k === 'name' ? '' : '-'); drawSequences(); } };
  drawSequences(whole('page', 1));
}

/** Why the study's other samples are not searched, a line for each reason, if the edition knows. */
function why() {
  const w = s.not_searched;
  if (!w || w.waiting === w.samples && !s.samples_searched) return '';
  const others = w.copied_from.map(c => `${c.title ? `<a href="/studies/${encodeURIComponent(c.study)}" title="${E(c.title)}">${E(c.study)}</a>` : E(c.study)} (${F(c.samples)})`), are = n => n === 1 ? 'is' : 'are';
  const held = [w.negative && many(w.negative, 'negative control'), w.mock && many(w.mock, 'mock community', 'mock communities')].filter(Boolean).join(' and '), controls = w.negative + w.mock;
  const lines = [
    w.copies && [w.copies, `${w.copies === 1 ? 'was' : 'were'} also deposited under other studies. The same reads are searched there and counted once: ${folded(others, 4)}`],
    w.repeats && [w.repeats, `${w.repeats === 1 ? 'repeats' : 'repeat'} the reads of other samples in this study, which are counted once.`],
    controls && [controls, `${controls === 1 ? 'is a control, not a sample' : 'are controls, not samples'} of a place: ${held}.${s.controls?.length ? ' <a href="#controls">See its controls</a>' : ''}`],
    w.unclear && [w.unclear, `${are(w.unclear)} not clearly marked as a sample or a control.`],
    w.broken && [w.broken, `can’t be read, because ${w.broken === 1 ? 'its' : 'their'} files in the archive are missing, empty or incomplete.`],
    w.unread && [w.unread, `${w.unread === 1 ? 'was' : 'were'} read for genes or regions that DataMine can’t compare yet.`],
    w.waiting && [w.waiting, `${w.waiting === 1 ? 'has' : 'have'} not been collected yet.`],
  ].filter(Boolean);
  return `<div class="why-not" id="why"><h2>${s.samples_searched ? `Why the other ${w.samples === 1 ? 'sample is' : `${F(w.samples)} are`} not searched here` : 'Why its samples are not searched here'}</h2><ul>${lines.map(([n, t]) => `<li><b>${F(n)}</b> <span>${t}</span></li>`).join('')}</ul></div>`;
}

/** Whether the study read only genes that DataMine can't compare yet. */
const unread = () => s.loci && !['ITS', '18S', '28S'].some(l => s.loci[l]);

function draw() {
  regions = REGIONS.filter(g => s.searched.some(r => readsOf(r, g)));
  if (regions.every(g => LOCI.of(g) === 'ITS')) regions = ['ITS1', 'ITS2'];
  const n = s.samples_searched, unknown = '<small>Not stated</small>', list = (values, most = 6) => values?.length ? folded(values.map(E), most) : unknown;
  const reads = s.reads === null ? unknown : `${F(s.reads)}${s.reads_partial ? ' <small>or more</small>' : ''}`;
  document.title = `${s.title || s.id} | MycoMap DataMine`;
  ask = ASK();
  if (location.pathname.split('/').pop() !== s.id) history.replaceState(null, '', `/studies/${encodeURIComponent(s.id)}${location.search}${location.hash}`);
  $('top').innerHTML = `<div class="hero"><div class="in"><p class="kind"><a href="/studies">Studies</a> › ${E(s.id)}</p><h1>${E(s.title || s.id)}</h1>
<p class="by">${s.center ? `${E(s.center)}, released ` : 'Released '}${E(s.released)}. At ${ARCHIVE.name(s.id)}: <a href="${ARCHIVE.study(s.id)}">${E(s.id)}</a>${s.bioproject ? `, <a href="${ncbi('bioproject', s.bioproject)}">${E(s.bioproject)}</a>` : ''}</p>
<p class="state${n ? '' : ' no'}">${n ? `<b>${F(n)} of its ${many(s.samples, 'sample')} ${n === 1 ? 'has' : 'have'} been searched.</b> <a href="#sequences">See the sequences found</a>` : why() && !unread() ? '<b>None of its samples are searched under this study.</b>' : `<b>Not searched yet.</b> The study is in the catalog, but its sequences ${unread() ? 'are not searchable. DataMine compares only ITS, 18S and 28S so far, so it' : 'have not been collected. DataMine'} can’t say which fungi are in it.`}</p>${unread() ? '' : why()}
<dl class="about"><div><dt>Samples</dt><dd>${F(s.samples)}</dd></div>${controls()}<div><dt>Reads</dt><dd>${reads}</dd></div>${s.loci ? `<div><dt>Loci, with samples</dt><dd>${Object.entries(s.loci).sort((a, b) => b[1] - a[1]).map(([l, k]) => LOCI.chip(l, k)).join(' ') || '<small>Not settled</small>'}</dd></div>` : ''}${!s.loci || s.loci.ITS ? `<div><dt>ITS region</dt><dd>${E(s.region) || '<small>Not read</small>'}</dd></div>` : ''}<div><dt>Platform</dt><dd>${list(s.platforms)}</dd></div>
<div><dt>Status</dt><dd>${STATUS[s.status] || E(s.status)}</dd></div><div><dt>Where</dt><dd>${s.places.length ? folded(s.places.map(placeLink), 6) : unknown}</dd></div><div><dt>Sampled from</dt><dd>${list(s.sampled)}</dd></div><div><dt>Habitat</dt><dd>${list(s.habitats)}</dd></div>${s.hosts?.length ? `<div><dt>Host</dt><dd>${list(s.hosts)}</dd></div>` : ''}</dl>
<p class="note">Counts are for the study’s samples from the Americas, Oceania and Antarctica${s.negative_controls || s.mock_communities ? ', control samples included' : ''}. <a href="/studies#screen">How studies are screened</a></p></div></div>
<section id="papers" class="cream"><div class="in"><h2>Papers</h2>${s.papers.length ? `<div class="papers">${s.papers.map(paper).join('')}</div>` : `<p class="sub">${s.id.startsWith('NEON') ? 'NEON asks that its data products be cited. <a href="/methods#neon">The products and how to cite them</a>.' : n ? 'No paper found yet. What we know comes from the archive.' : 'This page shows papers only for studies that have been searched so far.'}</p>`}
${s.sample_places.map(p => `<p class="note">${E(p.where)}${p.covers === 'study' ? '. Describes the whole study' : ''}. <small>From ${s.papers.some(q => q.doi === p.source) ? 'the paper' : 'GlobalFungi'}, in our words.</small></p>`).join('')}</div></section>
${n ? sequencesSection() + samplesSection() : ''}${controlList()}`;
  if ($('allcontrols')) $('allcontrols').onclick = e => { $('controlled').innerHTML = s.controls.map(controlRow).join(''); e.target.remove(); };
  if (!n) return;
  startSequences();
  startSamples();
  if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
}

json(`/api/v1/studies/${encodeURIComponent(decodeURIComponent(location.pathname.split('/').pop()))}`).then(study => { s = study; draw(); }).catch(e => {
  const missing = e.code === 'not_found';
  $('top').innerHTML = `<div class="in wait"><h1 class="long">${missing ? 'No study with that accession' : 'This page did not load'}</h1><p>${missing ? 'The catalog holds public studies from the Americas, Oceania and Antarctica, and of people worldwide, that contain or are likely to contain fungal barcode genes.' : E(e.message)}</p><p><a href="/studies">Browse all studies</a></p></div>`;
});
}
