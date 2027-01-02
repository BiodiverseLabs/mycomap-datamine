// One sequence: where it has been found, how strong the evidence is, its closest vouchers, its studies and papers, and its samples.
{
const $ = id => document.getElementById(id), F = n => Number(n).toLocaleString('en-US');
const E = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const many = (n, one, more = `${one}s`) => `${F(n)} ${n === 1 ? one : more}`;
const unique = list => [...new Set(list.filter(Boolean))], capital = t => t ? t.charAt(0).toUpperCase() + t.slice(1) : '';
const addUp = pairs => [...pairs.reduce((m, [v, n]) => m.set(v, (m.get(v) || 0) + n), new Map())].sort((a, b) => b[1] - a[1]), tally = list => addUp(list.map(v => [v, 1]));
const and = a => a.length < 2 ? a.join('') : `${a.slice(0, -1).join(', ')} and ${a.at(-1)}`;
const short = id => `DM ${id.slice(0, 4)} ${id.slice(4, 8)} ${id.slice(8, 12)}`;
const styled = n => { const m = /^(.*?)( sp\. '.*| sp\..*| sect\. .*)$/.exec(n); return m ? `<i>${E(m[1])}</i>${E(m[2])}` : n ? `<i>${E(n)}</i>` : 'No name'; };
const percent = v => v >= .095 ? `${Math.round(v * 100)}%` : v >= .001 ? `${(v * 100).toFixed(1)}%` : v > 0 ? '<0.1%' : '0%';
const safe = url => /^https:\/\//.test(url || '') ? E(url) : '';
const link = (url, text) => safe(url) ? `<a href="${safe(url)}">${text}</a>` : text;
const ncbi = (kind, id) => `https://www.ncbi.nlm.nih.gov/${kind}/${encodeURIComponent(id)}`;
const studyLink = id => `/studies/${encodeURIComponent(id)}`;
const doi = d => `https://doi.org/${encodeURI(d).replaceAll('#', '%23')}`;
const paperLink = p => p.library_id ? `https://library.mycomap.org/works/${encodeURIComponent(p.library_id)}` : doi(p.doi);
const json = (path, options) => fetch(path, options).then(async r => { const body = await r.json(); if (!r.ok) throw Object.assign(new Error(body.error?.message || 'It did not load.'), body.error); return body; });

/** "2017-05-18" as "May 2017". The day says little here and is often made up by the submitter's form. */
function month(date) {
  if (/^1970-01-01/.test(date)) return ''; // a computer's date zero, for a date nobody gave
  const m = /^(\d{4})(?:-(\d\d))?/.exec(date || '');
  return !m ? '' : m[2] ? new Date(Date.UTC(m[1], m[2] - 1, 1)).toLocaleDateString('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' }) : m[1];
}
const NONE = 'Not stated';
const when = r => { const a = month(r.collected_from), b = month(r.collected_to); return a && b && a !== b ? `${a} to ${b}` : a || b; };
const place = r => r.state ? r.state + (r.country === 'USA' || !r.country ? '' : `, ${r.country}`) : r.country || NONE;
const groupOf = r => capital(r.material_group) || NONE, habitatOf = r => capital(r.habitat) || NONE, year = r => (r.collected_from || r.collected_to || '').slice(0, 4);
const grown = r => /^greenhouse/.test(r.setting || '');

let s, land, checked, total, study, exact, typed, types, named, listed, names, unnamed, others, flagged, nearest;
let chosen = null; // the sample last chosen on the map, when it is far down the list
let filter = {}, words = '', kind = '', samplesShown = 12, studiesShown = 6, vouchersShown = 6;

const papers = id => study[id]?.papers || [], sure = id => papers(id).some(p => p.confirmed), held = id => papers(id).some(p => p.library_id);
const byline = p => `${E(p.authors[0] || 'Paper')}${p.author_count > 1 ? ' and others' : ''}, ${E(p.year)}`;

// ---------------------------------------------------------------- filters, shared by the map, the bars and the sample list

const FILTERS = [['place', 'Place', place], ['material', 'Sampled from', r => capital(r.material) || groupOf(r)], ['habitat', 'Habitat', habitatOf],
  ['host', 'Host', r => capital(r.host_common_name) || r.host || NONE], ['year', 'Year', r => year(r) || NONE],
  ['paper', 'Paper', r => held(r.study) ? 'In MycoMap Library' : sure(r.study) ? 'At the publisher' : papers(r.study).length ? 'Probable paper' : 'None found yet']];
const textOf = r => r.text ??= [place(r), r.material, r.material_group, r.habitat, r.host, r.host_common_name, r.study,
  study[r.study]?.title, study[r.study]?.center, ...papers(r.study).flatMap(p => [p.title, ...p.authors])].join(' ').toLowerCase();
const passes = (r, but) => FILTERS.every(([k, , value]) => k === but || !filter[k] || value(r) === filter[k]) && (!filter.group || sampledOf(r) === filter.group)
  && words.split(/\s+/).every(w => textOf(r).includes(w) || said.get(w)?.has(r.i));

// A sample's accessions, ecoregion and the submitter's own words come with the first samples, and for the others when they are needed.
const about = () => `/api/v1/sequences/${s.id}/samples`, MOST_ROWS = 5000;
const said = new Map(); // word → the places in the list of the samples with it in those fields
const known = r => r.id !== undefined;
/** Finds the samples with the words typed, and then draws. */
async function find() {
  const typed = words, fresh = unique(typed.split(/\s+/)).filter(w => !said.has(w));
  const here = r => [r.submitted_words, r.ecoregion, r.id, r.run].join(' ').toLowerCase();
  try {
    if (s.samples.every(known)) for (const w of fresh) said.set(w, new Set(s.samples.filter(r => here(r).includes(w)).map(r => r.i)));
    else for (let at = 0; at < fresh.length; at += 20) {
      const found = await json(`${about()}/saying?${new URLSearchParams({ region: s.region, words: fresh.slice(at, at + 20).join(' ') })}`);
      for (const [w, list] of Object.entries(found)) said.set(w, new Set(list));
    }
  } catch (e) { $('count').textContent = e.message; $('count-more').textContent = ''; return; }
  if (typed === words) { drawFilters(); drawSamples(); drawMap(); }
}
/** Loads the rest of what is known about some samples. */
async function load(list) {
  const missing = list.filter(r => !known(r));
  for (let at = 0; at < missing.length; at += MOST_ROWS) {
    const some = missing.slice(at, at + MOST_ROWS), { samples } = await json(`${about()}/rows?region=${s.region}`, { method: 'POST', body: JSON.stringify(some.map(r => r.i)) });
    samples.forEach((x, i) => Object.assign(some[i], x));
  }
  return list;
}

const aboutDot = r => `Sample: ${place(r)}, ${percent(r.share)} of reads`;
const size = share => share >= .01 ? 13 : share >= .001 ? 9 : 6.5;
const ALIKE = 4; // Dots of one size on one spot can't be told apart beyond this many, so a map of thousands leaves out the ones underneath.
function dots() {
  const mapped = s.samples.filter(r => r.map).map(r => [r, passes(r)]);
  if (mapped.length <= 2000) return mapped;
  const above = new Map();
  return mapped.reverse().filter(([r, live]) => { const key = `${r.map} ${size(r.share)} ${live}`, n = above.get(key) || 0; above.set(key, n + 1); return n < ALIKE; }).reverse();
}
function drawMap() {
  const out = p => filter.group && (capital(p[1]) || NONE) !== filter.group || filter.habitat && (capital(p[2]) || NONE) !== filter.habitat;
  $('map').innerHTML = `<path class="land" d="${land.paths.join('')}"/>`
    + checked.spots.filter(p => p[0]).map(p => `<circle class="no${out(p) ? ' off' : ''}" cx="${p[0][0]}" cy="${p[0][1]}" r="3.2"/>`).join('')
    + listed.map((v, i) => v.map ? `<path class="sp" data-v="${i}" tabindex="-1" role="button" aria-label="${E(`Specimen: ${v.name || 'No name'}, ${v.state || v.country || 'place not stated'}`)}" d="M${v.map[0]} ${v.map[1] - 6.6}l6.6 6.6l-6.6 6.6l-6.6-6.6z"><title>${E(v.name || 'No name')}, ${recordName(v)}</title></path>` : '').join('')
    + dots().map(([r, live]) => `<circle class="yes${live ? '' : ' off'}" data-i="${r.i}" cx="${r.map[0]}" cy="${r.map[1]}" r="${size(r.share)}" tabindex="-1" role="button" aria-label="${E(aboutDot(r))}"><title>${E(place(r))}: ${percent(r.share)} of reads</title></circle>`).join('');
  reachable();
}
/** The share of the checked samples of each kind that hold the sequence. Checked samples come added up, as [spot on the map, group, habitat, samples]. */
function drawBars(id, key, column, value) {
  const all = new Map(addUp(checked.spots.map(p => [capital(p[column]) || NONE, p[3]]))), share = ([name, n]) => n / all.get(name), few = ([name]) => all.get(name) < 20;
  const list = tally(s.samples.map(value)).filter(x => x[0] !== NONE).sort((a, b) => few(a) - few(b) || share(b) - share(a)).slice(0, 8), most = Math.max(...list.map(share));
  $(id).innerHTML = list.map(x => `<button type="button" class="hb${few(x) ? ' few' : ''}" data-k="${key}" data-v="${E(x[0])}" aria-pressed="${filter[key] === x[0]}"><span>${E(x[0])}</span><span><i style="width:${100 * share(x) / most}%"></i></span><span><b>${percent(share(x))}</b> · ${F(x[1])} of ${F(all.get(x[0]))}</span></button>`).join('')
    || '<p class="none">Not stated for these samples.</p>';
}

// ---------------------------------------------------------------- where its DNA turns up more than usual, and its predicted lifestyle

// The classes that were compared (site/edition/ecology.py): the name on the chart, and the words for it in a sentence.
const CLASSES = { air: ['Air', 'air'], 'dead wood': ['Dead wood', 'dead wood'], 'flower, fruit or seed': ['Flowers, fruit, seeds', 'flowers, fruit or seeds'], leaf: ['Leaves', 'leaves'], litter: ['Leaf litter', 'leaf litter'],
  root: ['Roots', 'roots'], soil: ['Soil', 'soil'], 'stem or bark': ['Stems and bark', 'stems or bark'], desert: ['Desert', 'deserts'], farmland: ['Farmland', 'farmland'], forest: ['Forest', 'forests'], freshwater: ['Freshwater', 'fresh water'],
  grassland: ['Grassland', 'grasslands'], 'marine or coastal': ['Marine or coastal', 'marine or coastal places'], shrubland: ['Shrubland', 'shrublands'], 'tundra or alpine': ['Tundra or alpine', 'tundra or alpine places'],
  'urban or garden': ['Urban or garden', 'towns or gardens'], wetland: ['Wetland', 'wetlands'], 'woodland or savanna': ['Woodland or savanna', 'woodlands or savannas'] };
const labelOf = c => CLASSES[c]?.[0] || capital(c), spoken = c => CLASSES[c]?.[1] || c;
// What was sampled, where its class has another name.
const CLASS_OF = { 'rhizosphere soil': 'soil', 'root and soil': 'soil', flower: 'flower, fruit or seed', fruit: 'flower, fruit or seed', seed: 'flower, fruit or seed', pollen: 'flower, fruit or seed', wood: 'dead wood' };
/** What the rows of the first chart, and its filter, call the thing a sample was taken from. */
const sampledOf = r => s.ecology ? labelOf(CLASS_OF[r.material] || r.material || r.material_group) || NONE : groupOf(r);
// How far each pattern was tested, the best first.
const TESTED = { within: 'The same pattern shows inside single studies', across_only: 'Across studies only, not yet testable inside one', mixed: 'Mixed when tested inside single studies' };
const LEAST = 10; // a class that fewer studies sampled is left out, unless the sequence stands out there
const ratio = x => (x.studies + 1) / (x.usual + 1), shareOf = x => x.studies / x.studies_sampled, usualOf = x => Math.min(1, x.usual / x.studies_sampled);
const best = (a, b) => Object.keys(TESTED).indexOf(a.stands_out) - Object.keys(TESTED).indexOf(b.stands_out) || ratio(b) - ratio(a);
/** The rows of one chart: where the sequence stands out, and the others from the most sampled down. Nothing stands out for what may not be a fungus. */
function rowsOf(kind) {
  const all = s.ecology[kind] || [], out = x => x.stands_out && !s.ecology.may_not_be_a_fungus;
  return [all.filter(out).sort(best), all.filter(x => !out(x) && x.studies_sampled >= LEAST).sort((a, b) => b.studies_sampled - a.studies_sampled)];
}
let unfolded = {};
/** Each row is the share of the studies that found the sequence, with a line at the usual share. Both charts have one scale, so that their bars can be compared. */
function drawEcology() {
  const kinds = [['groups', 'group', 'material'], ['habitats', 'habitat', 'habitat']], rows = kinds.map(k => rowsOf(k[2]));
  const top = 100 * Math.max(0, ...rows.flat(2).flatMap(x => [shareOf(x), usualOf(x)])), most = [10, 20, 40, 60, 80].find(v => v >= top) || 100;
  const here = { group: new Set(s.samples.map(sampledOf)), habitat: new Set(s.samples.map(habitatOf)) };
  kinds.forEach(([id, key, kind], i) => {
    const [out, others] = rows[i], some = out.length ? 3 : 5;
    const row = x => {
      const value = key === 'group' ? labelOf(x.name) : capital(x.name), on = out.includes(x);
      return `<button type="button" class="hb eb${on ? ' on' : ''}" data-k="${key}" data-v="${E(value)}" aria-pressed="${filter[key] === value}"${here[key].has(value) ? '' : ' disabled'} title="${percent(shareOf(x))} of the ${s.region} studies that sampled ${E(spoken(x.name))} found it. About ${percent(usualOf(x))} would be usual."><span>${on ? `<b>${E(labelOf(x.name))}</b><small>${TESTED[x.stands_out]}</small>` : E(labelOf(x.name))}</span>
<span class="t"><i style="width:${100 * shareOf(x) / most * 100}%"></i><u style="left:${100 * usualOf(x) / most * 100}%"></u></span><span>${on ? `<b>${percent(shareOf(x))}</b><br>` : ''}${F(x.studies)} of ${F(x.studies_sampled)}</span></button>`;
    };
    $(id).innerHTML = !out.length && !others.length ? '<p class="none">Not stated for these samples.</p>'
      : `<div class="hb ax" aria-hidden="true"><span></span><span>${[0, most / 2, most].map(v => `<em style="left:${100 * v / most}%">${v}%</em>`).join('')}</span><span>Studies</span></div>${[...out, ...others.slice(0, unfolded[id] ? undefined : some)].map(row).join('')}
${others.length > some ? `<button type="button" class="btn more" data-unfold="${id}" aria-expanded="${!!unfolded[id]}">${unfolded[id] ? 'Show fewer' : `Show all ${out.length + others.length}`}</button>` : ''}`;
  });
}
// FungalTraits' own words, shortened to the broad lifestyle.
const plainWords = t => t.replace(/_/g, ' ');
const broad = t => t === 'mycoparasite' ? 'parasite of fungi or lichens' : /saprotroph/.test(t) ? 'saprotroph' : /pathogen/.test(t) ? 'plant pathogen' : plainWords(t);
/** The lifestyle in a few words: one, both when the databases disagree, or that the genus has several. */
function lifestyle(p) {
  const first = p.fungaltraits.length ? broad(p.fungaltraits[0]) : '', guilds = p.funguild.map(plainWords);
  if (p.genus && unique([first, ...guilds]).length > 2) return `Several lifestyles known in <i>${E(p.genus)}</i>`;
  return E(capital(first && guilds.length && !guilds.includes(first) ? `${first} or ${guilds.join(' or ')}` : p.lifestyle));
}
function lifestyleBand() {
  const p = s.ecology.predicted;
  if (!p || s.ecology.may_not_be_a_fungus) return '';
  const near = p.through_group ? `The ${s.region} at the center of its group, at least 97% like this one,` : `Its ${s.region}`, alike = p.identity === 100 ? 'is identical to' : `is ${p.identity}% similar to`;
  const say = p.lifestyle && p.genus ? `${near} ${alike} reference records of <i>${E(p.genus)}</i>. This is what the genus is known for, not something measured in these samples.`
    : p.lifestyle ? `${near} ${alike} reference records of more than one genus, and those genera share this lifestyle. It is not something measured in these samples.`
      : p.genus ? `${near} ${alike} reference records of <i>${E(p.genus)}</i>, but neither database gives that genus one clear lifestyle.`
        : `${!p.identity ? 'No reference record is close to it.' : p.identity < 90 ? `${near} is only ${p.identity}% similar to the closest reference record.` : `${near} ${alike} ${p.identity === 100 ? 'a' : 'the closest'} reference record, but its closest records don’t agree on a lifestyle.`} Where it turns up is the best clue so far.`;
  const source = (name, list) => `<div class="src"><b>${name}</b><span>${E(capital(plainWords(list[0] || ''))) || 'Nothing listed'}</span>${list.length > 1 ? `<small>Also: ${E(list.slice(1).map(plainWords).join(', '))}</small>` : ''}</div>`;
  return `<section id="lifestyle" class="cream"><div class="in pred"><div><p class="kick">Predicted from its closest relatives</p><p class="big">${p.lifestyle ? lifestyle(p) : 'No reliable prediction'}</p><p class="sub">${say}</p></div>
${p.lifestyle && p.genus ? `<div>${source('FungalTraits', p.fungaltraits)}${source('FUNGuild', p.funguild)}</div>` : ''}</div></section>`;
}
// The groups that a sequence was closer to than to any fungus.
const OTHERS = { alveolate: 'the alveolates, a group of single-celled organisms,', rhizarian: 'the rhizarians, a group of single-celled organisms,', plant: 'plants', 'green plant': 'plants and green algae', 'green alga': 'green algae', 'red alga': 'red algae', amoeba: 'amoebas', animal: 'animals', stramenopile: 'the stramenopiles, a group that includes brown algae and water molds,' };
function ecologyBand() {
  const e = s.ecology, strange = e.may_not_be_a_fungus, out = [...rowsOf('material')[0], ...rowsOf('habitat')[0]].sort(best), [first, ...more] = out;
  const say = first ? `<b>${F(first.studies)} of ${F(first.studies_sampled)}</b> ${s.region} studies that sampled ${spoken(first.name)} found it. For a sequence this widespread, about ${F(Math.round(first.usual))} would be usual.${more.length ? ` It also stands out in ${and(more.map(x => spoken(x.name)))}.` : ''}`
    : `${many(s.counts.studies, 'study', 'studies')} found it, and no material or habitat is marked as standing out.`;
  return `${strange ? `<div class="notfungus"><div class="in"><p>This may not be a fungus</p><span>It is closer to ${OTHERS[strange] || 'another kind of organism'} than to any fungus we compared it with. We show where its DNA was found, but draw no ecology from it.</span></div></div>` : ''}
<section id="where"><div class="in"><p class="kick">Where its DNA turns up</p>${strange ? '' : `<h2 class="find1">${first ? `Stands out in <em>${spoken(first.name)}</em>` : s.counts.studies >= 100 ? 'Widespread, with no clear pattern' : 'No clear pattern yet'}</h2><p class="why">${say}</p><p class="sub">This is where its DNA was found. It doesn’t prove that it lives or feeds there.${out.some(x => x.name === 'air') ? ' DNA in air is mostly from spores, which can come from far away.' : ''}</p>`}
<p class="note"><span class="key"><i${first ? '' : ' class="soft"'}></i>Share of studies that found it</span><span class="key"><u></u>Usual share for a sequence this widespread</span></p>
<div class="two"><div><h3>What was sampled</h3><div id="groups"></div></div><div><h3>Habitat</h3><div id="habitats"></div></div></div>
<p class="note">Select a row to filter the map and the sample list. Counts are studies in the Americas, Oceania and Antarctica, and of people worldwide, that read ${s.region}, with at least 1,000 ${s.region} reads in a sample, so they are not every study of a material or habitat in DataMine. Water, animal, food and indoor samples are left out. Each NEON site counts as a study. The usual share comes from sequences that about as many studies found, allowing for region and primers (what was sampled) or for what was sampled and primers (habitat). Primers are known for fewer than a third of the studies. A green row has at least 3 times the usual odds, in 5 or more studies. Some kinds are never marked, because such links failed when tested on other studies (<a href="/methods#ecology">Methods</a>). Habitat is often described for a whole study.</p></div></section>${lifestyleBand()}`;
}
function drawFilters() {
  $('fil').innerHTML = FILTERS.map(([k, title, value]) => {
    const counts = new Map(tally(s.samples.filter(r => passes(r, k)).map(value)));
    if (filter[k] && !counts.has(filter[k])) counts.set(filter[k], 0);
    const list = [...counts].sort((a, b) => (a[0] === NONE) - (b[0] === NONE) || (k === 'year' ? b[0].localeCompare(a[0]) : b[1] - a[1] || a[0].localeCompare(b[0])));
    return `<label for="f-${k}">${title}<select id="f-${k}" data-k="${k}"${filter[k] ? ' class="set"' : ''}><option value="">Any</option>${list.map(([name, n]) => `<option value="${E(name)}"${filter[k] === name ? ' selected' : ''}>${E(name)} (${F(n)})</option>`).join('')}</select></label>`;
  }).join('');
}

// ---------------------------------------------------------------- samples

/** What a line of the list shows when it is opened. */
function sampleDetails(r) {
  if (!known(r)) return '<div><dd>Loading this sample…</dd></div>';
  const x = study[r.study] || {}, found = papers(r.study), fromStudy = [r.material && r.material_basis === 'study' && 'material', r.habitat && r.habitat_basis === 'study' && 'habitat'].filter(Boolean);
  const item = (term, text) => `<div><dt>${term}</dt><dd>${text}</dd></div>`;
  return `${item('Study', `${E(x.title || r.study)}<br><small>${x.center ? `${E(x.center)}, ` : ''}<a href="${studyLink(r.study)}">${E(r.study)}</a></small>`)}${item(found.length > 1 ? 'Papers' : 'Paper', found.map(p => `<a href="${E(paperLink(p))}">${byline(p)}</a>${p.confirmed ? '' : ' (probable)'}`).join('<br>') || 'None found yet')}
${item('Reads', `${F(r.reads)} of ${F(r.region_reads)}, ${E(r.instrument || 'sequencer not stated')}`)}${item('In the submitter’s words', E(r.submitted_words || 'Nothing stated'))}
${item('Host', r.host ? `${r.host_common_name ? `${E(capital(r.host_common_name))}, ` : ''}<i>${E(r.host)}</i>${r.host_relation === 'associated' ? ' (growing with it)' : ''}` : NONE)}${item('Collected', `${when(r) || 'Date not stated'}${r.ecoregion ? `<br><small>${E(r.ecoregion)}</small>` : ''}${grown(r) ? '<br><small>Greenhouse or laboratory</small>' : ''}`)}
${item('Archive records', `${/^SAM/.test(r.id) ? `<a href="${ncbi('biosample', r.id)}">${E(r.id)}</a>, ` : ''}${ARCHIVE.run(r.run, E(r.run))}`)}${fromStudy.length ? item('How we know', `The ${and(fromStudy)} comes from the study’s description, so it may not fit this sample.`) : ''}`;
}
function sampleRow(r, most) {
  const x = study[r.study] || {};
  return `<details class="row" data-s="${r.i}"><summary class="gr"><span><b>${E(place(r))}</b></span><span>${when(r) || `<small>${NONE}</small>`}</span><span>${r.material || r.material_group ? E(capital(r.material || r.material_group)) : `<small>${NONE}</small>`}${r.habitat || r.host ? `<small>${E(capital([r.habitat, r.host_common_name || r.host].filter(Boolean).join(', ')))}</small>` : ''}</span><span class="st">${E(x.title || r.study)}</span><span class="sh"><i><u style="width:${Math.max(3, 100 * Math.sqrt(r.share / most))}%"></u></i>${percent(r.share)}</span><span class="ar"></span></summary>
<dl>${sampleDetails(r)}</dl></details>`;
}
/** The samples that pass the filters, as the list shows them. */
function inOrder() {
  const list = s.samples.filter(r => passes(r)), order = $('sort').value;
  if (order === 'new') list.sort((a, b) => year(b).localeCompare(year(a)) || (b.collected_from || '').localeCompare(a.collected_from || ''));
  if (order === 'place') list.sort((a, b) => (place(a) === NONE) - (place(b) === NONE) || place(a).localeCompare(place(b)));
  return list;
}
function drawSamples() {
  const list = inOrder(), any = words || Object.values(filter).some(Boolean);
  $('count').textContent = any ? `${F(list.length)} of ${many(s.samples.length, 'sample')}` : many(list.length, 'sample');
  $('count-more').textContent = list.length ? `from ${many(unique(list.map(r => r.study)).length, 'study', 'studies')}${filter.group ? `, sampled from ${filter.group.toLowerCase()}` : ''}` : '';
  $('clear').hidden = !any;
  // A sample chosen on the map can be far down a long list. Then it is shown after the others.
  const shown = list.slice(0, samplesShown), far = chosen && !shown.includes(chosen) && list.includes(chosen) ? [chosen] : [];
  $('list').innerHTML = [...shown, ...far].map(r => sampleRow(r, s.samples[0].share)).join('') || '<p class="none">No sample fits all of these filters.</p>';
  $('more-samples').hidden = list.length <= samplesShown;
  $('more-samples').textContent = `Show ${Math.min(25, list.length - samplesShown)} more`;
  const missing = [...shown, ...far].filter(r => !known(r)), into = r => $('list').querySelector(`[data-s="${r.i}"] dl`);
  if (missing.length) load(missing).then(() => missing.forEach(r => { const dl = into(r); if (dl) dl.innerHTML = sampleDetails(r); }), e => missing.forEach(r => { const dl = into(r); if (dl) dl.textContent = e.message; }));
}
const COPIED = ['study', 'run', 'id', 'state', 'country', 'collected_from', 'collected_to', 'material', 'habitat', 'host', 'submitted_words', 'reads', 'region_reads'];
const copied = list => [COPIED.join('\t'), ...list.map(r => COPIED.map(c => String(r[c] ?? '').replace(/\s+/g, ' ')).join('\t'))].join('\n');
/** Keeps the filters in the address, after "?" because "#" names a part of the page, so that a filtered list can be shared and survives a reload. */
const NAMES = [...FILTERS.map(f => f[0]), 'group'];
function remember() {
  const view = new URLSearchParams([['region', region || ''], ...NAMES.map(k => [k, filter[k] || '']), ['q', words], ['sort', $('sort').value], ['papers', kind]].filter(x => x[1]));
  history.replaceState(null, '', `${location.pathname}${view.size ? `?${view}` : ''}${location.hash}`);
}
function recall() {
  const view = new URLSearchParams(location.search), values = { group: sampledOf, ...Object.fromEntries(FILTERS.map(f => [f[0], f[2]])) };
  for (const k of NAMES) if (s.samples.some(r => values[k](r) === view.get(k))) filter[k] = view.get(k);
  words = ($('q').value = view.get('q') || '').trim().toLowerCase();
  if ([...$('sort').options].some(o => o.value === view.get('sort'))) $('sort').value = view.get('sort');
  if (KINDS.some(k => k[0] === view.get('papers') && s.studies.some(x => k[2](x.id)))) kind = view.get('papers');
}
const redraw = () => { if (s.ecology) drawEcology(); else { drawBars('groups', 'group', 1, groupOf); drawBars('habitats', 'habitat', 2, habitatOf); } drawFilters(); drawSamples(); drawMap(); };

// ---------------------------------------------------------------- studies and papers

const KINDS = [['', 'All', () => true], ['library', 'In MycoMap Library', held], ['publisher', 'At the publisher', id => sure(id) && !held(id)],
  ['probable', 'Probable paper', id => papers(id).length && !sure(id) && !held(id)], ['none', 'None found yet', id => !papers(id).length]];
const PIN = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21s-7-6-7-11a7 7 0 0 1 14 0c0 5-7 11-7 11z"/><circle cx="12" cy="10" r="2.5"/></svg>';
const paperCard = p => `<a class="pap" href="${E(paperLink(p))}"><span class="t">${E(p.title)}</span><small>${E(p.authors.join(', '))}${p.author_count > p.authors.length ? ` and ${many(p.author_count - p.authors.length, 'other')}` : ''}</small><small>${p.confirmed ? '' : 'Probable match, not confirmed. '}<i>${E(p.journal)}</i>${p.journal ? ', ' : ''}${E(p.year)}</small>${p.library_id ? '<span class="go l"><img src="/assets/library-logo.png" alt="">Library</span>' : '<span class="go">Publisher ↗</span>'}</a>`;
/** Where a paper or GlobalFungi says the samples came from, in our own words. */
function origin(x, p) {
  const paper = x.papers.find(q => q.doi === p.source);
  return `<p class="from">${PIN}${E(p.where)} <small>${paper ? byline(paper) : 'GlobalFungi'}${p.covers === 'study' ? '. Describes the whole study.' : ''}</small></p>`;
}
function drawStudies() {
  const of = Object.groupBy ? Object.groupBy(s.samples, r => r.study) : s.samples.reduce((m, r) => ((m[r.study] ||= []).push(r), m), {});
  const rank = x => (x.sample_places?.length ? 4 : 0) + (held(x.id) ? 2 : 0) + (sure(x.id) ? 1 : 0) + (x.papers.length ? .5 : 0);
  const list = s.studies.filter(x => KINDS.find(k => k[0] === kind)[2](x.id)).sort((a, b) => rank(b) - rank(a) || of[b.id].length - of[a.id].length);
  $('chips').innerHTML = s.studies.length < 2 ? '' : KINDS.map(([k, label, fits]) => [k, label, s.studies.filter(x => fits(x.id)).length]).filter(x => x[2])
    .map(([k, label, n]) => `<button type="button" class="chip" data-kind="${k}" aria-pressed="${kind === k}">${label} <b>${F(n)}</b></button>`).join('');
  $('studies-list').innerHTML = list.slice(0, studiesShown).map(x => {
    const places = unique(of[x.id].map(place)).filter(p => p !== NONE);
    return `<article class="stu"><div><h3><a href="${studyLink(x.id)}">${E(x.title || x.id)}</a></h3><p class="m">${x.center ? `${E(x.center)}, ` : ''}<a href="${studyLink(x.id)}">${E(x.id)}</a></p><p class="m">${many(of[x.id].length, 'sample')} with this sequence${places.length ? `, ${E(places.length > 3 ? many(places.length, 'place') : and(places))}` : ''}</p>${(x.sample_places || []).map(p => origin(x, p)).join('')}</div>
<div>${x.papers.map(paperCard).join('') || '<p class="nop">No paper found yet. What we know comes from the archive.</p>'}</div></article>`;
  }).join('');
  $('more-studies').hidden = list.length <= studiesShown;
  $('more-studies').textContent = `Show ${Math.min(10, list.length - studiesShown)} more studies`;
}

// ---------------------------------------------------------------- vouchers

/** A specimen's number as people write it, with where it is recorded. */
function recordName(v) {
  if (v.source === 'genbank') return `GenBank ${E(v.id)}`;
  const t = v.record_number || (/^(inat|mo|mp|gb|seq):/.test(v.observation || '') ? v.observation : `seq:${v.id.replace(/^MM/, '')}`);
  return E(t.replace(/^inat:?\s?(?=\d)/i, 'iNat ').replace(/^gb:/, 'GenBank ').replace(/^mp:?\s?(?=\d)/i, 'MyCoPortal ').replace(/^seq:/, 'MycoMap sequence ').replace(/^mo:?\s?(?=\d)/i, 'Mushroom Observer '));
}
const placeList = (places, more) => E(and(more > 0 ? [...places, many(more, 'more place')] : places));
const groupsOf = v => E([v?.family, v?.order].filter(Boolean).join(', '));
/** How far a name or type record is from this sequence. A base that could not be read clearly is not counted as a difference, but the match is not exact. */
const apart = v => v.exact ? 'Exactly the same' : v.differences ? `${many(v.differences, 'base')} different` : 'No base different';
const identity = v => v.exact || !v.differences ? '100%' : `${Math.min(v.identity, 99.9).toFixed(1)}%`;
/** One name on one line. The bar is this sequence from end to end, marked where the other one differs. */
const line = v => `<li><span class="nm">${v.unnamed ? 'No confirmed name' : link(v.url, styled(v.name))}${v.kind ? '<span class="tag">Type</span>' : ''}</span><span class="d"><b>${identity(v)}</b> ${apart(v)}</span><span class="w">${v.about}</span>
<span class="strip" role="img" aria-label="${v.positions.length ? `Differs at ${many(v.positions.length, 'place')}` : 'No difference'}">${v.positions.map(p => `<i style="left:${100 * p / s.length}%"></i>`).join('')}</span>${v.note ? `<small>${v.note}</small>` : ''}</li>`;
const shorter = v => v.compared < .9 * s.length ? `Compared over the ${F(v.compared)} bases they share.` : '';
function drawVouchers() {
  $('vouchers').innerHTML = listed.slice(0, vouchersShown).map(v => `<li class="v"><b>${link(v.url, recordName(v))}</b><span>${styled(v.name)}${v.type ? '<span class="tag">Type</span>' : ''}</span><span>${E(v.state || v.country || 'Place not stated')}, ${month(v.collected) || 'no date'}</span><span>${v.genbank ? `<a href="${ncbi('nuccore', v.genbank)}">${E(v.genbank)}</a>` : ''}</span></li>`).join('');
  $('more-vouchers').hidden = listed.length <= vouchersShown;
}
/** Where the records without a confirmed name were collected, as the end of a phrase. */
function unnamedPlaces() {
  const places = tally(unnamed.map(v => v.state || v.country).filter(Boolean)).map(p => p[0]);
  return places.length ? `, ${placeList(places.slice(0, 2), places.length - 2)}` : '';
}
const orderOf = name => named.find(v => v.name === name).order;
/** Where the specimens of a name with exactly these bases were collected, most first. */
const placesOf = name => tally(named.filter(v => v.name === name).map(v => v.state || v.country).filter(Boolean));
const stranger = (name, order) => `${E(name.split(' ')[0])} is in a different order, ${E(order)}. This is probably DNA from another fungus on the same specimen${/^Hypomyces\b/.test(name) ? ', such as the mushroom it grew on' : ''}.`;
const speciesPage = name => `https://mycomap.org/species/${encodeURIComponent(name).replaceAll("'", '%27')}`;
/** MycoMap.org's DNA name check in a few words: is the name used as its type defines it, and can ITS tell the species apart? Each is [look, headline, more]. */
function typeVerdict({ verdict, status, nearest, held, cannot_separate_from: alike }) {
  const kind = /\b(\w*-?type)\b/i.exec(status || '')?.[1].toLowerCase() || 'type', heldAs = /\b(\w*-?type)\b/i.exec(held?.status || '')?.[1].toLowerCase() || 'type';
  return { anchored: ['good', 'Applied as its type defines it', `The ${kind}’s sequence is within the species’ own variation.`],
    inconclusive: ['care', 'Type matches, but ITS can’t confirm it', alike?.length ? `ITS can’t tell it from ${and(alike.map(styled))}.` : ''],
    edge: ['care', 'Type at the edge of MycoMap’s records', 'Some of the records may be another species.'],
    elsewhere: ['care', 'Type points to another name', nearest ? `The ${kind}’s sequence is nearer ${styled(nearest)}.` : ''],
    held: ['', 'Type known, not sequenced', held ? `${/^[aeiou]/.test(heldAs) ? 'An' : 'A'} ${E(heldAs)} is held at ${E([held.institution, held.catalog].filter(Boolean).join(' '))}, but no sequence of it is public.` : 'No sequence of it is public.'],
    provisional: ['', 'Provisional name', 'A code for a species not described yet, so it has no type.'],
    noType: ['', 'No type found', ''] }[verdict];
}
function markerVerdict({ verdict, gap, nearest, shares_with: shares }, name) {
  // A species of another genus with the same ITS is most often a stray read on one of its records, so it is not repeated here.
  const alike = { doesNotSeparate: nearest, shares }[verdict];
  if (alike && alike.split(' ')[0] !== name.split(' ')[0]) return null;
  const other = nearest ? `The nearest other species, ${styled(nearest)}, is ` : '', times = gap ? `${gap.toFixed(1)} times` : '';
  return { separates: ['good', 'ITS separates it', other && times && `${other}${times} the species’ own variation away.`],
    narrow: ['care', 'ITS separates it, narrowly', other && times && `${other}only ${times} the species’ own variation away.`],
    doesNotSeparate: ['care', 'ITS doesn’t separate it', nearest ? `${styled(nearest)} is within the species’ own variation.` : ''],
    split: ['care', 'Possibly more than one species', 'Its records fall into two groups.'],
    shares: ['care', 'Shares its ITS with another name', shares ? `Records of ${styled(shares)} are within this species’ variation.` : ''],
    noOtherSpecies: ['', 'Nothing to compare it with', 'No other species of the genus has DNA records on MycoMap yet.'] }[verdict];
}
/** Where else on MycoMap the main name has a page, as far as MycoMap.org says. */
const elsewhereLinks = found => [['atlas', 'Habitat map'], ['library', 'Original description']].filter(([site]) => safe(found?.[site])).map(([site, text]) => link(found[site], text)).join(' · ');
/** Adds what MycoMap.org knows about the main name. The link to its page is there without it. */
async function aboutSpecies() {
  const box = $('species');
  if (!box) return;
  const { totals, author, name_check: check, elsewhere } = await json(`/api/v1/species/${encodeURIComponent(box.dataset.name)}`).catch(() => ({}));
  if (author) $('author').textContent = ` ${author}`;
  const verdicts = check ? [typeVerdict(check.type), markerVerdict(check.marker, box.dataset.name)].filter(Boolean) : [];
  box.querySelector('div').innerHTML = (totals ? `<dl>${[[totals.records, 'record', 'records'], [totals.states, 'state or province', 'states and provinces'], [totals.contributors, 'contributor', 'contributors']].map(([n, one, more]) => `<div><dd>${F(n)}</dd><dt>${n === 1 ? one : more}</dt></div>`).join('')}</dl>` : '')
    + (verdicts.length ? `<ul>${verdicts.map(([look, title, more]) => `<li class="${look}"><b>${title}</b>${more ? `<small>${more}</small>` : ''}</li>`).join('')}</ul><small>DNA name check, from ${many(check.records, 'DNA-validated record')} on MycoMap.</small>` : '');
  const more = elsewhereLinks(elsewhere);
  if (more) box.insertAdjacentHTML('beforeend', `<p class="else"><small>Elsewhere on MycoMap</small>${more}</p>`);
}
/** The type record as a line of the list. */
function typeLine(v) {
  const same = exact.some(x => x.id === v.id), about = [capital((v.type_category || 'type').toLowerCase()), v.state || (v.country || '').split(',')[0].replace(/^USA: /, ''), /\d{4}/.exec(v.collected || '')?.[0]].filter(Boolean).join(', ');
  return { ...v, kind: true, exact: same, about: `${E(about)}. ${v.genbank ? `GenBank ${E(v.genbank)}` : recordName(v)}`,
    note: same ? '' : shorter(v) || (v.differences ? '' : 'One or more of the bases could not be read clearly. The rest are the same.') };
}
/** How many specimens with exactly these bases go by a name, its types aside. */
const withName = name => named.filter(v => v.name === name && !v.type).length;
/** What kind of type the records of a name are, their numbers, and MycoMap's specimens of that name. */
function typeWords(name) {
  const all = typed.filter(v => v.name === name), kinds = unique(all.map(v => (v.type_category || 'type').toLowerCase()));
  const ids = all.map(v => v.source !== 'genbank' && v.genbank ? `GenBank ${E(v.genbank)}` : recordName(v)).sort((a, b) => b.startsWith('GenBank') - a.startsWith('GenBank')).map((id, i) => i ? id.replace(/^GenBank /, '') : id), places = unique(all.map(v => v.state || (v.country || '').split(',')[0].replace(/^USA: /, '')));
  return `${E(capital(and(kinds)))}${places.length ? `, ${placeList(places.slice(0, 2), places.length - 2)}` : ''}. ${ids.slice(0, 2).join(', ')}${ids.length > 2 ? ` and ${F(ids.length - 2)} more` : ''}${withName(name) ? `. Also ${many(withName(name), 'MycoMap specimen')}` : ''}`;
}
const MOST_TIED = 4; // names of types shown in large letters when several have exactly these bases
/** The closest first (Stephen, 2026-12-28): types with exactly these bases, then MycoMap's specimens with them, named and then unnamed, then the nearest names. */
function specimenBand() {
  const region = s.region, part = s.complete ? region : `partial ${region}`, near = s.nearest_vouchers.filter(v => !types.some(x => x[0] === v.name)), main = names[0];
  const kept = unnamed.length, soft = !types.length && !main && !kept, first = nearest, unclear = typed[0]?.unclear;
  const lead = types.length ? { name: types[0][0], url: '', how: unclear ? `<b>100% identical</b> where the bases of this type could be read clearly` : `<b>100% identical</b>, ${types[0][1] === 1 ? 'a type record' : many(types[0][1], 'type record')} with exactly this ${part}`, about: `${typeWords(types[0][0])}. ` }
    : main ? { name: main[0], how: `<b>${many(main[1], 'specimen')}</b> ${main[1] === 1 ? 'has' : 'have'} exactly this ${part}`, of: named.find(v => v.name === main[0]), places: placesOf(main[0]).slice(0, 4).map(p => p[0] + (main[1] > 1 ? ` (${F(p[1])})` : '')), more: placesOf(main[0]).length - 4 }
    : first && { name: first.name, how: first.differences ? `<b>${identity(first)} identical</b>, ${apart(first)}, the closest of any type or specimen` : '<b>100% identical</b> where the bases could be read clearly, but the match is not exact', of: first, places: first.places, more: first.places && first.place_count - first.places.length, about: first.type ? `${typeLine(first).about}. ` : '' };
  const more100 = names.filter(([name], i) => types.length ? !types.some(x => x[0] === name) : i);
  const tied = types.length > 1 ? types.slice(0, MOST_TIED) : [], exactly = { exact: true, differences: 0, positions: [] };
  const lines = [
    ...types.slice(tied.length || 1).map(([name]) => ({ ...exactly, name, kind: true, about: typeWords(name) })),
    // The specimens of a type's name are told with the type.
    ...more100.slice(0, 12).map(([name, n]) => {
      const v = named.find(x => x.name === name), places = placesOf(name);
      return { ...exactly, name, url: n === 1 ? v.url : '', about: many(n, 'specimen') + (places.length ? `, ${placeList(places.slice(0, 2).map(p => p[0]), places.length - 2)}` : ''),
        note: others.has(name) ? stranger(name, v.order) : '' };
    }),
    ...(kept && (types.length || main) ? [{ ...exactly, unnamed: true, about: `${many(kept, 'MycoMap record')}${unnamedPlaces()}` }] : []),
    ...[...near.filter(v => !soft || v !== first).slice(0, 5).map(v => ({ ...v, url: v.specimens === 1 ? v.url : '', about: many(v.specimens, 'specimen') + (v.places.length ? `, ${placeList(v.places.slice(0, 2), v.place_count - 2)}` : ''),
      note: main && v.identity >= 97 && v.order && named[0].order && v.order !== orderOf(main[0]) ? stranger(v.name, v.order) : shorter(v) })),
    ...(s.nearest_type && !(soft && first === s.nearest_type) && !types.some(x => x[0] === s.nearest_type.name) ? [typeLine(s.nearest_type)] : [])]
      .sort((a, b) => (a.differences / (a.compared || 1)) - (b.differences / (b.compared || 1)) || !!b.kind - !!a.kind),
  ];
  const top = tied.length ? `<div class="lead tied"><div><ul>${tied.map(([name]) => `<li><p class="nm"><a href="${speciesPage(name)}">${styled(name)}</a><span class="tag">Type</span></p><p class="m">${typeWords(name)}</p></li>`).join('')}</ul><p class="how"><b>100% identical</b>. Types of ${many(types.length, 'name')} have exactly this ${part}, so it can’t tell ${types.length === 2 ? 'the two' : 'them'} apart.</p></div></div>`
    : !types.length && !main && kept ? `<div class="lead tied"><div><p class="nm">No confirmed name yet</p><p class="how"><b>100% identical</b>, ${many(kept, 'MycoMap record')} with exactly this ${part}</p><p class="m">${unnamedPlaces() ? `Collected in ${unnamedPlaces().slice(2)}. ` : ''}No name here is confirmed on MycoMap, or it stops above genus.</p></div></div>`
    : lead ? `<div class="lead"><div><p class="nm"><a href="${speciesPage(lead.name)}">${styled(lead.name)}</a>${types.length || soft && first.type ? '<span class="tag">Type</span>' : ''}<small id="author"></small></p><p class="how${soft ? ' soft' : ''}">${lead.how}</p><p class="m">${lead.about || ''}${groupsOf(lead.of) ? `${groupsOf(lead.of)}. ` : ''}${lead.places?.length ? `Collected in ${placeList(lead.places, lead.more)}. ` : ''}${soft ? `${shorter(first)} A neighbor, not a name for this sequence.` : ''}</p></div><aside id="species" data-name="${E(lead.name)}"><h3>${lead.name.includes(' ') ? 'This species' : 'This name'} on MycoMap</h3><div></div><a class="btn" href="${speciesPage(lead.name)}">Open its page on MycoMap.org</a></aside></div>`
    : `<p class="how">No named specimen is within 20% of this ${region}.</p>`;
  const told = more100.length - 12;
  return `<section id="specimens"><div class="in"><h2 style="margin-bottom:22px;font-size:22px">Closest specimens</h2>
${top}
${lines.length ? `<h3 style="margin-bottom:10px">Next closest</h3><ul class="nx">${lines.map(line).join('')}</ul>${told > 0 ? `<p class="note">${many(told, 'more name')} with exactly this ${part}, listed with the specimens below.</p>` : ''}<p class="note">Identical types come first, then identical MycoMap specimens, then the nearest names, each compared by its nearest specimen. The percentage is the share of compared bases that are the same. Marks on a line show where the bases differ from this sequence. Close species can share an ${region}, and a record can be wrong.</p>` : ''}
${flagged.length ? `<p class="note">${many(flagged.length, 'other record')} with these bases ${flagged.length === 1 ? 'is' : 'are'} flagged as a contaminant or as the wrong sequence, and left out here.</p>` : ''}
${names.length && kept ? `<p class="note">MycoMap records with no confirmed name are not on the map or in the counts. Their names are not validated, or stop above genus.</p>` : ''}
${listed.length ? `<h3 style="margin:38px 0 8px">The ${listed.length === 1 ? '' : `${F(listed.length)} `}${listed.every(v => v.name_counted) ? 'specimen' : 'record'}${listed.length === 1 ? '' : 's'} with exactly this ${part}</h3><ul id="vouchers" class="vt"></ul><button type="button" class="btn more" id="more-vouchers">Show 25 more</button>` : ''}${everyRecord()}</div></section>`;
}

/** Every MycoMap sequence with exactly these bases, with its number there and its specimen's record, those that count for nothing too. */
/** MycoMap's flags in words, as site/edition/set_aside.py puts them. One it adds later is shown as it is. */
const FLAGS = { low: 'few reads', wrong: 'wrong specimen', contaminant: 'non-target', review: 'needs review', firstspecies: 'first of its species', firstgenotype: 'first of its genotype', multigenotype: 'several genotypes' };
const flagsOf = v => v.flags.split(',').map(f => FLAGS[f.trim()] || f.trim()).join(', ');
const mmLink = v => `<a href="https://mycomap.org/sequences/${E(v.id.replace(/^MM/, ''))}">${E(v.id)}</a>`;
function everyRecord() {
  const every = s.vouchers.filter(v => v.source === 'mycomap'), all = every.filter(v => !v.likely_carryover), out = every.length - all.length;
  const carried = out ? `<p class="note">${many(out, 'non-target sequence')} with these bases ${out === 1 ? 'is' : 'are'} not listed, because ${out === 1 ? 'it' : 'they'} most likely came from another well of the same run.</p>` : '';
  return all.length ? `<details class="every"><summary>${all.length === 1 ? 'The MycoMap sequence' : `All ${F(all.length)} MycoMap sequences`} with exactly this ${s.complete ? s.region : `partial ${s.region}`}</summary><ul class="vt">${all.map(v => `<li class="v"><b>${mmLink(v)}</b><span>${styled(v.name)}</span><span>${link(v.url, recordName(v))}</span><span>${v.validated ? 'Validated' : 'Not validated'}${v.flags ? `<br><small>${E(capital(flagsOf(v)))}</small>` : ''}</span></li>`).join('')}</ul>${carried}</details>` : carried;
}

// ---------------------------------------------------------------- the other half of ITS, and what MycoMap set aside

let partnersShown = 10;
const outOf = (n, of) => `<b>${F(n)}</b> of ${F(of)}`;
/** One ITS1 or ITS2 that was read in the same consensus or GenBank record as this one. The counts of the two sources stand side by side. */
function partner(p, x) {
  const m = p.sources.mycomap, more = m.record_count - m.records.length, g = p.sources.genbank, onGenBank = g ? g.record_count + g.environmental : 0;
  const notes = [p.possible_join && `Neither half is like any other partner of the other one, so two strands may have joined in the lab.`, p.weak && !p.possible_join && `One ${m.specimens ? 'specimen' : g.record_count ? 'record' : 'environmental record'} only, so this link is weak.`, p.mixed && 'Holds mixed letters such as R or Y, so it isn’t one real copy.'].filter(Boolean);
  // A type's name is a confirmed one (Stephen, 2026-12-28). GenBank lists types first.
  const ofTypes = p.names.length || !g ? [] : unique(g.records.filter(r => r.type).map(r => r.name));
  const asWritten = p.names.length || !g ? [] : unique(g.records.map(r => r.name)).slice(0, 2);
  const typed = g?.types ? `, ${g.types === g.specimens ? '' : `${F(g.types)} of them `}${g.types === 1 ? 'a type' : 'types'}` : '';
  const count = (of, mm, gb, ofNamed, named) => [m.specimens && `${outOf(m.specimens, of(m))}<span class="w">${mm}</span>`, g?.specimens && `${outOf(g.specimens, ofNamed(g))}<span class="w">${named}</span>`, g?.record_count && `${outOf(g.record_count, of(g))}<span class="w">${gb}</span>`].filter(Boolean).join('') || `<span class="w">${many(g.environmental, 'environmental record')} on GenBank</span>`;
  return `<li class="pt${p.weak ? ' weak' : ''}"><div><a class="dm" href="/sequences/${p.id}?region=${x.region}">${short(p.id)}</a><span class="w">${p.names.length ? p.names.slice(0, 3).map(n => styled(n[0])).join(', ') + (p.name_count > 3 ? ` and ${many(p.name_count - 3, 'more name')}` : '') : ofTypes.length ? `Type${ofTypes.length === 1 ? '' : 's'} of ${ofTypes.length > 3 ? `${ofTypes.slice(0, 3).map(styled).join(', ')} and ${many(ofTypes.length - 3, 'more name')}` : and(ofTypes.map(styled))} on GenBank` : asWritten.length ? `No confirmed name. On GenBank as ${asWritten.map(styled).join(', ')}` : 'No confirmed name'}</span></div>
<div>${count(o => o.of_this, `${m.of_this === 1 ? 'specimen' : 'specimens'} with this ${s.region} ${m.specimens === 1 ? 'has' : 'have'} it`, `GenBank ${g?.of_this === 1 ? 'record' : 'records'} with both ${g?.record_count === 1 ? 'has' : 'have'} it`, o => o.specimens_of_this, `GenBank ${g?.specimens_of_this === 1 ? 'specimen' : 'specimens'} with both ${g?.specimens === 1 ? 'has' : 'have'} it${typed}`)}</div><div>${count(o => o.of_partner, `specimens with this ${x.region} have this ${s.region}`, `GenBank records with this ${x.region}`, o => o.specimens_of_partner, `GenBank specimens with this ${x.region}`)}</div>
<div>${p === x.partners[0] ? (x.partners.length > 1 ? 'The strongest' : 'The only one') : p.all_differences === null ? 'Over 20%' : p.all_differences ? many(p.all_differences, 'base') : 'Mixed letters only'}<span class="w">${p === x.partners[0] ? '' : 'different from the strongest'}</span></div>
<div>${p.samples ? `<b>${F(p.samples)}</b>` : 'None'}<span class="w">${p.samples ? `public ${p.samples === 1 ? 'sample' : 'samples'} hold this ${x.region}, in ${many(p.studies, 'study', 'studies')}` : `of the public samples holds this ${x.region}`}</span></div>
${notes.length ? `<small>${notes.join(' ')}</small>` : ''}<details><summary>${[m.record_count && many(m.record_count, 'MycoMap sequence'), onGenBank && many(onGenBank, 'GenBank record')].filter(Boolean).join(' and ')}</summary>${m.record_count ? '<ul>' : ''}${m.records.map(v => `<li>${mmLink(v)} <span>${link(v.url, recordName(v))}</span>${v.name ? `, ${styled(v.name)}` : ''}${v.flags ? ` <span class="tag">${E(capital(flagsOf(v)))}</span>` : ''}</li>`).join('')}${m.record_count ? '</ul>' : ''}${more > 0 ? `<p class="note">And ${F(more)} more. All are in the <a href="/downloads#mycomap">list of links</a>.</p>` : ''}${onGenBank ? `<ul>${g.records.map(r => `<li>${link(r.url, r.id)} <span>${styled(r.name)}</span>${r.voucher ? `, voucher ${E(r.voucher)}` : (r.culture || r.strain) && !r.name.includes(r.culture || r.strain) ? `, ${E(r.culture || r.strain)}` : ''}${r.current ? ` (now ${r.current.names.map(styled).join(' or ')} on MycoMap)` : ''}${gbTags(r)}</li>`).join('')}</ul>${onGenBank > g.records.length ? `<p class="note">And ${F(onGenBank - g.records.length)} more. All are in the <a href="/downloads#genbank">list of GenBank links</a>.</p>` : ''}` : ''}</details></li>`;
}
function linkedBand() {
  const x = s.linked;
  if (!x) return '';
  const m = x.sources.mycomap, g = x.sources.genbank, onGenBank = g ? g.records_with_this + g.environmental_with_this : 0, held = g ? g.records + g.environmental : 0;
  const left = m.left_out ? ` ${many(m.left_out, 'more sequence')} ${m.left_out === 1 ? 'holds' : 'hold'} both, but ${m.left_out === 1 ? 'is' : 'are'} not validated or ${m.left_out === 1 ? 'is' : 'are'} flagged as non-target or on the wrong specimen, and not counted.` : '';
  const why = { partial: `This ${s.region} stops before its end. Only whole ones are linked, because a cut-off one can fit several.`,
    no_specimen: onGenBank ? `No specimen on MycoMap has exactly this ${s.region}. ${many(onGenBank, 'GenBank record')} ${onGenBank === 1 ? 'has' : 'have'} it, but without a whole ${x.region}.` : `No specimen on MycoMap${g ? ' and no GenBank record' : ''} has exactly this ${s.region}, so no full-length sequence holds it yet. Most public reads hold only one of the two.`,
    no_full_length: `${many(m.specimens_with_this, 'validated specimen')} ${m.specimens_with_this === 1 ? 'has' : 'have'} this ${s.region}, but no sequence there also holds a whole ${x.region}.${left}`,
    left_out: `No counted sequence holds both.${left}` }[x.why_none];
  return `<section id="linked" class="cream"><div class="in"><h2>Linked ${x.region}</h2><p class="sub">${why || `The ${x.region} sequences read together with this ${s.region} in one MycoMap consensus sequence${g ? ' or one GenBank record' : ''}. ${and([m.specimens && `${many(m.specimens, 'validated specimen')} on MycoMap`, held && `${many(held, 'GenBank record')}${g.environmental ? ` (${g.records ? F(g.environmental) : g.environmental === 1 ? 'it is' : 'all'} environmental)` : ''}`].filter(Boolean))} ${m.specimens + held === 1 ? 'has' : 'have'} a whole one of each, with ${many(x.total, `different ${x.region}`, `different ${x.region}`)}${x.mixed || x.total_unmixed === x.total ? '' : `, ${F(x.total_unmixed)} of them without mixed letters`}.${g?.specimens ? ` The GenBank records name ${g.specimens === 1 ? 'one specimen or type' : `${F(g.specimens)} different specimens or types`}.` : ''}${left}`}</p>
${x.partners.length ? `<ul class="pts" id="partners"></ul><button type="button" class="btn more" id="more-partners"></button>${x.total > x.partners.length ? `<p class="note">The ${F(x.partners.length)} strongest of ${F(x.total)} are here. All are in the lists of <a href="/downloads#mycomap">MycoMap’s links</a>${g ? ' and <a href="/downloads#genbank">GenBank’s</a>' : ''}.</p>` : ''}<p class="note">A consensus is built from many molecules of one specimen.${g ? ' The two sources are counted apart, because some specimens are in both. A record of a specimen that MycoMap has isn’t taken as a second find.' : ''} Links are never chained: close species can share an ${x.region}, so two ${s.region} with the same one need not belong together.${g?.specimens ? ' A GenBank specimen is a voucher or type material that a record names, and several records of it count once.' : ''}${x.mixed ? ` This ${s.region} holds mixed letters such as R or Y itself, so it isn’t one real copy.` : ''}</p>` : ''}</div></section>`;
}
function drawPartners() {
  const all = s.linked?.partners || [];
  if (!all.length) return;
  $('partners').innerHTML = all.slice(0, partnersShown).map(p => partner(p, s.linked)).join('');
  $('more-partners').hidden = all.length <= partnersShown;
  $('more-partners').textContent = `Show ${Math.min(25, all.length - partnersShown)} more`;
}
const GENBANK_KINDS = { specimen: 'specimen', culture: 'culture', environmental: 'environmental DNA' };
const gbTags = r => [r.kind === 'environmental' && 'Environmental', r.flags === 'unverified' && 'Unverified by GenBank', r.flags === 'organism unverified' && 'Organism unverified by GenBank', r.type && 'Type material', r.complete === false && `Partial ${s.region}`].filter(Boolean).map(t => ` <span class="tag">${t}</span>`).join('');
let genbankShown = 10;
/** What MycoMap calls it today, where that is another name than the submitter's. */
const nowNamed = r => r.current ? `<br><small>Current name on MycoMap: ${r.current.names.map(styled).join(' or ')}</small>` : '';
/** The page of a specimen that MycoMap has too, from its key. */
const specimenLink = key => { const [site, n] = key.split(':'), url = { inat: `https://www.inaturalist.org/observations/${n}`, mo: `https://mushroomobserver.org/${n}` }[site]; return url ? `MycoMap has <a href="${E(url)}">this specimen</a> too, so it counts once.` : 'MycoMap has this specimen too, so it counts once.'; };
function gbRecord(r) {
  const p = r.paper, id = [['voucher', 'Voucher'], ['culture', 'Culture'], ['strain', 'Strain'], ['isolate', 'Isolate'], ['clone', 'Clone']].filter(([k]) => r[k]).slice(0, 2).map(([k, word]) => `${word} ${E(r[k])}`).join(', ');
  const where = [r.country && E(r.country), r.collected && E(r.collected)].filter(Boolean).join(', '), on = [r.host && `Host: ${E(r.host)}`, r.from && `From: ${E(r.from)}`].filter(Boolean).join('. ');
  const title = p && link(p.library_id || p.doi ? paperLink(p) : p.pubmed ? `https://pubmed.ncbi.nlm.nih.gov/${p.pubmed}` : '', E(p.title));
  return `<li class="v"><b>${link(r.url, r.id)}${r.kind in GENBANK_KINDS ? `<br><small>${capital(GENBANK_KINDS[r.kind])}</small>` : ''}</b><span>${styled(r.name)}${gbTags(r)}${nowNamed(r)}${id ? `<br><small>${id}</small>` : ''}${r.specimen ? `<br><small>${specimenLink(r.specimen)}</small>` : ''}</span><span>${where || 'Place not stated'}${on ? `<br><small>${on}</small>` : ''}</span><span><small>${title ? `${title}${p.journal ? `. ${E(p.journal)}` : ' (not published when it was sent in)'}` : 'No paper named'}</small></span></li>`;
}
/** GenBank's records with exactly these bases. They are in no count of samples or studies, and the names are only what the submitters wrote. */
function genbankBand() {
  const g = s.genbank, sets = g?.sets?.total || 0;
  if (!g || !(g.records + g.environmental + sets)) return '';
  const own = g.listed.filter(r => r.kind !== 'environmental'), mixed = g.listed.filter(r => r.kind === 'environmental'), all = [g.records && many(g.records, 'record'), g.environmental && many(g.environmental, 'environmental record'), sets && many(sets, 'bulk amplicon set')].filter(Boolean);
  const rest = (n, shown) => n > shown ? `<p class="note">The first ${F(shown)} are here. All are in the <a href="/downloads#genbank">list of GenBank records</a>.</p>` : '';
  return `<section id="genbank"><div class="in"><h2>On GenBank</h2><p class="sub">${capital(and(all))} ${g.records + g.environmental + sets === 1 ? 'has' : 'have'} exactly this ${LOCI.region(s.region)}. ${g.records + g.environmental ? 'Each name is what the submitter wrote, with MycoMap’s current name beside it where that differs. Neither names this sequence, and GenBank records' : 'Bulk sets'} are never added to the counts of public samples.</p>
${own.length ? `<ul class="vt gb" id="gb-records"></ul><button type="button" class="btn more" id="more-genbank"></button>${rest(g.records, own.length)}` : ''}
${g.environmental ? `<details class="every"><summary>${capital(many(g.environmental, 'environmental record'))}</summary><p class="note">DNA from soil, roots, air or another mixture, not from a specimen or a culture. Their names were often given by a computer, from the closest match at the time, and can be wrong.</p>${mixed.length ? `<ul class="vt gb">${mixed.map(gbRecord).join('')}</ul>` : ''}${rest(g.environmental, mixed.length)}</details>` : ''}
${sets ? `<details class="every"><summary>${capital(many(sets, 'bulk amplicon set'))}</summary><p class="note">A set lists the different sequences that one study reported, without samples or read counts. So it shows that a sequence was found, but not where in the study or how often. Some of these studies may also be among the public samples.</p><ul class="vt gb">${g.sets.listed.map(gbRecord).join('')}</ul></details>` : ''}</div></section>`;
}
function drawGenBank() {
  if (!$('gb-records')) return;
  const own = s.genbank.listed.filter(r => r.kind !== 'environmental');
  $('gb-records').innerHTML = own.slice(0, genbankShown).map(gbRecord).join('');
  $('more-genbank').hidden = own.length <= genbankShown;
  $('more-genbank').textContent = `Show ${Math.min(25, own.length - genbankShown)} more`;
}
/** What cleaning the raw reads of specimens found: variants of the specimens themselves, and other organisms that were with them. It is in no other count. */
const EVIDENCE = { kept: '', doubtful: 'Close to a far commoner sequence of the well, so it may be an error', error: 'Likely a read error of a commoner sequence', joined: 'Looks like two sequences of the well, joined in the lab' };
function readsBand() {
  const x = s.specimen_reads;
  if (!x?.total) return '';
  const { own, found_with: other, not_sorted: rest, read_together: pairs, tentative } = x, called = n => many(n, 'specimen');
  const where = f => [f.run, f.plate && `plate ${f.plate}`, f.well && `well ${f.well}`].filter(Boolean).join(', ');
  const elsewhere = f => f.belongs === 'own' || !f.other_wells_of_run ? '' : `<br><small>Also in ${many(f.other_wells_of_run, 'other well')} of the run${f.control_wells_of_run ? `, ${F(f.control_wells_of_run)} of them empty or a control` : ''}</small>`;
  const row = f => `<li class="v"><b>${link(f.url, recordName(f))}</b><span>${f.name ? styled(f.name) : 'No confirmed name'}${f.place ? `<br><small>${E(f.place)}</small>` : ''}</span><span>${many(f.reads, 'read')}${f.percent_different === null ? '' : f.percent_different ? `, ${f.percent_different}% from its validated sequence` : ', agrees with its validated sequence'}${EVIDENCE[f.evidence] ? `<br><small>${EVIDENCE[f.evidence]}</small>` : ''}${f.possible_stray ? '<br><small>Possible stray: another well of the run has this as its main sequence</small>' : ''}${elsewhere(f)}</span><span><small>${E(where(f))}</small><br><button type="button" class="in-well" data-well="${E(f.id)}" aria-expanded="false">All that its reads hold</button></span></li>`;
  const list = (part, title) => `<details class="every"><summary>${title}</summary><ul class="vt set">${part.finds.map(row).join('')}</ul>${part.total > part.finds.length ? `<p class="note">The first ${F(part.finds.length)} of ${F(part.total)} are here. All are in the <a href="/downloads#mycomap">list of raw read finds</a>.</p>` : ''}</details>`;
  const doubts = part => part.doubtful_specimens ? ` In ${called(part.doubtful_specimens)}${part.specimens ? ' more' : ''} it is probably an error, and not counted.` : '';
  const hosts = other.hosts.map(([n, k]) => `${styled(n)}${k > 1 ? ` (${F(k)})` : ''}`);
  const name = tentative && (tentative.name ? `Its tentative name is <b>${styled(tentative.name)}</b>${tentative.level === 'species' ? '' : `, to ${E(tentative.level)} only`}, because ${E(tentative.why)}.` : `It has no tentative name, because ${E(tentative.why)}.`);
  const strays = other.possible_strays ? ` In ${called(other.possible_strays)} it may be a stray from another well.` : '';
  const again = !other.specimens ? '' : other.runs_without_strays > 1 ? ` ${F(other.runs_without_strays)} separate runs show it where no other well could have given it.` : ' No second run shows it yet, so it is a lead and not a pattern.';
  return `<section id="reads"><div class="in"><h2>In the raw reads of specimens</h2><p class="sub">The reads behind MycoMap’s sequences, cleaned one specimen at a time. These finds are in none of the other counts on this page. Saved files hold only some of a well’s reads, so the numbers of reads are not shares of a specimen.</p>
${own.total ? `<h3>A variant of the specimen itself</h3><p>${own.specimens ? `${called(own.specimens)} ${own.specimens === 1 ? 'holds' : 'hold'} it, within 3% of the specimen’s validated sequence.${own.specimens === 1 ? ' Seen in one specimen, so not yet confirmed.' : ''}` : ''}${doubts(own)}</p>${list(own, `${called(own.specimens + own.doubtful_specimens)} with it as a variant`)}` : ''}
${other.total ? `<h3>Found with specimens</h3><p>${other.specimens ? `It was in the reads of ${called(other.specimens)} and is over 10% from ${other.specimens === 1 ? 'its' : 'their'} validated sequence, so it is another organism${hosts.length ? `. ${other.specimens === 1 ? 'The specimen is' : 'The specimens are'} ${hosts.slice(0, 6).join(', ')}${other.host_count > 6 ? ` and ${many(other.host_count - 6, 'more name')}` : ''}` : ''}.${again}${strays}` : ''}${doubts(other)} ${name || ''} It says nothing about the specimen’s own name, and is no proof that the two live together. What most likely came from another well of the run is left out.</p>${list(other, `${called(other.specimens + other.doubtful_specimens)} it was found with`)}` : ''}
${rest.total ? `<h3>Not sorted</h3><p>In ${called(rest.specimens + rest.doubtful_specimens)} it can’t be told whether it is the specimen’s own: the specimen has no validated sequence of this region, or it is 3% to 10% from it.${other.total ? '' : ` ${name || ''}`}</p>${list(rest, `${called(rest.specimens + rest.doubtful_specimens)} not sorted`)}` : ''}
${pairs.total ? `<h3>${pairs.region} on the same reads</h3><p class="note">One read holds both, which is stronger evidence than a consensus. Two strands can still join in the lab, so few reads are weak evidence.</p><ul class="vt set">${pairs.partners.map(p => `<li class="v"><b><a class="dm" href="/sequences/${p.id}?region=${pairs.region}">${short(p.id)}</a></b><span>${many(p.reads, 'read')}</span><span>${[p.specimens_own && `Both are the specimen’s own in ${called(p.specimens_own)}`, p.specimens_found_with && `Both were found with ${called(p.specimens_found_with)}`, p.specimens_unclear && `Not sorted in ${called(p.specimens_unclear)}`].filter(Boolean).join('<br>')}</span><span></span></li>`).join('')}</ul>${pairs.total > pairs.partners.length ? `<p class="note">The first ${F(pairs.partners.length)} of ${F(pairs.total)} are here.</p>` : ''}` : ''}</div></section>`;
}
/** Lists everything that the reads of a specimen hold, under the row whose button was pressed. */
async function showWell(button) {
  const row = button.closest('li'), open = row.nextElementSibling;
  if (open?.classList.contains('whole-well')) {
    open.remove();
    return button.setAttribute('aria-expanded', 'false');
  }
  button.disabled = true;
  const answer = await fetch(`/api/v1/vouchers/${encodeURIComponent(button.dataset.well)}/reads`).then(r => r.ok ? r.json() : null).catch(() => null);
  button.disabled = false;
  const kinds = [['own', 'Variants of the specimen itself'], ['other', 'Found with it'], ['unclear', 'Not clear whose'], ['unsorted', 'Not sorted, without a validated sequence to compare']];
  const line = f => `<li><a class="dm" href="/sequences/${f.id}?region=${f.region}">${short(f.id)}</a> ${f.region}, ${many(f.reads, 'read')}${f.tentative_name ? `, tentatively ${styled(f.tentative_name)}` : f.group ? `, ${E(f.group === 'unclear' ? 'group unclear' : f.group)}` : ''}${f.possible_stray ? ', possible stray' : ''}</li>`;
  const well = w => {
    const kept = w.finds.filter(f => f.evidence === 'kept'), rest = w.finds.length - kept.length;
    return kinds.map(([k, title]) => [title, kept.filter(f => f.belongs === k)]).filter(([, l]) => l.length).map(([title, l]) => `<p><b>${title}</b></p><ul>${l.map(line).join('')}</ul>`).join('') + (rest ? `<p class="note">And ${many(rest, 'likely error')} of these.</p>` : '');
  };
  row.insertAdjacentHTML('afterend', `<li class="whole-well">${answer ? answer.wells.map(well).join('') : '<p>That could not be loaded. Try again in a moment.</p>'}</li>`);
  button.setAttribute('aria-expanded', 'true');
}
/** A closed list of what MycoMap's curators set aside. It is in no count, name or link. DNA on the wrong specimen gets nothing of that specimen's. */
function asideBand() {
  const x = s.set_aside;
  if (!x?.total) return '';
  const where = r => [r.run, r.plate && `plate ${r.plate}`, r.well && `well ${r.well}`].filter(Boolean).join(', ');
  const row = r => `<li class="v"><b>${mmLink(r)}</b><span>${E(capital(r.reasons.join(', '))) || 'No reason given'}<br><small>${r.reads ? many(r.reads, 'read') : 'Reads not stated'}</small></span>
<span>${E(capital(r.relation))} ${r.observation ? link(r.observation_url, recordName({ id: r.id, observation: r.observation })) : 'no specimen'}${r.name ? `<br><small>Labeled ${styled(r.name)}</small>` : ''}${r.same_dna_on?.length ? `<br><small>The same DNA is on ${r.same_dna_on.map(v => `${link(v.url, recordName(v))}${v.name ? `, ${styled(v.name)}` : ''}`).join('; ')}</small>` : ''}</span><span><small>${E(where(r)) || 'Run not stated'}</small></span></li>`;
  return `<section id="aside"><div class="in"><details class="every"><summary>Set aside on MycoMap (${F(x.total)})</summary><p class="note">MycoMap’s curators took ${x.total === 1 ? 'this sequence' : 'these sequences'} out of its collection. The bases are exactly the same as here. ${x.total === 1 ? 'It is' : 'They are'} in none of the counts, names, maps or links on this site. A search finds ${x.total === 1 ? 'it' : 'them'} unless the only one was read once. Few reads are weak evidence. Where a sequence was on the wrong specimen, that specimen’s name, place and date say nothing about this DNA.</p><ul class="vt set">${x.records.map(row).join('')}</ul>${x.total > x.records.length ? `<p class="note">The first ${F(x.records.length)} are here. All are in the <a href="/downloads#mycomap">list of what was set aside</a>.</p>` : ''}</details></div></section>`;
}

/** 18S and 28S: MycoMap's specimens are ITS only, so there is no specimen to compare, and other organisms have these genes too. */
const isITS = () => LOCI.of(s.region) === 'ITS';
// GenBank's records here are all filed under fungi, but its bulk sets are lists from soil, roots and the like.
const ONLY_GENBANK = s => s.genbank.records ? 'Filed as a fungus on GenBank' : 'Only in GenBank’s bulk sets, not checked for being a fungus';
const FUNGAL = {
  fungal: ['Likely a fungus', 'Its closest named reference is a fungus, clearly closer than any other organism.'],
  unclear: ['May not be a fungus', 'Fungi and other organisms are about equally close, or nothing named is close.'],
  'not fungal': ['Likely not a fungus', 'Its closest named reference is an animal, plant, alga or another organism, clearly closer than any fungus.'],
};
function kindBand() {
  const [title, why] = FUNGAL[s.fungal] || (s.only_genbank ? [ONLY_GENBANK(s), `${s.genbank.records ? 'That is what the submitters said.' : 'A bulk set can hold plants, bacteria and other organisms beside fungi.'} DataMine compares only the sequences of public samples with named references.`] : null) || ['Not checked against named references', 'This edition doesn’t say whether it is a fungus.'];
  return `<section id="specimens"><div class="in"><h2 style="margin-bottom:22px;font-size:22px">Is it a fungus?</h2><div class="lead"><div><p class="how">${title}</p><p class="m">${why}${s.fungal ? ' This is a prediction from public reference sequences, not a name.' : ''}</p></div></div>
<p class="note">Primers for ${LOCI.of(s.region)} also pick up animals, plants and protists. The specimens on MycoMap are sequenced for ITS, which can’t be compared with ${LOCI.of(s.region)}, so no specimen is shown. ${LOCI.of(s.region)} changes slowly, and different species often share exactly the same ${LOCI.region(s.region)}.</p></div></section>`;
}

// ---------------------------------------------------------------- the other bands

/** Which institutions sent the studies in, as the end of a phrase. Empty for one study, or when the archive names none. */
const sentBy = c => c.studies === 1 || !c.institutions ? '' : c.institutions > 1 ? `from ${many(c.institutions, 'institution')}` : c.studies_without_institution ? 'from one known institution' : 'all from one institution';
function hero() {
  const c = s.counts, region = LOCI.region(s.region), near = nearest, one = c.studies === 1, part = s.complete ? region : `partial ${region}`;
  const places = unique(s.samples.map(r => r.state)).length, lost = s.samples.filter(r => !r.map).length, mapped = listed.filter(v => v.map).length;
  const alike = names.filter(x => !others.has(x[0])), strange = named.length - alike.reduce((n, x) => n + x[1], 0), hidden = [lost && many(lost, 'sample'), listed.length > mapped && many(listed.length - mapped, 'specimen')].filter(Boolean);
  const say = !isITS() ? `${FUNGAL[s.fungal]?.[0] || (s.only_genbank ? ONLY_GENBANK(s) : 'Not yet checked for being a fungus')}${s.fungal ? ', by its closest named references' : ''}. ${LOCI.of(s.region)} often can’t tell close species apart.${s.also_in?.length ? ` The same bases are also a whole ${and(s.also_in.map(x => `<a href="/sequences/${s.id}?region=${x}">${LOCI.region(x)}</a>`))}, counted apart.` : ''}`
    : strange && alike.length === 1 ? `The specimens with exactly this ${part} are ${styled(names[0][0])}, apart from ${many(strange, 'record')} of another kind of fungus.` : names.length > 1 ? `Specimens with exactly this ${part} go by ${names.length === 2 ? 'two names' : many(names.length, 'name')}, mostly ${styled(names[0][0])}.`
    : names.length ? `${named.length === 1 ? 'The one specimen' : 'Every named specimen'} with exactly this ${part} is ${styled(names[0][0])}.`
      : unnamed.length && !types.length ? `${many(unnamed.length, 'MycoMap record')} ${unnamed.length === 1 ? 'has' : 'have'} exactly this ${part}, with no confirmed name yet.${near ? ` The nearest name is ${styled(near.name)}, a neighbor and not a name for this sequence.` : ''}`
      : types.length ? `No MycoMap specimen with a confirmed name has ${typed[0].unclear ? 'exactly these bases' : 'it'}.` : `No named specimen has exactly this ${part}.${near ? ` The nearest is ${styled(near.name)}, a neighbor and not a name for this sequence.` : ''}`;
  const typeNames = some => types.length > some ? `${types.slice(0, some).map(x => styled(x[0])).join(', ')} and ${many(types.length - some, 'more name')}` : and(types.map(x => styled(x[0])));
  const ofTypes = isITS() && types.length ? `The type${types.length === 1 ? '' : 's'} of ${typeNames(3)} ${typed[0].unclear ? `matches this ${part} wherever its bases could be read clearly` : `${types.length === 1 ? 'has' : 'have'} exactly this ${part}`}. ` : '';
  // The band about its ecology says the same in larger letters, where there is one.
  const other = isITS() && !names.length && !s.ecology?.may_not_be_a_fungus && LOCI.other(s.group);
  const facts = [
    ...(c.samples ? [['where', F(c.samples), false, c.samples === 1 ? 'sample has it' : 'samples have it', `of ${F(c.samples_checked)} checked${places ? `, in ${many(places, 'state or province', 'states and provinces')}` : ''}`]] : []),
    ...(c.samples ? [['evidence', F(c.studies), one, one ? 'study, not yet replicated' : 'separate studies found it', `${sentBy(c) && `${sentBy(c)}, `}${many(c.reads, 'read')} in all`]] : []),
    ...(!isITS() && s.only_genbank ? [] : [!isITS() ? ['specimens', { fungal: 'Yes', unclear: 'Unclear', 'not fungal': 'No' }[s.fungal] || '–', s.fungal !== 'fungal', 'likely a fungus', 'by its closest named references'] : types.length ? ['specimens', typed[0].unclear ? '100%' : 'Exact', false, `match to ${many(typed.length, 'type record')}`, typeNames(2)] : !names.length && unnamed.length ? ['specimens', 'Exact', true, `match to ${many(unnamed.length, 'MycoMap record')}`, 'no confirmed name yet'] : ['specimens', names.length ? 'Exact' : near ? `${near.identity}%` : 'None', !names.length, names.length ? `match to ${many(alike.length === 1 ? names[0][1] : named.length, 'specimen')}` : near ? `similar to the closest ${near.type ? 'type' : 'specimen'}` : 'close among the specimens', names.length ? styled(names[0][0]) : near ? styled(near.name) : 'within 20%']]),
  ];
  return `<div class="hero"><div class="in"><div><p class="kind"><a href="/search">Sequences</a> › ${region}, ${many(s.length, 'base')}${s.complete ? '' : ', partial'}</p><h1>${short(s.id)}</h1><p class="say">${other ? `<b>${other}</b>, by the named references it is closest to. That is a prediction. DataMine keeps DNA of every kind that these studies read. ` : ''}${ofTypes}${say}</p>${s.only_set_aside ? '<p class="say">MycoMap’s curators set aside every sequence with these bases, and no public sample searched so far has them. <a href="#aside">Why</a></p>' : ''}${s.only_specimen_reads ? '<p class="say">So far it is known only from the <a href="#reads">raw reads of MycoMap specimens</a>. No public sample searched has it, and no specimen’s own sequence is exactly this.</p>' : ''}${s.only_genbank ? `<p class="say">So far only <a href="#genbank">GenBank</a> ${s.specimen_reads?.total ? 'and the <a href="#reads">raw reads of MycoMap specimens</a> have exactly these bases. No specimen’s own sequence has them, and they' : `has exactly these bases. ${isITS() ? 'No specimen on MycoMap has them, and they' : 'They'}`} are not among the sequences read at least twice in the public samples searched so far.</p>` : ''}${s.complete ? '' : '<p class="say">The sequence stops before the end of the region, so it can fit more than one full sequence.</p>'}
${['suspected', 'disputed'].includes(s.checks.chimera?.result) && s.checks.chimera.explained * 2 >= s.checks.chimera.studies ? `<p class="say">It is flagged as a <a href="#evidence">${s.checks.chimera.result} chimera</a>: two sequences that may have been joined by accident in the lab.</p>` : ''}
<div class="facts">${facts.map(([to, value, soft, strong, note]) => `<a href="#${to}"><b${soft ? ' class="soft"' : ''}>${value}</b><span><strong>${strong}</strong>${note}</span></a>`).join('')}${c.samples ? '' : `<a class="less" href="/methods"><b>Not found yet</b><span>in public samples. Only ${F(c.samples_checked)}${total ? ` of ${F(total)}` : ''} have been checked so far.</span></a>`}</div>
<div class="tip"><div class="cap">${[c.samples && ['noed', '', s.samples.length - lost, `eDNA ${s.samples.length - lost === 1 ? 'sample' : 'samples'}`], mapped && ['nosp', ' class="s"', mapped, mapped === 1 ? 'specimen' : 'specimens']].filter(Boolean).map(([hide, look, n, word]) => `<label><input type="checkbox" data-hide="${hide}" checked><span><i${look}></i><b>${F(n)}</b> ${word}</span></label>`).join('')}<label><input type="checkbox" data-hide="hide" checked><span><i class="o"></i>Checked, not found yet</span></label></div>
<p id="spot" aria-live="polite">${c.samples && mapped ? 'Select a dot or a diamond to see what it is. Larger dots hold a larger share of the reads.' : c.samples ? 'Select a green dot to see its sample. Larger dots hold a larger share of the reads.' : mapped ? 'Select a diamond to see its specimen.' : 'The map shows the samples checked so far. They are a small part of the public data.'}${hidden.length ? ` Not on the map: ${and(hidden)}, without a usable location.` : ''}</p></div></div>
<figure><svg id="map" viewBox="-380 -75 1680 2015" role="group" aria-describedby="spot" aria-label="Map of the samples checked in the Americas, Oceania and Antarctica, with those holding this sequence filled in, and of the specimens with exactly these bases"></svg></figure></div></div>`;
}
const jump = () => `<nav class="jump" aria-label="On this page"><div class="in">${[...(s.counts.samples ? [['where', 'Where'], ...(s.ecology?.predicted && !s.ecology.may_not_be_a_fungus ? [['lifestyle', 'Lifestyle']] : []), ['evidence', 'Evidence']] : []), ['specimens', isITS() ? 'Closest specimens' : 'Is it a fungus?'], ...(s.linked ? [['linked', `Linked ${s.linked.region}`]] : []), ...(s.specimen_reads?.total ? [['reads', 'Raw reads']] : []), ...(genbankBand() ? [['genbank', 'GenBank']] : []), ...(s.counts.samples ? [['studies', 'Studies and papers'], ['samples', 'Samples']] : []), ['similar', 'Similar sequences'], ['use', 'Use this data']].map(([to, label]) => `<a href="#${to}">${label}</a>`).join('')}</div></nav>`;

const whereBand = () => `<section id="where"><div class="in"><div class="top"><div><h2>${s.counts.studies === 1 ? 'Where it turned up' : 'Where it turns up most'}</h2><p class="sub">The share of checked samples of each kind that have this sequence. Select a row to filter the map and the sample list. Gray bars rest on fewer than 20 samples.</p></div></div><div class="two"><div><h3 style="margin-bottom:10px">What was sampled</h3><div id="groups"></div></div><div><h3 style="margin-bottom:10px">Habitat</h3><div id="habitats"></div></div></div></div></section>`;

const mark = (fill, path, ring) => `<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="${ring ? 10 : 11}" ${ring ? 'fill="none" stroke="#cbb9a6" stroke-width="2" stroke-dasharray="4 3"' : `fill="${fill}"`}/>${path}</svg>`;
const GOOD = mark('#96c43f', '<path d="M7 12.5l3.4 3.4L17 9" fill="none" stroke="#2f241b" stroke-width="2.4"/>'), LOOK = mark('#f0b95a', '<path d="M12 6v7.5M12 16.5v1.6" stroke="#2f241b" stroke-width="2.6"/>'), UNKNOWN = mark('', '', true);
/** What the chimera test says (site/web/pages/chimeras.html): its icon, title and text. */
function chimera() {
  const c = s.checks.chimera, how = '<a href="/methods/chimeras">How chimeras are found</a>';
  if (!isITS()) return [UNKNOWN, 'Not checked for chimeras', `The test hasn’t been tried on ${LOCI.of(s.region)}.`];
  if (!s.complete) return [UNKNOWN, 'Not checked for chimeras', `Only sequences read from end to end are tested. ${how}.`];
  if (!c) return [UNKNOWN, 'Not checked for chimeras', `This edition has no result for it. ${how}.`];
  if (c.result === 'not testable') return [UNKNOWN, 'Can’t be checked for chimeras', `Only Nanopore runs have it. Nearly every raw read there is unique, so there are no copies to compare. ${how}.`];
  if (c.result === 'not flagged') return [GOOD, 'Not flagged as a chimera', `No two more common sequences in its samples could be joined to make it, or one is within 2 bases of it, which is too close to call. This is not proof that it is real. ${how}.`];
  const named = p => p.has_page ? `<a href="/sequences/${p.id}?region=${s.region}">${short(p.id)}</a>` : `${short(p.id)} (not in the search, so it has no page)`, [a, b] = c.parents;
  const made = `In ${c.explained === c.studies ? c.studies === 1 ? 'the one study' : `all ${F(c.studies)} studies` : `${F(c.explained)} of ${many(c.studies, 'study', 'studies')}`} tested, two more common sequences could be joined to make ${c.copy_of ? `a sequence one base from it` : 'it'}. In run ${E(c.run)} they are ${named(a)} and ${named(b)}, with ${F(a.reads)} and ${many(b.reads, 'read')} against its ${F(c.reads)}.`;
  // Studies where the two are there but don't explain it.
  const rest = c.studies - c.explained - c.without_parents, unclear = rest ? ` In ${rest === 1 ? 'one other study' : `${F(rest)} others`}, possible parents are there but aren’t twice as common, or are too close to it to call.` : '';
  const few = c.explained < c.studies ? ` in ${F(c.explained)} of ${F(c.studies)} studies` : '';
  const [icon, title, but] = {
    suspected: [LOOK, `Suspected chimera${few}`, 'It could still be real.'],
    disputed: [LOOK, 'Disputed chimera', 'But one study has it without any possible parents, so it may be real.'],
    'seen without parents': [GOOD, 'Looks like a chimera, but cleared', `But ${F(c.without_parents)} studies have it without any possible parents.`],
    'matches specimens': [GOOD, 'Looks like a chimera, but matches specimens', `But ${many(c.specimens, 'specimen')} on MycoMap ${c.specimens === 1 ? 'has' : 'have'} exactly these bases.`],
  }[c.result];
  return [icon, title, `${made}${unclear} ${but} No count is changed. ${how}.`];
}
function evidenceBand() {
  const c = s.counts, k = s.checks, one = c.studies === 1, bins = checked.found_by_studies, total = bins.reduce((n, b) => n + b[2], 0);
  const mine = bins.findIndex(([lo, hi]) => c.studies >= lo && (hi === null || c.studies <= hi)), asMany = bins.slice(mine).reduce((n, b) => n + b[2], 0) / total, tallest = Math.log10(Math.max(...bins.map(b => b[2])));
  const single = s.samples.filter(r => r.reads === 1).length, years = unique(s.samples.map(year)).sort();
  const share = v => v >= .01 ? percent(v) : v >= .0001 ? `${(100 * v).toFixed(v >= .001 ? 1 : 2)}%` : '<0.01%', blanks = k.negative_controls, mocks = k.mock_communities;
  const check = (icon, title, text) => `<li>${icon}<b>${title}</b><small>${text}</small></li>`;
  const e = k.likely_error, times = e && Math.floor(e.neighbour_reads / e.reads);
  // Null when the edition can't say, or the sequence was not whole.
  const flag = !isITS() ? check(UNKNOWN, 'Not checked for machine errors', `The rule that flags likely one-base errors in ITS hasn’t been tested on ${LOCI.of(s.region)}.`) : e === null || e === undefined ? '' : e ? check(LOOK, 'Likely a one-base machine error', `<a href="/sequences/${e.neighbour}?region=${s.region}">${short(e.neighbour)}</a>, one base away, has ${F(times)} times as many reads over all samples. It could still be a real close relative.`)
    : check(GOOD, 'Not flagged as a likely machine error', 'No sequence one base away has 200 times as many reads over all samples.');
  return `<section id="evidence" class="dark"><div class="in ev"><div><h2>${one ? 'One study so far' : `Found by ${F(c.studies)} separate studies${sentBy(c) && ` ${sentBy(c)}`}`}</h2>
<p class="sub">${one ? 'It stays on record, and gains support if another study finds the same sequence. Most sequences here have been seen by one study.' : `Only ${asMany < .001 ? `about ${Math.max(1, Math.round(asMany * 1e4))} in 10,000` : percent(asMany)} of the ${F(total)} ${LOCI.region(s.region)} sequences here were found by ${bins[mine][0]} or more studies.`}</p>
<div class="cols" role="img" aria-label="Share of all sequences by the number of studies that found them: ${bins.map(b => `${b[0]}${b[1] === null ? ' or more' : b[1] === b[0] ? '' : ` to ${b[1]}`}, ${share(b[2] / total)}`).join('; ')}">${bins.map((b, i) => `<div class="${i === mine ? 'me' : ''}"><span>${share(b[2] / total)}</span><i style="height:${b[2] ? Math.max(3, Math.round(170 * Math.log10(b[2]) / tallest)) : 0}px"></i><u>${b[0] === b[1] ? b[0] : b[1] === null ? `${b[0]}+` : `${b[0]}–${b[1]}`}</u></div>`).join('')}</div>
<p class="sub" style="font-size:14px">Number of studies that found a sequence, and the share of all sequences that is. Column heights are on a log scale. This one is green.</p></div>
<div><h3 style="margin-bottom:12px">Checks</h3><ul class="chk">
${flag}
${check(...chimera())}
${k.possible_copying_error === null ? '' : check(k.possible_copying_error ? LOOK : GOOD, k.possible_copying_error ? `Could be a copying error in ${many(k.possible_copying_error, 'sample')}` : 'No sign of a copying error', `${k.possible_copying_error ? 'There, a' : 'No'} repeated sequence one base away has 10 times as many reads.`)}
${check(single > c.samples * .4 ? LOOK : GOOD, single && c.samples === 1 ? 'Only a single read' : single ? `A single read in ${F(single)} of ${many(c.samples, 'sample')}` : 'More than one read in every sample', `Highest share of a sample: ${percent(s.samples[0].share)} of its ${LOCI.region(s.region)} reads.`)}
${check(blanks ? LOOK : UNKNOWN, blanks ? `Also in ${F(blanks)} of ${many(checked.negative_controls, 'negative control')}` : `In none of the ${many(checked.negative_controls, 'negative control')}`, `${blanks ? 'It could be a lab contaminant in some studies.' : `Only ${F(checked.negative_controls)} could be read, so this is a weak check.`}${mocks ? ` It is also in ${F(mocks)} of ${F(checked.mock_communities)} mock communities, which are known mixtures made in a laboratory.` : ''}`)}
${check(c.institutions > 1 ? GOOD : LOOK, c.institutions ? `Sent in by ${many(c.institutions, 'institution')}` : 'Institution not stated', `${c.institutions && c.studies_without_institution ? `${many(c.studies_without_institution, 'study does', 'studies do')} not state one. ` : ''}${years.length ? `Collected ${years.length === 1 ? `in ${years[0]}` : `${years[0]} to ${years.at(-1)}`}` : 'Collection years not stated'}, on ${many(unique(s.samples.map(r => r.instrument)).length, 'sequencer model')}. Studies can share a lab or a contaminant, so many studies is support, not proof.${s.studies.some(x => x.id.startsWith('NEON-')) ? ' Each NEON site counts as a study, although all sites share one lab process. NEON counts as one institution.' : ''}`)}
</ul></div></div></section>`;
}

function studiesBand() {
  const all = unique(s.studies.flatMap(x => x.papers.map(p => p.doi))).length, inLibrary = unique(s.studies.flatMap(x => x.papers.filter(p => p.library_id).map(p => p.doi))).length;
  return `<section id="studies" class="cream"><div class="in"><div class="top"><div><h2>Studies and papers</h2><p class="sub">${s.studies.length === 1 ? 'The study that found this sequence, and what it published.' : `The ${F(s.studies.length)} studies that found this sequence, and what they published.`}</p></div><a class="lib" href="https://library.mycomap.org"><img src="/assets/library-logo.png" alt=""><span><b><span>MycoMap</span> Library</b>${inLibrary ? `${F(inLibrary)} of ${all === 1 ? 'this' : 'these'} ${many(all, 'paper')} ${inLibrary === 1 ? 'opens' : 'open'} there` : 'Our separate site for fungus literature'}</span></a></div><div class="chips" id="chips"></div><div id="studies-list"></div><button type="button" class="btn more" id="more-studies"></button></div></section>`;
}
const samplesBand = () => `<section id="samples"><div class="in"><h2>Samples</h2><div style="margin-top:22px"><div class="fil" id="fil"></div><div class="find"><label for="q">Search these samples<input type="search" id="q" placeholder="A study, author, host or accession" autocomplete="off"></label><label for="sort">Sort by<select id="sort"><option value="">Share of reads</option><option value="new">Newest</option><option value="place">Place</option></select></label></div></div>
<div class="res" aria-live="polite"><b id="count"></b><span id="count-more" style="color:var(--dim)"></span><button type="button" class="btn txt" id="clear">Clear filters</button><button type="button" class="btn" id="copy" style="margin-inline-start:auto">Copy this list</button></div>
<div class="gr hd"><span>Place</span><span>Collected</span><span>Sampled from</span><span>Study</span><span>Share of reads</span><span></span></div><div id="list"></div><button type="button" class="btn more" id="more-samples"></button><p class="note">Select a sample for its host, papers, archive records and the submitter’s own words. Terms are standardized so that studies can be compared.</p></div></section>`;
/** What the list of similar sequences doesn't count. */
const leftOutOf = x => { const out = [x.likely_errors === 'hide' && 'likely one-base machine errors', x.non_fungi === 'hide' && 'what is likely a plant, an animal or other life that isn’t a fungus'].filter(Boolean); return out.length ? ` Not counted here: ${out.join(', and ')}.` : ''; };
function lastBand() {
  const list = s.similar?.most_widespread, n = s.similar?.by_differences, api = `/api/v1/sequences/${s.id}?region=${s.region}`, file = `DM${s.id.slice(0, 12)}`;
  return `<section class="cream"><div class="in end"><div id="similar"><h2>Similar sequences</h2>${!list ? `<p class="sub"><a href="/signin?to=${encodeURIComponent(location.pathname + location.search)}">Sign in with MycoMap</a> to see its closest relatives and to search.</p>` : list.length ? `<ul class="sim">${list.map(x => `<li><b><a href="/sequences/${x.id}?region=${s.region}">${short(x.id)}</a></b><span>${many(x.differences, 'base')} different</span><span>${many(x.studies, 'study', 'studies')}</span></li>`).join('')}</ul><p class="note">The most widespread within three bases. ${many(n[1], 'repeated sequence')} ${n[1] === 1 ? 'is' : 'are'} one base away, ${F(n[2])} two and ${F(n[3])} three. They are never merged with this one.${leftOutOf(s.similar)}</p>` : '<p class="sub">No repeated sequence is within three bases.</p>'}</div>
<div id="use"><h2>Use this data</h2><div class="acts">${s.counts.samples ? `<a class="btn" href="${api}&amp;format=tsv" download="${file}-samples.tsv">Download the samples</a>` : ''}<a class="btn" href="${api}&amp;format=fasta" download="${file}.fasta">Download FASTA</a><button type="button" class="btn" id="fasta">Copy as FASTA</button><a class="btn" href="${api}">Open as JSON</a><button type="button" class="btn" id="near">Search for close matches</button></div><p class="note">CC BY 4.0. More on <a href="/downloads">Downloads and API</a>. Full ID: <span style="overflow-wrap:anywhere">${s.id}</span></p><code>${E(s.bases)}</code></div></div></section>
<div class="in source"><p class="note" style="margin:0">Counts come from the samples searched so far, not all of the public data: ${F(s.counts.samples_checked)} samples with ${LOCI.region(s.region)} reads. Matching is exact over the whole ${LOCI.region(s.region)}. A place with no dot has no sample here, which says nothing about the fungus. Names count only on type records and on validated records named at least to genus. Places from papers are summarized in our own words.</p></div>`;
}

// ---------------------------------------------------------------- putting it together

function say(button, text) {
  const was = button.textContent;
  // Text that is still loading is handed over as a promise, because browsers only allow copying right after a click.
  (typeof text === 'string' ? navigator.clipboard.writeText(text) : navigator.clipboard.write([new ClipboardItem({ 'text/plain': text.then(t => new Blob([t], { type: 'text/plain' })) })])).then(() => 'Copied', () => 'Copying was blocked').then(t => { button.textContent = t; setTimeout(() => { button.textContent = was; }, 1800); });
}
function draw() {
  study = Object.fromEntries(s.studies.map(x => [x.id, { ...x, papers: x.papers || [] }]));
  s.studies = Object.values(study);
  // The first samples came with everything that is known about them.
  s.first.forEach((x, i) => Object.assign(s.samples[i], x));
  flagged = s.vouchers.filter(v => v.flags);
  // A specimen can have several reads with the same bases. It counts once.
  const seen = new Set();
  exact = s.vouchers.filter(v => !v.flags).sort((a, b) => !!b.name_counted - !!a.name_counted).filter(v => { const key = v.specimen || v.observation || v.id; return !seen.has(key) && seen.add(key); });
  named = exact.filter(v => v.name_counted);
  names = tally(named.map(v => v.name));
  // Names from another order than the main one, which has more specimens: most likely DNA from another fungus on the same specimen.
  const main = names.length && orderOf(names[0][0]);
  others = new Set(names.filter(([name, n]) => main && orderOf(name) && orderOf(name) !== main && n < names[0][1]).map(x => x[0]));
  const order = Object.fromEntries(names.map((x, i) => [x[0], i]));
  // Type records with these bases, by name. Of several names, those that MycoMap's specimens go by come first.
  typed = exact.filter(v => v.type && v.name);
  // A type that is the same wherever its bases could be read clearly counts as identical too, and the page says so.
  const type = s.nearest_type?.name && s.nearest_type.compared >= .9 * s.length ? s.nearest_type : null, off = v => v.differences / v.compared;
  if (!typed.length && type && !type.differences && !flagged.some(v => v.id === type.id)) typed = [{ ...type, unclear: true }];
  // The nearest name of all, where none is identical. A type's name is a confirmed one (Stephen, 2026-12-28).
  nearest = [type, s.nearest_vouchers[0]].filter(Boolean).sort((a, b) => off(a) - off(b))[0];
  types = tally(typed.map(v => v.name)).sort((a, b) => (order[a[0]] ?? 1e6) - (order[b[0]] ?? 1e6));
  unnamed = exact.filter(v => !v.name_counted && !v.type);
  exact.sort((a, b) => !!b.type - !!a.type || !!b.name_counted - !!a.name_counted || (order[a.name] ?? 1e6) - (order[b.name] ?? 1e6) || !!b.genbank - !!a.genbank);
  named = exact.filter(v => v.name_counted);
  // What the map and the list show: the types and the specimens that are counted, or every record when no specimen has a confirmed name.
  listed = names.length ? exact.filter(v => v.type || v.name_counted) : exact;
  document.title = `${short(s.id)} | MycoMap DataMine`;
  const some = s.counts.samples > 0;
  $('top').innerHTML = hero() + jump() + (some ? (s.ecology ? ecologyBand() : whereBand()) + evidenceBand() : '') + (isITS() ? specimenBand() + linkedBand() + readsBand() + genbankBand() : kindBand() + genbankBand()) + (some ? studiesBand() + samplesBand() : '') + lastBand() + asideBand();
  zoomMap($('map')).frame(land.view);
  if (exact.length) { drawVouchers(); $('more-vouchers').onclick = () => { vouchersShown += 25; drawVouchers(); }; }
  drawPartners(); drawGenBank();
  if ($('more-genbank')) $('more-genbank').onclick = () => { genbankShown += 25; drawGenBank(); };
  $('reads')?.addEventListener('click', e => { const button = e.target.closest('[data-well]'); if (button) showWell(button); });
  if ($('more-partners')) $('more-partners').onclick = () => { partnersShown += 25; drawPartners(); };
  aboutSpecies();
  if (some) { recall(); redraw(); drawStudies(); listen(); if (words) find(); } else drawMap();
  for (const box of document.querySelectorAll('[data-hide]')) box.onchange = () => { $('map').classList.toggle(box.dataset.hide, !box.checked); reachable(); };
  $('map').onclick = pick;
  $('map').addEventListener('keydown', onKey, true);
  $('spot').onclick = e => { const b = e.target.closest('[data-to]'); if (b) toSample(Number(b.dataset.to)); };
  $('fasta').onclick = e => say(e.target, `>${short(s.id).replaceAll(' ', '')} ${s.region}\n${s.bases}\n`);
  $('near').onclick = () => { sessionStorage.setItem('datamine-search', `>${short(s.id)} ${s.region}\n${s.bases}`); location.assign('/search'); };
}
const toHash = () => {
  const to = location.hash && document.getElementById(location.hash.slice(1));
  if (!to) return;
  if (to.id === 'aside') to.querySelector('details').open = true;
  to.scrollIntoView();
};
addEventListener('hashchange', () => { if (location.hash === '#aside') toHash(); });
function listen() {
  const change = (key, value) => { filter[key] = value; samplesShown = 12; redraw(); remember(); };
  $('where').onclick = e => {
    const fold = e.target.closest('[data-unfold]')?.dataset.unfold;
    if (fold) { unfolded[fold] = !unfolded[fold]; drawEcology(); document.querySelector(`[data-unfold="${fold}"]`).focus({ preventScroll: true }); return; }
    const b = e.target.closest('button.hb');
    if (!b) return;
    const { k, v } = b.dataset;
    change(k, filter[k] === v ? '' : v);
    document.querySelector(`.hb[data-k="${k}"][data-v="${CSS.escape(v)}"]`)?.focus();
  };
  $('fil').onchange = e => { const k = e.target.dataset.k; change(k, e.target.value); $(`f-${k}`).focus(); };
  $('q').oninput = e => { words = e.target.value.trim().toLowerCase(); samplesShown = 12; remember(); find(); };
  $('sort').onchange = () => { drawSamples(); remember(); };
  $('clear').onclick = () => { filter = {}; words = $('q').value = ''; samplesShown = 12; redraw(); remember(); $('q').focus(); };
  $('copy').onclick = e => {
    const list = s.samples.filter(r => passes(r));
    say(e.target, list.every(known) ? copied(list) : load(list).then(copied));
  };
  $('more-samples').onclick = () => { samplesShown += 25; drawSamples(); };
  $('more-studies').onclick = () => { studiesShown += 10; drawStudies(); };
  $('chips').onclick = e => {
    const b = e.target.closest('.chip');
    if (!b) return;
    kind = b.dataset.kind; studiesShown = 6; drawStudies(); remember();
    document.querySelector(`.chip[data-kind="${kind}"]`).focus();
  };
}
/** The marks that can be seen, from west to east. Tab stops at one of them, and the arrow keys go to the others, so that a map with hundreds of marks is one stop. */
const markers = () => [...$('map').querySelectorAll('.yes:not(.off), .sp')].filter(m => getComputedStyle(m).display !== 'none').map(m => [m, m.dataset.v ? listed[m.dataset.v].map : s.samples[m.dataset.i].map]).sort((a, b) => a[1][0] - b[1][0] || a[1][1] - b[1][1]).map(x => x[0]);
function reachable() {
  $('map').querySelectorAll('[tabindex="0"]').forEach(m => m.setAttribute('tabindex', -1));
  markers()[0]?.setAttribute('tabindex', 0);
}
function onKey(e) {
  if (!e.target.matches('.yes, .sp')) return;
  if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); pick(e); $('spot').querySelector('button, a')?.focus(); return; }
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
  if (!step) return;
  e.preventDefault(); e.stopPropagation(); // the arrows would move the map
  const all = markers(), next = all[(all.indexOf(e.target) + step + all.length) % all.length];
  e.target.setAttribute('tabindex', -1); next.setAttribute('tabindex', 0); next.focus({ preventScroll: true });
  pick({ target: next });
}
/** Opens the sample's line in the list below. Its dot is only live when it passes the filters, so it is in the list. */
function toSample(i) {
  const at = inOrder().indexOf(s.samples[i]) + 1;
  if (at <= samplesShown + 500) samplesShown = Math.max(samplesShown, at); else chosen = s.samples[i];
  drawSamples();
  const row = $('list').querySelector(`[data-s="${i}"]`);
  if (!row) return;
  row.open = true;
  row.scrollIntoView();
  row.firstElementChild.focus({ preventScroll: true });
}
/** Says what the selected dot or diamond is. */
function pick(e) {
  const dot = e.target.closest('.yes, .sp');
  if (!dot) return;
  $('map').querySelector('.on')?.classList.remove('on');
  dot.classList.add('on');
  if (dot.dataset.v) {
    const v = listed[dot.dataset.v];
    $('spot').innerHTML = `<b>${styled(v.name)}</b>, ${link(v.url, recordName(v))}. ${E(v.state || v.country || 'Place not stated')}${month(v.collected) ? `, ${month(v.collected)}` : ''}.${v.approximate ? ' The location is obscured on the public record, so the mark is approximate.' : ''}`;
    return;
  }
  const r = s.samples[dot.dataset.i];
  $('spot').innerHTML = `<b>${E(place(r))}</b>${when(r) ? `, ${when(r)}` : ''}. ${E(capital([r.material || r.material_group, r.habitat].filter(Boolean).join(', ')) || 'Material not stated')}, ${percent(r.share)} of reads. ${E(study[r.study]?.title || r.study)} <button type="button" class="btn txt" data-to="${dot.dataset.i}">See it in the list</button>`;
}

