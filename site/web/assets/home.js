// The home page: a genus or sequence search beside a map, then what the catalog and the pilot hold.
{
const $ = id => document.getElementById(id), F = n => Number(n).toLocaleString('en-US');
const E = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const many = (n, one, more = `${one}s`) => `${F(n)} ${n === 1 ? one : more}`;
const short = id => `DM ${id.slice(0, 4)} ${id.slice(4, 8)} ${id.slice(8, 12)}`;
const styled = n => { const m = /^(.*?)( sp\. .*)$/.exec(n); return m ? `<i>${E(m[1])}</i>${E(m[2])}` : `<i>${E(n)}</i>`; };
const json = path => fetch(path).then(r => { if (!r.ok) throw new Error(path); return r.json(); });
const tally = list => [...list.reduce((m, v) => m.set(v, (m.get(v) || 0) + 1), new Map())].sort((a, b) => b[1] - a[1]);
const size = share => share >= .01 ? 17 : share >= .001 ? 12 : 8;
const press = (group, on) => { for (const b of group.children) b.setAttribute('aria-pressed', on(b)); };

let land = '', pilot, names, genus = '', all = false, example = 0;

// ---------------------------------------------------------------- the map and what it says

function clear() {
  genus = ''; $('wh').hidden = true; $('pl').value = ''; $('sp').innerHTML = ''; $('res').className = 'res';
}

const view = zoomMap($('map'));
async function showExample(i, asked) {
  const x = pilot.examples[example = i];
  clear();
  press($('ex'), b => b.dataset.i === String(i));
  const s = await json(`/api/v1/sequences/${x.id}`);
  if (genus || example !== i) return;
  const reads = s.region === 'ITS1' ? 4 : 5, checked = pilot.samples.filter(p => p[reads] > 0);
  $('map').innerHTML = land + checked.filter(p => p[0] !== null).map(p => `<circle class="no" cx="${p[0]}" cy="${p[1]}" r="3"/>`).join('')
    + s.samples.filter(r => r.map).map(r => `<circle class="yes" cx="${r.map[0]}" cy="${r.map[1]}" r="${size(r.share)}"/>`).join('');
  view.reset();
  $('scope').textContent = `Pilot: ${s.region} from ${F(checked.length)} samples in the USA, Canada and Mexico`;
  $('ct').innerHTML = `Example: <a href="/sequences/${s.id}">${short(s.id)}</a>`;
  const c = s.counts, one = c.studies === 1, places = new Set(s.samples.map(r => r.state || r.country).filter(Boolean)).size;
  const [group, held] = tally(s.samples.map(r => r.material_group || 'Not stated'))[0], near = s.nearest_vouchers[0];
  // A specimen with several reads counts once, as on the sequence's own page.
  const specimens = [...new Map(s.vouchers.filter(v => v.name_counted && !v.flags).map(v => [v.observation || v.id, v])).values()], [first] = tally(specimens.map(v => v.name));
  $('res').innerHTML = [
    [many(c.samples, 'sample'), places > 1 ? `in ${places} states, provinces or countries` : 'in 1 place'],
    [E(group), c.samples > 1 ? `${held} of its ${c.samples} samples` : 'its only sample'],
    [many(c.studies, 'study', 'studies'), one ? 'not yet replicated' : 'have this sequence', one],
    first ? [many(specimens.length, 'voucher'), `match${specimens.length === 1 ? 'es' : ''} exactly, ${F(first[1])} named ${styled(first[0])}`]
      : ['No voucher', near ? `matches. The nearest is ${near.identity}% similar` : 'is close', true],
  ].map(([b, note, soft]) => `<div><b${soft ? ' class="soft"' : ''}>${b}</b><span>${note}</span></div>`).join('');
  $('cap').textContent = `Found by exact match. Bigger dots are a larger share of a sample's reads, not more fungus. ${many(s.samples.filter(r => !r.map).length, 'sample')} with it ${s.samples.filter(r => !r.map).length === 1 ? 'has' : 'have'} no usable coordinates. Chimeras and known contaminants have not been checked yet. Hawaii is moved closer.`;
  if (asked) $('msg').innerHTML = `<b>Example loaded.</b> <a href="/sequences/${s.id}">Open its page</a>`;
}

function showGenus() {
  const [byName, found] = names.genera[genus], place = $('pl').value === '' ? null : Number($('pl').value), at = place === null ? 'North America' : names.places[place][0];
  const list = [], here = i => place === null || names.samples[i][2] === place;
  let specimens = 0;
  for (const n in byName) {
    let count = 0;
    for (let i = 0; i < byName[n].length; i += 2) if (place === null || byName[n][i] === place) count += byName[n][i + 1];
    if (count) { list.push([names.names[n], count]); specimens += count; }
  }
  list.sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  const sequences = found.map(([id, region, studies, samples]) => ({ id, region, studies, n: samples.filter(here).length })).filter(q => q.n);
  const dots = [...new Set(found.flatMap(q => q[3]))].filter(i => names.samples[i][0] !== null).sort((a, b) => here(a) - here(b));
  $('map').innerHTML = land + dots.map(i => `<circle class="yes${here(i) ? '' : ' far'}" cx="${names.samples[i][0]}" cy="${names.samples[i][1]}" r="8"/>`).join('');
  view.reset();
  press($('ex'), b => b.dataset.g === genus && at === 'Indiana');
  $('scope').textContent = `Map: ${genus} in the pilot's public samples`;
  $('ct').innerHTML = `<i>${E(genus)}</i> in ${E(at)}`; $('res').className = 'res g';
  $('res').innerHTML = `<div><b${list.length ? '' : ' class="soft"'}>${list.length ? many(list.length, 'species name') : 'No species names'}</b><span>${specimens ? `from ${many(specimens, 'voucher specimen')}` : 'on voucher specimens from here'}</span></div>
<div><b${sequences.length ? '' : ' class="soft"'}>${sequences.length ? many(sequences.length, 'sequence') : 'No sequences'}</b><span>${sequences.length ? 'in public samples, identical to a voucher of this genus' : 'in the pilot’s samples from here so far'}</span></div>`;
  const shown = all ? list : list.slice(0, 10);
  $('sp').innerHTML = (shown.length ? `<ul class="names">${shown.map(x => `<li><span>${styled(x[0])}</span><span>${F(x[1])}</span></li>`).join('')}</ul>` : '')
    + (list.length > 10 ? `<button type="button" class="link" id="ma">${all ? 'Show fewer' : `Show all ${F(list.length)} names`}</button>` : '')
    + (sequences.length ? `<p>Sequences: ${sequences.slice(0, 6).map(q => `<a href="/sequences/${q.id}">${short(q.id)}</a> (${q.region}, ${many(q.studies, 'study', 'studies')})`).join(', ')}${sequences.length > 6 ? ` and ${F(sequences.length - 6)} more` : ''}.</p>` : '');
  if ($('ma')) $('ma').onclick = () => { all = !all; showGenus(); };
  $('cap').textContent = `${place === null ? '' : `The pilot has ${many(names.samples.filter(s => s[2] === place).length, 'sample')} from ${at}. Pale dots are other places with this genus. `}Names are the ones on MycoMap specimens, temporary codes included. Specimens named only to genus are left out. One species can carry several sequences, so the sequence count is not a species count.`;
  $('msg').innerHTML = `<b>${list.length ? many(list.length, 'species name') : 'No species names'}</b> of <i>${E(genus)}</i> in ${E(at)}. <a href="#ct">See the result</a>`;
}

function pick(name, place) {
  if (!name) { if (genus) { $('msg').textContent = ''; showExample(0).catch(noExample); } return; }
  if (!names) return;
  genus = name; all = false; $('wh').hidden = false;
  if (place !== undefined) $('pl').value = place;
  showGenus();
}

// ---------------------------------------------------------------- the search box

let genera = [];
const box = genusBox($('q'), genera, g => pick(g), { unit: 'specimens', active: t => /^[\p{L}-]{2,40}$/u.test(t) && !(t.length > 5 && /^[ACGTUN]+$/i.test(t)) });

/** What is in the box: a genus, some other word, a DataMine ID or bases. */
function read() {
  const raw = $('q').value.trim();
  if (!raw) return {};
  const known = genera.find(x => x[0].toLowerCase() === raw.toLowerCase());
  if (known) return { genus: known[0] };
  if (/^[\p{L}-]{2,40}$/u.test(raw) && /[^ACGTUN]/i.test(raw)) return { word: raw };
  const id = raw.replace(/^DM/i, '').replace(/[\s_]/g, '').toLowerCase();
  if (/^DM/i.test(raw) || /^(?=.*\d)[0-9a-f]{12,64}$/.test(id)) return { id };
  const bases = raw.replace(/^>.*$/gm, '').replace(/[\s\d-]/g, '').toUpperCase();
  return { bases, raw, count: Math.max(1, (raw.match(/^>/gm) || []).length), bad: /[^ACGTURYSWKMBDHVN]/.test(bases) };
}
function hint() {
  const r = read();
  if (genus && $('q').value.trim() === genus) return;
  $('msg').textContent = r.id !== undefined ? 'DataMine ID' : r.bad ? 'That has letters that are not DNA bases.' : r.bases ? (r.count > 1 ? `${r.count} sequences, ${F(r.bases.length)} bases` : many(r.bases.length, 'base')) : '';
}
function search() {
  const r = read(), say = text => { $('msg').textContent = text; };
  if (r.genus) { box.set(r.genus); return pick(r.genus); }
  if (r.word) return say(names ? `No genus called ${r.word} here. Pick one from the list as you type.` : 'The genus list is still loading. Try again in a moment.');
  if (r.id !== undefined) return /^[0-9a-f]{12,64}$/.test(r.id) ? location.assign(`/sequences/${r.id}`) : say('A DataMine ID has at least 12 characters, 0 to 9 and a to f.');
  if (!r.bases) { $('q').focus(); return say('Type a genus or paste a sequence first.'); }
  if (r.bad) return hint();
  if (r.count === 1 && r.bases.length < 50) return say(`That is ${many(r.bases.length, 'base')}. A search needs at least 50.`);
  if (r.count > 100) return say(`That is ${F(r.count)} sequences. The limit is 100 at once.`);
  // Handed over in the browser, because 100 sequences don't fit in an address.
  try { sessionStorage.setItem('datamine-search', r.raw); } catch { return say('Your browser blocks the storage this needs. Paste it on the Search page instead.'); }
  location.assign('/search');
}
$('pl').onchange = () => { all = false; showGenus(); };
$('q').addEventListener('input', hint);
$('q').addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $('f').requestSubmit(); } });
$('f').addEventListener('submit', e => { e.preventDefault(); search(); });

