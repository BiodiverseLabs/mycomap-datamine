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

let land = '', pilot, names, genus = '', species = '', all = false, example = 0;

// ---------------------------------------------------------------- the map and what it says

/** Keeps the genus and place in the address, so that the view can be shared and survives a reload. */
function remember() {
  const place = $('pl').value === '' ? '' : names.places[$('pl').value][0], view = new URLSearchParams([['genus', genus], ['species', species], ['place', genus && place]].filter(x => x[1]));
  if (view.size || location.hash.includes('=')) history.replaceState(null, '', view.size ? `#${view}` : location.pathname);
}
function clear() {
  genus = species = ''; remember(); $('wh').hidden = true; $('pl').value = ''; $('sp').innerHTML = ''; $('res').className = 'res';
}

const view = zoomMap($('map'));
const SEE = '<button type="button" class="link" data-see>See the result</button>';
$('msg').addEventListener('click', e => { if (e.target.closest('[data-see]')) $('ct').scrollIntoView(); });
async function showExample(i, asked) {
  const x = pilot.examples[example = i];
  clear();
  press($('ex'), b => b.dataset.i === String(i));
  const at = `/api/v1/sequences/${x.id}`, [s, columns] = await Promise.all([json(at), json(`${at}/samples/columns`)]);
  s.samples = samplesOf(columns);
  if (genus || example !== i) return;
  const checked = pilot.checked[s.region];
  $('map').innerHTML = land + checked.spots.map(p => `<circle class="no" cx="${p[0]}" cy="${p[1]}" r="3"/>`).join('')
    + s.samples.filter(r => r.map).map(r => `<circle class="yes" cx="${r.map[0]}" cy="${r.map[1]}" r="${size(r.share)}"/>`).join('');
  view.reset();
  $('scope').textContent = `So far: ${s.region} from ${F(checked.samples)} samples`;
  $('ct').innerHTML = `Example: <a href="/sequences/${s.id}">${short(s.id)}</a>`;
  const c = s.counts, one = c.studies === 1, places = new Set(s.samples.map(r => r.state).filter(Boolean)).size;
  const [group, held] = tally(s.samples.map(r => r.material_group || 'Not stated'))[0], near = s.nearest_vouchers[0];
  // A specimen with several reads counts once, as on the sequence's own page.
  const specimens = [...new Map(s.vouchers.filter(v => v.name_counted && !v.flags).map(v => [v.specimen || v.observation || v.id, v])).values()], [first] = tally(specimens.map(v => v.name));
  const types = s.vouchers.filter(v => v.type && v.name && !v.flags), kinds = [...new Set(types.map(v => v.name))]; // the name of a type is a confirmed one
  $('res').innerHTML = [
    [many(c.samples, 'sample'), places ? `in ${many(places, 'state or province', 'states and provinces')}` : 'state or province not stated'],
    [E(group), c.samples > 1 ? `${F(held)} of its ${F(c.samples)} samples` : 'its only sample'],
    [many(c.studies, 'study', 'studies'), one ? 'not yet replicated' : `${c.institutions > 1 ? `from ${many(c.institutions, 'institution')} ` : ''}have this sequence`, one],
    first ? [many(specimens.length, 'specimen'), `match${specimens.length === 1 ? 'es' : ''} exactly, ${F(first[1])} named ${styled(first[0])}`]
      : types.length ? [many(types.length, 'type record'), `match${types.length === 1 ? 'es' : ''} exactly, ${kinds.length === 1 ? `named ${styled(kinds[0])}` : `under ${F(kinds.length)} names`}`]
      : ['No specimen', near ? `matches. The nearest is ${near.identity}% similar` : 'is close', true],
  ].map(([b, note, soft]) => `<div><b${soft ? ' class="soft"' : ''}>${b}</b><span>${note}</span></div>`).join('');
  $('cap').textContent = `Found by exact match. Bigger dots are a larger share of a sample's reads, not more fungus. ${many(s.samples.filter(r => !r.map).length, 'sample')} with it ${s.samples.filter(r => !r.map).length === 1 ? 'has' : 'have'} no usable coordinates. Its own page shows the checks for chimeras, errors and controls. Hawaii is moved closer.`;
  if (asked) $('msg').innerHTML = `<b>${short(s.id)}</b> is in ${many(c.samples, 'sample')} from ${many(c.studies, 'study', 'studies')}. ${SEE} · <a href="/sequences/${s.id}">Open its page</a>`;
}