function sorry(e) {
  $('top').innerHTML = `<div class="in wait"><h1 class="long">${e.code === 'several' ? 'Several sequences match' : e.code === 'not_found' ? 'No sequence with that ID' : 'This page did not load'}</h1>
<p>${e.code === 'several' ? 'More than one sequence starts with that ID. Pick the one you mean.' : e.code === 'not_found' ? 'DataMine holds MycoMap’s specimen sequences and every sequence read at least twice in the samples searched so far. A sequence with a single read is not in it.' : E(e.message)}</p>
${(e.ids || []).map(id => `<p><a href="/sequences/${E(id)}">${E(typeof id === 'string' ? short(id) : '')}</a></p>`).join('')}<p><a href="/search">Search with your own sequence</a></p></div>`;
}
/** Corrects the specimens' names, validation, flags and places to what MycoMap.org has now, and draws the page again if anything differs. */
const live = liveRecords({ ask: (path, body) => json(`/api/v1/${path}`, { method: 'POST', body: JSON.stringify(body) }), validated: 1 });
async function bringUpToDate() {
  const own = new Set(s.vouchers), copies = [...s.vouchers, ...s.nearest_vouchers].map(v => [v, { record: v.id, observation: v.observation || '', specimen: v.specimen || '', name: v.name || '', flags: v.flags || '', place: '', marks: v.validated ? 1 : 0 }]);
  const was = JSON.stringify([s.vouchers, s.nearest_vouchers]);
  await live(copies.map(c => c[1]));
  for (const [v, now] of copies) {
    if (!now.live) continue;
    const at = now.place.lastIndexOf(', '), genus = now.name.split(' ')[0];
    if (at > 0) { v.state = now.place.slice(0, at); v.country = now.place.slice(at + 2); }
    if (genus !== v.genus) { delete v.family; delete v.order; } // the copy's are of another genus
    // A name counts here if its specimen is validated, nothing is flagged, and it names a genus: one the copy knows, or one with more after it.
    if (own.has(v)) v.name_counted = !!(now.marks & 1) && !now.flags && (genus === v.genus ? v.name_counted || !v.validated || !!v.flags : now.name.includes(' '));
    Object.assign(v, { name: now.name, genus, flags: now.flags, validated: !!(now.marks & 1) });
    for (const k of ['flags', 'name']) if (!v[k]) delete v[k];
  }
  s.vouchers = s.vouchers.filter(v => !copies.find(c => c[0] === v)[1].gone);
  if (JSON.stringify([s.vouchers, s.nearest_vouchers]) !== was) draw();
}
const id = decodeURIComponent(location.pathname.split('/').pop()), region = new URLSearchParams(location.search).get('region');
const asked = region ? `?region=${encodeURIComponent(region)}` : '', at = `/api/v1/sequences/${encodeURIComponent(id)}`;
const sequence = json(at + asked), out = sequence.then(x => json(`/api/v1/checked?region=${x.region}`));
Promise.all([sequence, json(`${at}/samples/columns${asked}`), out, json('/data/land.json'), json('/data/facts.json').catch(() => null)])
  .then(([one, columns, c, l, f]) => { s = { ...one, first: one.samples, samples: samplesOf(columns) }; checked = c; land = l; total = f?.status.find(x => x[0] === 'ready')?.[2]; draw(); toHash(); bringUpToDate(); }).catch(sorry);
}