// ---------------------------------------------------------------- the pilot

function histogram(region) {
  const bins = pilot.bins[region], total = bins.reduce((n, b) => n + b[2], 0), repeated = total - bins[0][2];
  const percent = n => (100 * n / total).toFixed(n / total >= .001 ? 1 : n / total >= .0001 ? 2 : 4);
  press($('rg'), b => b.dataset.r === region);
  $('hist').innerHTML = '<span class="h">Studies</span><span class="h">Share of sequences</span><span class="h">Sequences</span>' + bins.map(([from, to, n], i) =>
    `<span>${from === to ? from : to === null ? `${from} or more` : `${from} to ${to}`}</span><i${i ? '' : ' class="one"'} style="width:${62 * n / total}%${n / total < .01 ? ';visibility:hidden' : ''}" data-s="${percent(n)}%"></i><span>${F(n)}</span>`).join('');
  $('hn').textContent = `${F(repeated)} of ${F(total)} ${region} sequences, about 1 in ${Math.round(total / repeated)}, were seen in more than one study. From the pilot's ${F(pilot.runs)} ordinary samples, counted by exact match, with control samples left out.`;
}

// ---------------------------------------------------------------- the catalog

function country(facts, name) {
  press($('seg'), b => b.dataset.c === name);
  const list = facts.states.filter(s => s[0] === name), most = list[0][2];
  const row = s => `<div class="b"><span>${E(s[1])}</span><span>${F(s[2])}</span>${s[2] / most > .02 ? `<i style="width:${100 * s[2] / most}%"></i>` : ''}</div>`;
  $('hi').innerHTML = list.slice(0, 6).map(row).join('');
  $('lo').innerHTML = list.slice(-6).reverse().map(row).join('');
  $('pn').textContent = `These count samples in the catalog, most of them not processed yet. They don't show how evenly a place was sampled. Samples name ${list.length} ${name === 'Canada' ? 'provinces and territories' : 'states and districts'} so far.`;
}
/** One of the panels under the search: a total, and what it counts. */
const total = (name, n, what) => { $(`t-${name}`).innerHTML = `<b>${n}</b><span>${E(what)}</span>`; };
const rounded = n => n >= 1e9 ? `${(n / 1e9).toFixed(1)} billion` : n >= 1e6 ? `${(n / 1e6).toFixed(1)} million` : F(n);