async function showGenus() {
  const asking = genus, held = names.genera[asking];
  // Its sequences come when they are asked for: those of all genera together are large.
  try { held[1] ??= await json(`/data/names/${encodeURIComponent(asking)}`); } catch { if (genus === asking) $('msg').textContent = 'Its sequences did not load. Try again in a moment.'; return; }
  if (genus !== asking) return;
  const [byName, found] = held, place = $('pl').value === '' ? null : Number($('pl').value), at = place === null ? 'the Americas, Oceania and Antarctica' : names.places[place][0];
  const list = [], here = i => place === null || names.samples[i][2] === place;
  // Samples from the same spot are listed once, with how many there are.
  const searched = names.samples.reduce((n, s) => n + (s[2] === place ? s[3] ?? 1 : 0), 0);
  let specimens = 0;
  for (const n in byName) {
    let count = 0;
    for (let i = 0; i < byName[n].length; i += 2) if (place === null || byName[n][i] === place) count += byName[n][i + 1];
    if (count) { list.push([names.names[n], count]); specimens += count; }
  }
  list.sort((a, b) => (b[0] === species) - (a[0] === species) || b[1] - a[1] || a[0].localeCompare(b[0]));
  const asked = species && (list.find(x => x[0] === species)?.[1] || 0);
  const sequences = found.map(([id, region, studies, samples]) => ({ id, region, studies, n: samples.filter(here).length })).filter(q => q.n);
  const dots = [...new Set(found.flatMap(q => q[3]))].filter(i => names.samples[i][0] !== null).sort((a, b) => here(a) - here(b));
  $('map').innerHTML = land + dots.map(i => `<circle class="yes${here(i) ? '' : ' far'}" cx="${names.samples[i][0]}" cy="${names.samples[i][1]}" r="8"/>`).join('');
  view.reset();
  press($('ex'), b => b.dataset.g === genus && at === 'Indiana');
  $('scope').textContent = `Map: ${genus} in the public samples searched so far`;
  $('ct').innerHTML = `<i>${E(genus)}</i> in ${E(at)}`; $('res').className = 'res g';
  $('res').innerHTML = `<div><b${list.length ? '' : ' class="soft"'}>${list.length ? many(list.length, 'species name') : 'No species names'}</b><span>${specimens ? `from ${many(specimens, 'specimen')}` : 'on specimens from here'}</span></div>
<div><b${sequences.length ? '' : ' class="soft"'}>${sequences.length ? many(sequences.length, 'sequence') : 'No sequences'}</b><span>${sequences.length ? 'in public samples, identical to a specimen of this genus' : 'in the samples searched here so far'}</span></div>`;
  const shown = all ? list : list.slice(0, 10);
  $('sp').innerHTML = (shown.length ? `<ul class="names">${shown.map(x => `<li${x[0] === species ? ' class="on"' : ''}><span>${styled(x[0])}</span><span>${F(x[1])}</span></li>`).join('')}</ul>` : '')
    + (list.length > 10 ? `<button type="button" class="link" id="ma">${all ? 'Show fewer' : `Show all ${F(list.length)} names`}</button>` : '')
    + (sequences.length ? `<p>Sequences: ${sequences.slice(0, 6).map(q => `<a href="/sequences/${q.id}">${short(q.id)}</a> (${q.region}, ${many(q.studies, 'study', 'studies')})`).join(', ')}${sequences.length > 6 ? ` and ${F(sequences.length - 6)} more` : ''}.</p>` : '');
  if ($('ma')) $('ma').onclick = () => { all = !all; showGenus(); };
  $('cap').textContent = `${place === null ? '' : `${many(searched, 'sample')} from ${at} ${searched === 1 ? 'has' : 'have'} been searched. Pale dots are other places with this genus. `}Names are the ones on MycoMap specimens, temporary codes included. Specimens named only to genus are left out. One species can carry several sequences, so the sequence count is not a species count.`;
  $('msg').innerHTML = `${species ? `<b>${asked ? many(asked, 'specimen') : 'No specimens'}</b> named ${styled(species)} in ${E(at)}. DataMine shows the whole genus: ` : ''}<b>${list.length ? many(list.length, 'species name') : 'no species names'}</b>${species ? '' : ` of <i>${E(genus)}</i> in ${E(at)}`}${sequences.length ? ` and ${many(sequences.length, 'sequence')}` : ''}. ${SEE}`;
  remember();
}

function pick(name, place, one = '') {
  if (!name) { if (genus) { $('msg').textContent = ''; showExample(0).catch(noExample); } return; }
  if (!names) return;
  genus = name; species = one; all = false; $('wh').hidden = false;
  if (place !== undefined) $('pl').value = place;
  showGenus();
}

// ---------------------------------------------------------------- the search box

let genera = [];
const box = genusBox($('q'), genera, g => pick(g), { unit: 'specimens', none: t => placeOf(t) ? `Press Enter to see ${placeOf(t)} in Places` : 'No genus with that name here', active: t => WORD.test(t) && !(t.length > 5 && /^[ACGTUN]+$/i.test(t)) });

const fold = t => t.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
/** The state, province or country that a text names, as DataMine writes it. */
const REST = 'Aguascalientes,Baja California Sur,Campeche,Coahuila,Durango,Guanajuato,Guerrero,Nayarit,Northwest Territories,Nuevo León,Nunavut,Quintana Roo,Sinaloa,Tabasco,Tamaulipas,Zacatecas,Barbados,British Virgin Islands,Curacao,Dominica,El Salvador,Greenland,Guatemala,Jan Mayen,Montserrat,Nicaragua,Falkland Islands,French Guiana,Guyana,Paraguay,Suriname,Uruguay,Venezuela,Vanuatu,Kiribati,Tuvalu,South Georgia,French Southern and Antarctic Lands'.split(','); // no specimen or pilot sample yet, so not in names.json
const placeOf = text => ['USA', 'Canada', 'Mexico', ...REST, ...(names?.places.map(p => p[0]) || [])].find(p => fold(p) === fold(text.trim()));
const WORD = /^[\p{L}-]{2,40}$/u;

/** What is in the box: a genus or species, a place, a number, some other words, or bases. */
function read() {
  const raw = $('q').value.trim();
  if (!raw) return {};
  const known = genera.find(x => x[0].toLowerCase() === raw.toLowerCase());
  if (known) return { genus: known[0] };
  if (placeOf(raw)) return { place: placeOf(raw) };
  const [first, ...rest] = raw.length < 100 && !raw.includes('\n') ? raw.split(/\s+/) : [''], of = rest.length && genera.find(x => x[0].toLowerCase() === first.toLowerCase());
  if (of) {
    const typed = [of[0], ...rest].join(' ');
    return { genus: of[0], species: names.names.find(n => n.toLowerCase() === typed.toLowerCase()) || typed };
  }
  if (/^([SED]RP\d+|PRJ[A-Z]{2}\d+|CNP\d+)$/i.test(raw)) return { study: raw.toUpperCase() };
  if (/^NEON-DP\d\.\d{5}\.\d{3}$/i.test(raw)) return { study: raw.toUpperCase() };
  if (/^(CSIRO-79765|AADC-(3713|5664)|BPA-AUSTRALIAN-MICROBIOME)$/i.test(raw)) return { study: raw.toUpperCase() };
  if (/^(dryad|zenodo|figshare|wyoming|qiita|landcare)\.[\w-]+$/i.test(raw)) return { study: /^wyoming/i.test(raw) ? raw.replace(/^wyoming/i, 'wyoming') : raw.toLowerCase() };
  if (/^([SED]R[RSX]\d+|SAM[A-Z]+\d+|(NEON|DRYAD|ZENODO|FIGSHARE|WYO|QIITA|LANDCARE|CSIRO\d+|AADC\d+|BPA)_[\w.-]+)$/i.test(raw)) return { file: raw };
  if (/^(MM ?\d+|(?!DM)[A-Z]{1,2}_?\d{5,8}(\.\d+)?)$/i.test(raw)) return { record: raw.replace(' ', '').replace(/\.\d+$/, '').toUpperCase() };
  // Words, unless every letter could be a base.
  if (first && [first, ...rest].every(w => /^[\p{L}.'’-]+$/u.test(w)) && /[^ACGTUN\s]/i.test(raw) && (rest.length || WORD.test(raw)) && !(raw.length > 40 && /^[ACGTURYSWKMBDHVN\s-]+$/i.test(raw))) return { word: raw };
  const id = raw.replace(/^DM/i, '').replace(/[\s_]/g, '').toLowerCase();
  if (/^DM/i.test(raw) || /^(?=.*\d)[0-9a-f]{12,64}$/.test(id)) return { id };
  const bases = raw.replace(/^>.*$/gm, '').replace(/[\s\d-]/g, '').toUpperCase();
  return { bases, raw, count: Math.max(1, (raw.match(/^>/gm) || []).length), bad: /[^ACGTURYSWKMBDHVN]/.test(bases) };
}
function hint() {
  const r = read();
  if (genus && $('q').value.trim() === genus) return;
  const unfinished = !r.bad && r.count === 1 && r.bases?.length < 15; // may still become a name
  $('msg').textContent = unfinished ? '' : r.id !== undefined ? 'DataMine ID' : r.study ? 'Study accession' : r.record ? 'Specimen record' : r.place ? `${r.place}, a place` : r.bad ? 'That has letters that are not DNA bases.' : r.bases ? (r.count > 1 ? `${r.count} sequences, ${F(r.bases.length)} bases` : many(r.bases.length, 'base')) : '';
}
/** Shows which sequences a specimen's record holds, or opens its page when it holds one. */
async function record(id) {
  $('msg').textContent = 'Looking it up…';
  const response = await fetch(`/api/v1/vouchers/${encodeURIComponent(id)}/matches`).catch(() => null), r = await response?.json().catch(() => null);
  if ($('q').value.trim().replace(' ', '').replace(/\.\d+$/, '').toUpperCase() !== id) return;
  if (!response?.ok) { $('msg').textContent = response?.status === 404 ? `No specimen record here has the number ${id}. DataMine holds MycoMap's sequenced specimens and GenBank type records.` : 'It could not be looked up. Try again in a moment.'; return; }
  if (r.sequences.length === 1) return location.assign(`/sequences/${r.sequences[0].id}?region=${r.sequences[0].region}`);
  $('msg').innerHTML = `<b>${E(id)}</b>${r.name ? `, ${styled(r.name)}` : ''}${r.sequences.length ? `<br>${r.sequences.map(q => `${E(q.region)}: <a href="/sequences/${E(q.id)}?region=${E(q.region)}">${short(q.id)}</a>, ${q.samples ? `in ${many(q.samples, 'public sample')}` : 'not found in public samples yet'}`).join('<br>')}` : ' has no ITS1 or ITS2 that can be compared.'}`;
}
function search() {
  const r = read(), say = text => { $('msg').textContent = text; };
  if (r.genus) { box.set(r.species || r.genus); return pick(r.genus, undefined, r.species); }
  if (r.place) return location.assign(['USA', 'Canada', 'Mexico'].includes(r.place) ? `/studies#${new URLSearchParams({ place: r.place })}` : `/places#${new URLSearchParams({ state: r.place })}`);
  if (r.study) return location.assign(`/studies/${r.study}`);
  if (r.file) return say('That is one sample or sequencing file. Search for its study instead, such as SRP223765 or PRJNA575004.');
  if (r.record) return record(r.record);
  if (r.word) return say(names ? `No genus or place called ${r.word} here. Check the spelling, or pick a genus from the list as you type.` : 'The list of names is still loading. Try again in a moment.');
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
$('q').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && (e.ctrlKey || e.metaKey || ($('q').value.trim() && read().bases === undefined))) { e.preventDefault(); $('f').requestSubmit(); } });
$('f').addEventListener('submit', e => { e.preventDefault(); search(); });

// ---------------------------------------------------------------- the samples searched so far

function histogram(region) {
  const bins = pilot.bins[region], total = bins.reduce((n, b) => n + b[2], 0), repeated = total - bins[0][2];
  const kept = pilot.unflagged?.[region]; // the same without likely one-base errors, where the edition says which those are
  const percent = n => (100 * n / total).toFixed(n / total >= .001 ? 1 : n / total >= .0001 ? 2 : 4);
  press($('rg'), b => b.dataset.r === region);
  press($('lg'), b => b.dataset.l === LOCI.of(region));
  for (const b of $('rg').children) b.hidden = LOCI.of(b.dataset.r) !== LOCI.of(region);
  $('hist').classList.toggle('both', !!kept);
  $('hist').innerHTML = `<span class="h">Studies</span><span class="h">Share of sequences</span><span class="h">Sequences</span>${kept ? '<span class="h">Without likely errors</span>' : ''}` + bins.map(([from, to, n], i) =>
    `<span>${from === to ? from : to === null ? `${from} or more` : `${from} to ${to}`}</span><i${i ? '' : ' class="one"'} style="width:${62 * n / total}%${n / total < .01 ? ';visibility:hidden' : ''}" data-s="${percent(n)}%"></i><span>${F(n)}</span>${kept ? `<span>${F(kept[i][2])}</span>` : ''}`).join('');
  $('hn').textContent = `${F(repeated)} of ${F(total)} ${LOCI.region(region)} sequences, about 1 in ${Math.round(total / repeated)}, were observed in more than one study. ${kept ? `Without likely one-base machine errors, ${F(kept.slice(1).reduce((n, b) => n + b[2], 0))} were. A likely error has another sequence one base away with at least 200 times its reads, and some are real close relatives. ` : ''}${LOCI.of(region) === 'ITS' ? '' : 'Those of animals, plants and protists are among them. '}From the ${F(LOCI.of(region) === 'ITS' ? pilot.its?.samples ?? pilot.runs : pilot.checked[region].samples)} ordinary samples ${LOCI.of(region) === 'ITS' ? 'searched' : 'that read it'}, counted by exact match, with control samples left out. ${kept ? 'Other errors repeat too' : 'Some are errors that repeat'}, so seen again does not mean real.`;
}

/** Every region of the edition in one table, those inside another right below it. */
function sideBySide({ bins, repeated, complete, fungal, checked }) {
  const all = r => bins[r].reduce((n, b) => n + b[2], 0), cell = (n, l) => `<td class="r" data-l="${l}">${n}</td>`;
  $('rt').innerHTML = Object.keys(bins).map(r => `<tr><td class="t ${LOCI.color(LOCI.of(r))}"><i class="sw" style="background:var(--locus)"></i>${LOCI.region(r)}</td>${cell(F(checked[r].samples), 'Samples that read it')}${cell(brief(all(r)), 'Distinct sequences')}${
    cell(brief((complete || repeated)[r]), 'In 2 or more samples')}${cell(fungal?.[r] ? `${Math.round(100 * fungal[r].fungal / (complete[r] || 1))}%` : LOCI.of(r) === 'ITS' ? '–' : 'not marked', 'Likely fungal')}${cell(brief(all(r) - bins[r][0][2]), 'In 2 or more studies')}</tr>`).join('');
  $('rn').textContent = `Complete sequences, errors included. The last third of 18S V5 is part of V5, and the region for anaerobic gut fungi lies inside 28S D2, so neither is added to a total.${fungal ? ` Likely fungal: the share of those in 2 or more samples that are nearest to a named fungus.${fungal.ITS2 ? '' : ' ITS isn’t marked. In a test, 1.5% of ITS1 and 3% of ITS2 reads were not fungal, and far more in some plant samples.'}` : ''}`;
}

// ---------------------------------------------------------------- the catalog

/** Samples from people in the rest of the world are in all totals, but not in the lists of places nor on the maps. */
const peopleElsewhere = ({ human_elsewhere: h }) => h ? ` Not listed here: ${many(h.samples, 'sample')} from people in ${many(h.countries, 'other country', 'other countries')}${h.no_place ? `, ${F(h.no_place)} of them with no place stated` : ''}.` : '';
const OTHERS = 'Other countries and territories';
function country(facts, name) {
  press($('seg'), b => b.dataset.c === name);
  const others = name === OTHERS, list = others ? facts.countries.map(c => [name, ...c]) : facts.states.filter(s => s[0] === name), most = list[0][2];
  const row = s => `<div class="b"><span>${E(s[1])}</span><span>${F(s[2])}</span>${s[2] / most > .02 ? `<i style="width:${100 * s[2] / most}%"></i>` : ''}</div>`;
  $('hi').innerHTML = list.slice(0, 6).map(row).join('');
  $('lo').innerHTML = list.slice(-6).reverse().map(row).join('');
  $('pn').textContent = `These count samples in the catalog, nearly all of them searched here. They don't show how evenly a place was sampled. ${others ? `The samples come from ${list.length} other countries and territories, from Greenland to Antarctica.` : `Samples name ${list.length} ${name === 'Canada' ? 'provinces and territories' : 'states and districts'} so far.`}${peopleElsewhere(facts)}`;
}
/** One of the panels under the search: a total, and what it counts, for all loci together. */
const total = (name, n, what) => { $(`t-${name}`).innerHTML = `<b>${n}</b><span>${E(what)}</span>`; };
/** Three figures: 17.2M, 236M, 2.15B. */
const brief = n => { for (const [size, letter] of [[1e9, 'B'], [1e6, 'M'], [1e3, 'k']]) if (n >= size * .9995) return `${Number((n / size).toPrecision(3))}${letter}`; return String(n); };
// ---------------------------------------------------------------- where the data comes from

/** Each source of public reads: its name, and what it is. One that isn't here goes by its key. */
const SOURCES = { SRA: ['Sequence Read Archive', 'NCBI, ENA and DDBJ, which share their records'], NEON: ['NEON', 'National Ecological Observatory Network, USA'], GSA: ['Genome Sequence Archive', 'National Genomics Data Center, China'],
  Dryad: ['Dryad', 'Research data published with papers'], Zenodo: ['Zenodo', 'Open research repository run by CERN'], figshare: ['figshare', 'Open research repository'], Qiita: ['Qiita', 'Microbiome studies, University of California San Diego'], 'University of Wyoming': ['University of Wyoming', 'The university’s own data repository'],
  'Australian Microbiome': ['Australian Microbiome', 'Bioplatforms Australia’s data portal, soils the archives lack'], 'Landcare Research': ['Landcare Research', 'DataStore of New Zealand’s Manaaki Whenua'], CSIRO: ['CSIRO', 'Data Access Portal, Australia'],
  'Australian Antarctic Data Centre': ['Australian Antarctic Data Centre', 'Soils of Antarctica and the Arctic'], 'China National GeneBank': ['China National GeneBank', 'Nucleotide Sequence Archive, Shenzhen'] };
/** What each source brought, as a row of the table, and all of it. `sources` counts the exact sequences of each, as their box does. */
function bySource(facts, { complete, fungal, sources }) {
  if (!facts.sources) return;
  const counted = r => /^ITS/.test(r) || (fungal?.[r] && !LOCI.inside[r]);
  const sum = of => Object.keys(of).filter(counted).reduce((n, r) => n + of[r], 0);
  const all = complete && sum(Object.fromEntries(Object.entries(complete).map(([r, n]) => [r, fungal?.[r]?.fungal ?? n])));
  const asv = s => sources ? sum(sources[s] || {}) : facts.sources.length === 1 ? all : null; // an edition made before 2026-12-25 doesn't count them by source
  const row = (name, about, x, n) => `<tr><td>${E(name)}${about ? `<br><span class="small">${E(about)}</span>` : ''}</td>${[['Studies', F(x.studies)], ['Samples', F(x.samples)], ['Raw data', terabytes(x.raw_bytes)], ['Reads', rounded(x.reads)], ['Exact sequences', n == null ? 'Not counted' : brief(n)]].map(([l, v]) => `<td class="r" data-l="${l}">${v}</td>`).join('')}</tr>`;
  const { studies, samples, reads } = facts.loci?.all || facts.regions.all;
  $('st').innerHTML = facts.sources.map(s => row(...(SOURCES[s.source] || [s.source, '']), s, asv(s.source))).join('') + (facts.sources.length > 1 ? row('All sources', '', { studies, samples, reads, raw_bytes: facts.raw_bytes }, all) : '');
  $('sn').textContent = `Raw data is the size of the original files. It and the reads include control samples, which are not counted as samples. Exact sequences are counted here if they are in two or more samples, as read and without error correction${fungal?.ITS2 ? ', and only if likely fungal' : fungal ? ', those of 18S and 28S only if likely fungal' : ''}.${facts.sources.length > 1 ? ' One found in several sources counts under each, and once in the total. Data held by two archives is listed under one of them.' : ''}`;
  $('sources').hidden = false;
}

/** Complete sequences: those in two or more samples, and all of them. An edition made before 2026-12-24 counts only those in two or more, cut-short ones too.
 *  Those of 18S and 28S join the number in two or more samples when they are marked as likely fungal, and the number of all as they are: what was seen once has no mark. A region inside another is not added. */
function asvs({ complete, repeated, bins, fungal }) {
  const sum = (x, regions) => regions.reduce((n, r) => n + x[r], 0), ITS = ['ITS1', 'ITS2'], all = Object.fromEntries(Object.entries(bins).map(([r, list]) => [r, list.reduce((n, b) => n + b[2], 0)]));
  const one = (n, what, which) => `<div><b title="${F(n)} ${which}">${brief(n)}</b><span title="${F(n)} ${which}">${what}</span></div>`;
  const which = 'complete ITS1 or ITS2 sequences', others = fungal ? Object.keys(fungal).filter(r => !LOCI.inside[r]) : [];
  const ofIts = complete && sum(Object.fromEntries(ITS.map(r => [r, fungal?.[r]?.fungal ?? complete[r]])), ITS);
  const likely = l => others.filter(r => LOCI.of(r) === l).reduce((n, r) => n + fungal[r].fungal, 0);
  // The larger number leads. An edition without the counts of complete sequences knows only the other.
  const seen = Object.keys(all).filter(r => !LOCI.inside[r]);
  $('t-asvs').innerHTML = `<div class="two">${complete ? one(sum(all, seen), 'in all, seen once or more', fungal ? 'complete sequences of ITS, 18S and 28S. They include animals, plants and other life, because one seen once isn’t checked for being fungal' : which) : ''}${
    fungal ? one(ofIts + likely('18S') + likely('28S'), 'in two or more samples', `complete sequences, ${fungal.ITS2 ? 'only those that are likely fungal' : 'those of 18S and 28S only if likely fungal'}. Not species`)
      : one(sum(complete || repeated, ITS), 'in two or more samples', complete ? which : 'ITS1 or ITS2 sequences')}</div>`;
}
const rounded = n => n >= 1e9 ? `${(n / 1e9).toFixed(1)} billion` : n >= 1e6 ? `${(n / 1e6).toFixed(1)} million` : F(n);
const terabytes = n => n >= 1e11 ? `${(n / 1e12).toFixed(1)} TB` : `${(n / 1e9).toFixed(1)} GB`;

/** What NEON is and what it holds, under the largest studies, because it is by far the largest of them. An edition made before 2026-12-27 doesn't say. */
function aboutNeon({ neon, sources, loci, regions }) {
  const all = sources?.find(s => s.source === 'NEON');
  if (!neon || !all) return;
  const total = loci?.all || regions.all, list = o => Object.entries(o).map(([what, n]) => `${F(n)} ${what}`).join(', ');
  const NAMES = { 'NEON-DP1.10108.001': 'Soil', 'NEON-DP1.20280.001': 'Stream beds', 'NEON-DP1.20282.001': 'Water of lakes, rivers and streams' };
  const facts = s => [['Samples', `${F(s.samples)} from ${many(s.sites, 'site')}`], s.plots && ['Plots', `${F(s.plots)}, ${s.plots_per_site[0] === s.plots_per_site[1] ? '' : `${s.plots_per_site[0]} to `}${s.plots_per_site[1]} at each site`],
    s.layers && ['Soil layer', list(s.layers)], s.surfaces && ['Taken from', list(s.surfaces)], s.from && ['Collected', `${s.from === s.to ? s.from : `${s.from} to ${s.to}`}, ${portion(s.winter, s.samples)} in winter`]].filter(Boolean);
  $('neon').innerHTML = `<h4>What is NEON?</h4><p>The National Ecological Observatory Network returns to the same places across the United States year after year and samples them all by the same protocols. DataMine holds its fungal ITS1 samples from ${many(neon.sites, 'site')}: ${portion(all.samples, total.samples)} of all samples here and ${portion(all.reads, total.reads)} of all reads, so expect to see it often in results.</p>
<div class="kinds">${neon.studies.map(s => `<div><h5><a href="/studies/${encodeURIComponent(s.id)}">${E(NAMES[s.id] || s.id)}</a></h5><dl>${facts(s).map(([k, v]) => `<div><dt>${k}</dt><dd>${E(v)}</dd></div>`).join('')}</dl></div>`).join('')}</div>
<p class="small">Winter is December to February. Control samples are left out here. When DataMine counts how many studies found a sequence, each NEON site counts as one study, although all sites share their protocols. <a href="/methods#neon">How DataMine uses NEON</a></p>`;
  // Only an edition that holds the numbers of the page about NEON gets a link to it.
  fetch('/api/v1/neon?limit=0').then(r => { if (r.ok) $('neon').querySelector('p').insertAdjacentHTML('afterend', '<p class="explore"><a class="btn" href="/neon">Explore NEON</a></p>'); }).catch(() => {});
}

function catalog(facts) {
  aboutNeon(facts);
  $('seg').innerHTML = ['USA', 'Canada', 'Mexico', ...(facts.countries?.length ? [OTHERS] : [])].map(c => `<button type="button" class="pill" data-c="${c}">${c}</button>`).join('');
  for (const b of $('seg').children) b.onclick = () => country(facts, b.dataset.c);
  country(facts, 'USA');
  const { loci } = facts, { studies, samples, reads } = loci?.all || facts.regions.all;
  total('studies', F(studies), `found and screened in the Americas, Oceania and Antarctica${facts.human_elsewhere ? ', and of people worldwide' : ''}`);
  total('samples', F(samples), 'in those studies');
  // An edition made before 2026-12-25 doesn't say how large the files are.
  if (facts.raw_bytes) {
    total('raw', terabytes(facts.raw_bytes), 'represented by the original files');
    $('t-raw').title = 'The size of the original files in the public archives. Data deposited twice counts once. Reads and raw data include those of control samples, which are not counted as samples.';
    $('raw').hidden = false;
    $('totals').classList.add('six');
  }
  total('reads', rounded(reads), 'in those files');
  regions = facts.regions;
  if (loci) {
    Object.assign(regions, { all: loci.all, S18: loci.each['18S'], S28: loci.each['28S'], other: loci.other });
    Object.assign(USED, { S18: '18S', S28: '28S', other: 'Other loci' });
    NAMED = { ...USED, unknown: 'ITS, region not determined' };
    $('lead').textContent = 'DataMine gathers fungal sequences from public sequencing studies: ITS and the ribosomal genes 18S and 28S. It shows where each one was found, what it was found in, how many studies have it, and its closest specimen.';
    $('q').placeholder = 'Paste an ITS, 18S or 28S sequence, or type a genus, species, state, study accession, DataMine ID or MycoMap number';
    $('how').textContent = 'For sequences: 50 bases or more, up to 100 at once as FASTA. DataMine works out which gene and region each one is. Results show exact and near matches.';
    $('starts').textContent = 'DataMine holds ITS, 18S and 28S.';
    $('markers').lastChild.textContent = 'Protein genes such as EF1 and RPB2, to separate close species and place deep branches. Their studies are in the catalog already.';
  }
  $('ir').innerHTML = Object.entries({ all: 'All', ...USED }).map(([g, name]) => `<button type="button" class="pill" data-g="${g}">${name}</button>`).join('');
  $('ym').innerHTML = '<button type="button" class="pill" data-m="samples">Samples</button><button type="button" class="pill" data-m="share">Share of each year</button>';
  for (const b of $('ir').children) b.onclick = () => { region = b.dataset.g; usage(); };
  for (const b of $('ym').children) b.onclick = () => { asShare = b.dataset.m === 'share'; usage(); };
  usage();
}

// ---------------------------------------------------------------- the studies, by ITS region

const USED = { ITS1: 'ITS1', ITS2: 'ITS2', full: 'Full-length ITS' };
let NAMED = { ...USED, unknown: 'Not determined' };
const FEW = 100; // A year with fewer samples than this is one or two studies, so its shares say nothing.
let regions, region = 'all', asShare = false;
const portion = (n, of) => n && n / of < .01 ? '<1%' : `${Math.round(100 * n / of)}%`;

function usage() {
  const now = regions[region], chosen = region === 'all' ? '' : NAMED[region];
  press($('ir'), b => b.dataset.g === region);
  press($('ym'), b => (b.dataset.m === 'share') === asShare);
  $('big').innerHTML = [[F(now.studies), 'studies'], [F(now.samples), 'samples ready for processing'], [rounded(now.reads), 'reads']].map(([n, what]) => `<li><b>${n}</b>${what}</li>`).join('');
  $('ut').innerHTML = Object.entries(NAMED).map(([g, name]) => {
    const r = regions[g];
    return `<tr${g === region ? ' class="on"' : ''}><td><i class="sw ${g}"></i>${name}</td><td class="r">${F(r.samples)}</td><td class="r">${portion(r.samples, regions.all.samples)}</td><td class="r">${F(r.studies)}</td></tr>`;
  }).join('');

  const by = Object.fromEntries(Object.entries(regions).map(([g, r]) => [g, new Map(r.years)])), first = regions.all.years[0][0], last = regions.all.years.at(-1)[0];
  const years = Array.from({ length: last - first + 1 }, (_, i) => first + i), all = y => by.all.get(y) || 0, most = Math.max(...years.map(all));
  const samplesIn = (g, y) => by[g].get(y) || 0;
  // The chosen region stands on the baseline, where years are easy to compare, and the others fade above it.
  const order = region === 'all' ? Object.keys(NAMED) : [region, 'rest'], count = (g, y) => g === 'rest' ? all(y) - samplesIn(region, y) : samplesIn(g, y);
  const label = y => { const n = region === 'all' ? all(y) : count(region, y); return !all(y) || (asShare && all(y) < FEW) ? '' : asShare ? (region === 'all' ? '' : portion(n, all(y))) : n && n < 500 ? '<1k' : `${Math.round(n / 1000)}k`; };
  $('yr').innerHTML = years.map(y => {
    const height = asShare ? (all(y) < FEW ? 0 : 88) : 88 * all(y) / most;
    return `<div data-y="${y}"><span>${label(y)}</span>${height ? `<div class="col" style="height:${height}%">${[...order].reverse().filter(g => count(g, y)).map(g => `<i class="${g}" style="flex-grow:${count(g, y)}"></i>`).join('')}</div>` : ''}</div>`;
  }).join('');
  $('yl').innerHTML = years.map(y => `<span>${y}</span>`).join('');
  $('yk').innerHTML = order.map(g => `<span><i class="sw ${g}"></i>${NAMED[g] || 'Other regions'}</span>`).join('');
  $('yr').setAttribute('aria-label', `${chosen || 'All'} samples by year of release, ${first} to ${last}. The numbers are in the table below.`);
  const hint = asShare ? `Years with fewer than ${FEW} samples are left blank.` : 'Point at a year for its numbers.';
  $('yt').textContent = hint;
  for (const c of $('yr').children) {
    const y = Number(c.dataset.y);
    c.onpointerenter = c.onclick = () => { $('yt').textContent = `${y}: ${all(y) ? `${many(all(y), 'sample')}. ${Object.keys(NAMED).filter(g => samplesIn(g, y)).map(g => `${NAMED[g]} ${F(samplesIn(g, y))} (${portion(samplesIn(g, y), all(y))})`).join(', ')}` : 'no samples'}`; };
    c.onpointerleave = () => { $('yt').textContent = hint; };
  }
  $('nh').innerHTML = `<tr><th>Year</th>${Object.values(NAMED).map(n => `<th class="r">${n}</th>`).join('')}<th class="r">All</th></tr>`;
  $('nb').innerHTML = years.filter(all).map(y => `<tr><td>${y}</td>${Object.keys(NAMED).map(g => `<td class="r">${F(samplesIn(g, y))}</td>`).join('')}<td class="r">${F(all(y))}</td></tr>`).join('');

  $('lh').textContent = chosen ? `Largest studies with ${chosen.replace('Full', 'full')}` : 'Largest studies';
  $('all').textContent = `Browse ${chosen ? '' : 'all '}${F(now.studies)} studies`;
  $('all').href = !chosen || region === 'other' ? '/studies' : /^S\d/.test(region) ? `/studies#locus=${chosen}` : `/studies#region=${encodeURIComponent(region === 'full' ? 'ITS1-5.8S-ITS2' : region)}`;
  $('tb').innerHTML = now.largest.map(s => `<tr><td><a href="/studies/${encodeURIComponent(s.id)}">${E(s.title || s.id)}</a></td><td>${E(s.places.slice(0, 3).join(', '))}${s.places.length > 3 ? ` and ${s.places.length - 3} more` : ''}</td><td data-l="Region">${E([s.region?.replace('ITS1-5.8S-ITS2', 'Full-length'), ...Object.keys(s.loci || {}).filter(l => l !== 'ITS' || !s.region)].filter(Boolean).join(', ') || 'Not determined')}</td><td class="r" data-l="Released">${s.released}</td><td class="r" data-l="Samples">${F(s.samples)}</td></tr>`).join('');
  $('neon').hidden = !$('neon').innerHTML || !now.largest.some(s => s.id.startsWith('NEON-'));
}

// ---------------------------------------------------------------- loading

const noExample = () => { $('ct').textContent = 'The example did not load. Reload the page to try again.'; };
const ground = json('/data/land.json').then(g => { view.frame(g.view); land = `<path class="land" d="${g.paths.join('')}"/>`; });
const counted = json('/data/pilot.json'), facts = json('/data/facts.json');
Promise.all([counted, ground]).then(async ([p]) => {
  pilot = p;
  $('ex').insertAdjacentHTML('beforeend', p.examples.map((x, i) => `<button type="button" class="pill" data-i="${i}">${E(x.label)}</button>`).join(''));
  for (const b of $('ex').querySelectorAll('[data-i]')) b.onclick = () => { box.set(''); showExample(Number(b.dataset.i), true).catch(noExample); };
  const windows = Object.keys(p.bins).filter(r => !/^ITS/.test(r));
  $('rg').innerHTML = ['ITS2', 'ITS1', ...windows].map(r => `<button type="button" class="pill" data-r="${r}">${LOCI.region(r)}</button>`).join('');
  if (windows.length) {
    $('lg').innerHTML = [...new Set(['ITS', ...windows.map(LOCI.of)])].map(l => `<button type="button" class="pill" data-l="${l}">${LOCI.name(l)}</button>`).join('');
    for (const b of $('lg').children) b.onclick = () => histogram(['ITS2', ...windows].find(r => LOCI.of(r) === b.dataset.l));
    $('lg').hidden = $('regions').hidden = false;
    sideBySide(p);
  }
  for (const b of $('rg').children) b.onclick = () => histogram(b.dataset.r);
  histogram('ITS2');
  if (p.repeated) asvs(p);
  if (!genus && !new URLSearchParams(location.hash.slice(1)).get('genus')) await showExample(0);
}).catch(noExample);
Promise.all([facts, counted]).then(([f, p]) => bySource(f, p)).catch(console.error); // the messages of the other two say that figures are missing
/** MycoMap's specimens, counted apart from the public samples. An edition made before 2026-12-28 doesn't have the counts. */
json('/data/mycomap.json').then(m => {
  const { ITS1, ITS2 } = m.regions, share = r => `${F(r.nowhere_else)} <span class="small">(${Math.round(100 * r.nowhere_else / r.sequences)}%)</span>`;
  const row = (what, a, b) => `<tr><td>${what}</td><td class="r" data-l="ITS1">${a}</td><td class="r" data-l="ITS2">${b}</td></tr>`;
  $('mm').innerHTML = row('Different whole sequences, each with a DM number', F(ITS1.sequences), F(ITS2.sequences)) + row('Of those, found nowhere else', share(ITS1), share(ITS2));
  $('mn').textContent = `From ${F(m.sequences)} sequences of ${F(m.specimens)} specimens, ${F(m.validated_specimens)} of them validated. Nowhere else means not among the sequences read at least twice in the public samples searched so far, and on no GenBank ${m.all_of_genbank ? '' : 'type '}record. Some of them were read a single time, which isn’t counted here. ${F(m.links.specimens)} validated specimens have a whole ITS1 and a whole ITS2 read together, which links ${F(m.links.pairs)} different pairs, ${F(m.links.unmixed_pairs)} of them without mixed letters such as R or Y. Each sequence’s page lists its links.`;
  $('mycomap').hidden = false;
}).catch(() => {});
/** GenBank's records and bulk sets, counted apart from everything else. */
json('/data/genbank.json').then(({ records: g, sets }) => {
  const share = (n, of) => `${F(n)} <span class="small">(${Math.round(100 * n / of)}%)</span>`, row = (what, get) => `<tr><td>${what}</td><td class="r" data-l="ITS1">${get('ITS1')}</td><td class="r" data-l="ITS2">${get('ITS2')}</td></tr>`;
  const of = (x, what) => row(`Different whole sequences in ${what}`, r => F(x.sequences[r])) + (x.not_in_samples ? row('Of those, in none of the public samples searched', r => share(x.not_in_samples[r], x.sequences[r])) : '');
  $('gt').innerHTML = of(g, 'records') + (sets ? of(sets, 'bulk sets') : '');
  $('gn').textContent = `From ${F(g.records)} records, ${F(g.kinds.environmental || 0)} of them environmental, such as those of uncultured fungi${sets ? `, and ${F(sets.sets)} bulk amplicon sets with ${F(sets.listed)} sequences` : ''}. ${F(g.with_both)} records hold a whole ITS1 and a whole ITS2 together, which links ${F(g.links)} different pairs, ${g.links_of_specimens ? `${F(g.links_of_specimens)} of them with a specimen or type that a record names, ` : ''}${F(g.links_without_mixed_letters)} of them without mixed letters. ${F(g.also_on_mycomap.records)} records are of ${F(g.also_on_mycomap.specimens)} specimens that MycoMap has too. The rows can share sequences, so they don’t add up.${g.as_of ? ` As GenBank was on ${new Date(`${g.as_of.slice(0, 10)}T12:00:00Z`).toLocaleDateString('en-US', { year: 'numeric', month: 'long', day: 'numeric', timeZone: 'UTC' })}.` : ''}`;
  if (g.genes) {
    const held = LOCI.windows.filter(w => g.genes.sequences[w] || sets?.genes?.sequences[w]);
    $('gs').textContent = 'The fungal records of ITS, 18S (SSU) and 28S (LSU) that researchers sent to GenBank.';
    $('gwt').innerHTML = held.map(w => `<tr><td class="t">${LOCI.region(w)}</td><td class="r" data-l="Records">${F(g.genes.sequences[w] || 0)}</td><td class="r" data-l="Bulk sets">${F(sets?.genes?.sequences[w] || 0)}</td></tr>`).join('');
    $('gwn').textContent = `${F(g.genes.records)} more records are of 18S or 28S and don’t mention ITS, ${F(g.genes.kinds.environmental || 0)} of them environmental. With the ITS records that reach into these genes, ${F(g.genes.placed['18S'])} records hold one of these regions of 18S and ${F(g.genes.placed['28S'])} one of 28S.${sets?.genes ? ` ${F(sets.genes.sets)} bulk sets are of fungal 18S or 28S, with ${F(sets.genes.listed)} sequences. The column of bulk sets also counts the ITS sets that reach into these genes, and some of those hold other organisms too.` : ''} Different species often share exactly the same bases here, so there are fewer different sequences than in ITS. The regions overlap or lie side by side in the same records, so the rows don’t add up.`;
    $('gw').hidden = false;
  }
  $('genbank').hidden = false;
}).catch(() => {});
{
  const of = r => ['ITS1', 'ITS2', ...LOCI.windows].flatMap(x => (r[x] || []).map(id => `<a href="/sequences/${id}?region=${x}#genbank">${LOCI.region(x)}</a>`)).join(', ') || 'None of the regions searched here';
  const row = r => `<tr><td><a href="${E(r.url)}">${E(r.id)}</a></td><td>${styled(r.name)}${r.current ? `<br><span class="small">Current name on MycoMap: ${r.current.names.map(styled).join(' or ')}</span>` : ''}</td><td>${E([r.kind === 'environmental' ? 'Environmental' : r.voucher || r.culture || r.strain || r.isolate, r.country].filter(Boolean).join(', '))}</td><td>${of(r)}</td></tr>`;
  let mine = 0;
  const find = async (name, offset = 0) => {
    const me = ++mine;
    try {
      const answer = await fetch(`/api/v1/genbank?${new URLSearchParams({ name, offset, limit: 25 })}`);
      if (answer.status === 401) throw new Error('Sign in to look up names.');
      if (!answer.ok) throw new Error((await answer.json().catch(() => ({}))).error || 'The names could not be looked up. Try again.');
      const g = await answer.json(), to = offset + g.records.length;
      if (me !== mine) return;
      if (!offset) $('gr').innerHTML = !g.total ? `<p>No fungal GenBank record here is filed under ${styled(name)}, or under another name that MycoMap has for it.</p>` : `<p><b>${F(g.total)}</b> ${g.total === 1 ? 'record' : 'records'}${g.environmental ? `, ${F(g.environmental)} of them environmental` : ''}, under ${g.names.length === 1 ? 'one name' : `${F(g.names.length)}${g.names.length === 200 ? ' or more' : ''} names`}.</p><table class="stack"><thead><tr><th>Record</th><th>Name on the record</th><th>Specimen or strain, and place</th><th>Its sequences</th></tr></thead><tbody></tbody></table><p class="after"><button type="button" class="btn"></button></p>`;
      if (!g.total) return;
      $('gr').querySelector('tbody').insertAdjacentHTML('beforeend', g.records.map(row).join(''));
      const more = $('gr').querySelector('button');
      more.hidden = to >= g.total; more.textContent = `Show ${F(Math.min(25, g.total - to))} more`; more.onclick = () => find(name, to);
    } catch (e) { if (me === mine) $('gr').textContent = e.message; }
  };
  $('gf').onsubmit = e => { e.preventDefault(); find($('gq').value.trim()); };
}
facts.then(catalog).catch(() => { $('pn').textContent = 'The catalog figures did not load. Reload the page to try again.'; });
json('/data/names.json').then(n => {
  names = n;
  genera = Object.entries(n.genera).map(([g, [byName]]) => [g, Object.values(byName).flatMap(v => v.filter((_, i) => i % 2)).reduce((a, b) => a + b, 0)]);
  box.update(genera);
  $('pl').innerHTML += ['USA', 'Canada', 'Mexico', ...(n.places.some(p => p[0] === p[1]) ? ['Other countries and territories'] : [])].map(c => `<optgroup label="${c}">${n.places.map((p, i) => [...p, i]).filter(p => c === 'Other countries and territories' ? p[0] === p[1] : p[1] === c).sort((a, b) => a[0].localeCompare(b[0])).map(p => `<option value="${p[2]}">${E(p[0])}</option>`).join('')}</optgroup>`).join('');
  const b = Object.assign(document.createElement('button'), { type: 'button', className: 'pill', innerHTML: '<i>Psathyrella</i> in Indiana' });
  b.dataset.g = 'Psathyrella';
  b.onclick = () => { box.set('Psathyrella'); pick('Psathyrella', n.places.findIndex(p => p[0] === 'Indiana')); };
  $('ex').prepend(b);
  const from = new URLSearchParams(location.hash.slice(1)), asked = genera.find(x => x[0] === from.get('genus'));
  if (asked) {
    const at = n.places.findIndex(p => p[0] === from.get('place'));
    box.set(from.get('species') || asked[0]);
    ground.then(() => pick(asked[0], at < 0 ? '' : at, from.get('species') || '')).catch(() => {});
  }
  if (document.activeElement === $('q')) $('q').dispatchEvent(new Event('input'));
}).catch(() => { $('msg').textContent = 'Genus search did not load. Reload the page to try again.'; if (!genus) ground.then(() => showExample(0)).catch(noExample); });
}