function catalog(facts) {
  $('seg').innerHTML = ['USA', 'Canada', 'Mexico'].map(c => `<button type="button" class="pill" data-c="${c}">${c}</button>`).join('');
  for (const b of $('seg').children) b.onclick = () => country(facts, b.dataset.c);
  country(facts, 'USA');
  const { studies, samples, reads } = facts.regions.all;
  total('studies', F(studies), 'found and screened in North America');
  total('samples', F(samples), 'in those studies');
  total('reads', rounded(reads), 'in their public files, waiting to be processed');
  regions = facts.regions;
  $('ir').innerHTML = Object.entries({ all: 'All', ...USED }).map(([g, name]) => `<button type="button" class="pill" data-g="${g}">${name}</button>`).join('');
  $('ym').innerHTML = '<button type="button" class="pill" data-m="runs">Runs</button><button type="button" class="pill" data-m="share">Share of each year</button>';
  for (const b of $('ir').children) b.onclick = () => { region = b.dataset.g; usage(); };
  for (const b of $('ym').children) b.onclick = () => { asShare = b.dataset.m === 'share'; usage(); };
  usage();
}

// ---------------------------------------------------------------- the studies, by ITS region

const USED = { ITS1: 'ITS1', ITS2: 'ITS2', full: 'Full-length ITS' }, NAMED = { ...USED, unknown: 'Not determined' };
const FEW = 100; // A year with fewer runs than this is one or two studies, so its shares say nothing.
let regions, region = 'all', asShare = false;
const portion = (n, of) => n && n / of < .01 ? '<1%' : `${Math.round(100 * n / of)}%`;

function usage() {
  const now = regions[region], chosen = region === 'all' ? '' : NAMED[region];
  press($('ir'), b => b.dataset.g === region);
  press($('ym'), b => (b.dataset.m === 'share') === asShare);
  $('big').innerHTML = [[F(now.studies), 'studies'], [F(now.samples), 'samples'], [F(now.runs), 'runs ready for processing'], [rounded(now.reads), 'reads']].map(([n, what]) => `<li><b>${n}</b>${what}</li>`).join('');
  $('ut').innerHTML = Object.entries(NAMED).map(([g, name]) => {
    const r = regions[g];
    return `<tr${g === region ? ' class="on"' : ''}><td><i class="sw ${g}"></i>${name}</td><td class="r">${F(r.runs)}</td><td class="r">${portion(r.runs, regions.all.runs)}</td><td class="r">${F(r.samples)}</td><td class="r">${F(r.studies)}</td></tr>`;
  }).join('');

  const by = Object.fromEntries(Object.entries(regions).map(([g, r]) => [g, new Map(r.years)])), first = regions.all.years[0][0], last = regions.all.years.at(-1)[0];
  const years = Array.from({ length: last - first + 1 }, (_, i) => first + i), all = y => by.all.get(y) || 0, most = Math.max(...years.map(all));
  const runsIn = (g, y) => by[g].get(y) || 0;
  // The chosen region stands on the baseline, where years are easy to compare, and the others fade above it.
  const order = region === 'all' ? Object.keys(NAMED) : [region, 'rest'], count = (g, y) => g === 'rest' ? all(y) - runsIn(region, y) : runsIn(g, y);
  const label = y => { const n = region === 'all' ? all(y) : count(region, y); return !all(y) || (asShare && all(y) < FEW) ? '' : asShare ? (region === 'all' ? '' : portion(n, all(y))) : n && n < 500 ? '<1k' : `${Math.round(n / 1000)}k`; };
  $('yr').innerHTML = years.map(y => {
    const height = asShare ? (all(y) < FEW ? 0 : 88) : 88 * all(y) / most;
    return `<div data-y="${y}"><span>${label(y)}</span>${height ? `<div class="col" style="height:${height}%">${[...order].reverse().filter(g => count(g, y)).map(g => `<i class="${g}" style="flex-grow:${count(g, y)}"></i>`).join('')}</div>` : ''}</div>`;
  }).join('');
  $('yl').innerHTML = years.map(y => `<span>${y}</span>`).join('');
  $('yk').innerHTML = order.map(g => `<span><i class="sw ${g}"></i>${NAMED[g] || 'Other regions'}</span>`).join('');
  $('yr').setAttribute('aria-label', `${chosen || 'All'} runs by year of release, ${first} to ${last}. The numbers are in the table below.`);
  const hint = asShare ? `Years with fewer than ${FEW} runs are left blank.` : 'Point at a year for its numbers.';
  $('yt').textContent = hint;
  for (const c of $('yr').children) {
    const y = Number(c.dataset.y);
    c.onpointerenter = c.onclick = () => { $('yt').textContent = `${y}: ${all(y) ? `${many(all(y), 'run')}. ${Object.keys(NAMED).filter(g => runsIn(g, y)).map(g => `${NAMED[g]} ${F(runsIn(g, y))} (${portion(runsIn(g, y), all(y))})`).join(', ')}` : 'no runs'}`; };
    c.onpointerleave = () => { $('yt').textContent = hint; };
  }
  $('nh').innerHTML = `<tr><th>Year</th>${Object.values(NAMED).map(n => `<th class="r">${n}</th>`).join('')}<th class="r">All</th></tr>`;
  $('nb').innerHTML = years.filter(all).map(y => `<tr><td>${y}</td>${Object.keys(NAMED).map(g => `<td class="r">${F(runsIn(g, y))}</td>`).join('')}<td class="r">${F(all(y))}</td></tr>`).join('');

  $('lh').textContent = chosen ? `Largest studies with ${chosen.replace('Full', 'full')}` : 'Largest studies';
  $('all').textContent = `Browse ${chosen ? '' : 'all '}${F(now.studies)} studies`;
  $('all').href = chosen ? `/studies#region=${encodeURIComponent(region === 'full' ? 'ITS1-5.8S-ITS2' : region)}` : '/studies';
  $('tb').innerHTML = now.largest.map(s => `<tr><td><a href="https://www.ncbi.nlm.nih.gov/sra/?term=${encodeURIComponent(s.id)}">${E(s.title || s.id)}</a></td><td>${E(s.places.slice(0, 3).join(', '))}${s.places.length > 3 ? ` and ${s.places.length - 3} more` : ''}</td><td data-l="Region">${E((s.region || 'Not determined').replace('ITS1-5.8S-ITS2', 'Full-length'))}</td><td class="r" data-l="Released">${s.released}</td><td class="r" data-l="Samples">${F(s.samples)}</td></tr>`).join('');
}

// ---------------------------------------------------------------- loading

const noExample = () => { $('ct').textContent = 'The example did not load. Reload the page to try again.'; };
Promise.all([json('/data/land.json'), json('/data/pilot.json')]).then(async ([ground, p]) => {
  land = `<path class="land" d="${ground.paths.join('')}"/>`; pilot = p;
  $('ex').insertAdjacentHTML('beforeend', p.examples.map((x, i) => `<button type="button" class="pill" data-i="${i}">${E(x.label)}</button>`).join(''));
  for (const b of $('ex').querySelectorAll('[data-i]')) b.onclick = () => { box.set(''); showExample(Number(b.dataset.i), true).catch(noExample); };
  $('rg').innerHTML = ['ITS2', 'ITS1'].map(r => `<button type="button" class="pill" data-r="${r}">${r}</button>`).join('');
  for (const b of $('rg').children) b.onclick = () => histogram(b.dataset.r);
  histogram('ITS2');
  if (p.repeated) total('asvs', F(p.repeated.ITS1 + p.repeated.ITS2), `exact ITS1 or ITS2 sequences in 2 or more samples, from the first ${F(p.runs)} samples counted`);
  if (!genus) await showExample(0);
}).catch(noExample);
json('/data/facts.json').then(catalog).catch(() => { $('pn').textContent = 'The catalog figures did not load. Reload the page to try again.'; });
json('/data/names.json').then(n => {
  names = n;
  genera = Object.entries(n.genera).map(([g, [byName]]) => [g, Object.values(byName).flatMap(v => v.filter((_, i) => i % 2)).reduce((a, b) => a + b, 0)]);
  box.update(genera);
  $('pl').innerHTML += ['USA', 'Canada', 'Mexico'].map(c => `<optgroup label="${c}">${n.places.map((p, i) => [...p, i]).filter(p => p[1] === c).sort((a, b) => a[0].localeCompare(b[0])).map(p => `<option value="${p[2]}">${E(p[0])}</option>`).join('')}</optgroup>`).join('');
  const b = Object.assign(document.createElement('button'), { type: 'button', className: 'pill', innerHTML: '<i>Psathyrella</i> in Indiana' });
  b.dataset.g = 'Psathyrella';
  b.onclick = () => { box.set('Psathyrella'); pick('Psathyrella', n.places.findIndex(p => p[0] === 'Indiana')); };
  $('ex').prepend(b);
  if (document.activeElement === $('q')) $('q').dispatchEvent(new Event('input'));
}).catch(() => { $('msg').textContent = 'Genus search did not load. Reload the page to try again.'; });
}
