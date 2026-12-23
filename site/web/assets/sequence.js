// One sequence: where it has been found, how strong the evidence is, its closest vouchers, its studies and papers, and its samples.
{
const $ = id => document.getElementById(id), F = n => Number(n).toLocaleString('en-US');
const E = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const many = (n, one, more = `${one}s`) => `${F(n)} ${n === 1 ? one : more}`;
const unique = list => [...new Set(list.filter(Boolean))], capital = t => t ? t.charAt(0).toUpperCase() + t.slice(1) : '';
const tally = list => [...list.reduce((m, v) => m.set(v, (m.get(v) || 0) + 1), new Map())].sort((a, b) => b[1] - a[1]);
const and = a => a.length < 2 ? a.join('') : `${a.slice(0, -1).join(', ')} and ${a.at(-1)}`;
const short = id => `DM ${id.slice(0, 4)} ${id.slice(4, 8)} ${id.slice(8, 12)}`;
const styled = n => { const m = /^(.*?)( sp\. '.*| sp\..*| sect\. .*)$/.exec(n); return m ? `<i>${E(m[1])}</i>${E(m[2])}` : n ? `<i>${E(n)}</i>` : 'No name'; };
const percent = v => v >= .095 ? `${Math.round(v * 100)}%` : v >= .001 ? `${(v * 100).toFixed(1)}%` : v > 0 ? '<0.1%' : '0%';
const safe = url => /^https:\/\//.test(url || '') ? E(url) : '';
const link = (url, text) => safe(url) ? `<a href="${safe(url)}">${text}</a>` : text;
const ncbi = (kind, id) => `https://www.ncbi.nlm.nih.gov/${kind}/${encodeURIComponent(id)}`;
const studyLink = id => `https://www.ncbi.nlm.nih.gov/sra/?term=${encodeURIComponent(id)}`;
const doi = d => `https://doi.org/${encodeURI(d).replaceAll('#', '%23')}`;
const paperLink = p => p.library_id ? `https://library.mycomap.org/works/${encodeURIComponent(p.library_id)}` : doi(p.doi);
const json = path => fetch(path).then(async r => { const body = await r.json(); if (!r.ok) throw Object.assign(new Error(body.error?.message || 'It did not load.'), body.error); return body; });

/** "2017-05-18" as "May 2017". The day says little here and is often made up by the submitter's form. */
function month(date) {
  const m = /^(\d{4})(?:-(\d\d))?/.exec(date || '');
  return !m ? '' : m[2] ? new Date(Date.UTC(m[1], m[2] - 1, 1)).toLocaleDateString('en-US', { month: 'short', year: 'numeric', timeZone: 'UTC' }) : m[1];
}
const NONE = 'Not stated';
const when = r => { const a = month(r.collected_from), b = month(r.collected_to); return a && b && a !== b ? `${a} to ${b}` : a || b; };
const place = r => r.state ? r.state + (r.country === 'USA' || !r.country ? '' : `, ${r.country}`) : r.country || NONE;
const groupOf = r => capital(r.material_group) || NONE, habitatOf = r => capital(r.habitat) || NONE, year = r => (r.collected_from || r.collected_to || '').slice(0, 4);
const grown = r => /^greenhouse/.test(r.setting || '');

let s, land, pilot, checked, study, exact, named, names, flagged;
let filter = {}, words = '', kind = '', samplesShown = 12, studiesShown = 6, vouchersShown = 6;

const papers = id => study[id]?.papers || [], sure = id => papers(id).some(p => p.confirmed), held = id => papers(id).some(p => p.library_id);
const byline = p => `${E(p.authors[0] || 'Paper')}${p.author_count > 1 ? ' and others' : ''}, ${E(p.year)}`;

// ---------------------------------------------------------------- filters, shared by the map, the bars and the sample list

const FILTERS = [['place', 'Place', place], ['material', 'Sampled from', r => capital(r.material) || groupOf(r)], ['habitat', 'Habitat', habitatOf],
  ['host', 'Host', r => capital(r.host_common_name) || r.host || NONE], ['year', 'Year', r => year(r) || NONE],
  ['paper', 'Paper', r => held(r.study) ? 'In MycoMap Library' : sure(r.study) ? 'At the publisher' : papers(r.study).length ? 'Probable paper' : 'None found yet']];
const textOf = r => r.text ??= [place(r), r.material, r.material_group, r.habitat, r.host, r.host_common_name, r.submitted_words, r.ecoregion, r.study, r.id, r.run,
  study[r.study]?.title, study[r.study]?.center, ...papers(r.study).flatMap(p => [p.title, ...p.authors])].join(' ').toLowerCase();
const passes = (r, but) => FILTERS.every(([k, , value]) => k === but || !filter[k] || value(r) === filter[k]) && (!filter.group || groupOf(r) === filter.group)
  && words.split(/\s+/).every(w => textOf(r).includes(w));

const size = share => share >= .01 ? 13 : share >= .001 ? 9 : 6.5;
function drawMap() {
  const out = p => filter.group && (capital(p[2]) || NONE) !== filter.group || filter.habitat && (capital(p[3]) || NONE) !== filter.habitat;
  $('map').innerHTML = `<path class="land" d="${land.paths.join('')}"/>`
    + checked.filter(p => p[0] !== null).map(p => `<circle class="no${out(p) ? ' off' : ''}" cx="${p[0]}" cy="${p[1]}" r="3.2"/>`).join('')
    + s.samples.map((r, i) => r.map ? `<circle class="yes${passes(r) ? '' : ' off'}" data-i="${i}" cx="${r.map[0]}" cy="${r.map[1]}" r="${size(r.share)}"><title>${E(place(r))}: ${percent(r.share)} of reads</title></circle>` : '').join('');
}
/** The share of the checked samples of each kind that hold the sequence. Column 2 of a checked sample is its group, 3 its habitat. */
function drawBars(id, key, column, value) {
  const all = new Map(tally(checked.map(p => capital(p[column]) || NONE))), share = ([name, n]) => n / all.get(name), few = ([name]) => all.get(name) < 20;
  const list = tally(s.samples.map(value)).filter(x => x[0] !== NONE).sort((a, b) => few(a) - few(b) || share(b) - share(a)).slice(0, 8), most = Math.max(...list.map(share));
  $(id).innerHTML = list.map(x => `<button type="button" class="hb${few(x) ? ' few' : ''}" data-k="${key}" data-v="${E(x[0])}" aria-pressed="${filter[key] === x[0]}"><span>${E(x[0])}</span><span><i style="width:${100 * share(x) / most}%"></i></span><span><b>${percent(share(x))}</b> · ${F(x[1])} of ${F(all.get(x[0]))}</span></button>`).join('')
    || '<p class="none">Not stated for these samples.</p>';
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

function sampleRow(r, most) {
  const x = study[r.study] || {}, found = papers(r.study), fromStudy = [r.material && r.material_basis === 'study' && 'material', r.habitat && r.habitat_basis === 'study' && 'habitat'].filter(Boolean);
  const item = (term, text) => `<div><dt>${term}</dt><dd>${text}</dd></div>`;
  return `<details class="row"><summary class="gr"><span><b>${E(place(r))}</b></span><span>${when(r) || `<small>${NONE}</small>`}</span><span>${r.material || r.material_group ? E(capital(r.material || r.material_group)) : `<small>${NONE}</small>`}${r.habitat || r.host ? `<small>${E(capital([r.habitat, r.host_common_name || r.host].filter(Boolean).join(', ')))}</small>` : ''}</span><span class="st">${E(x.title || r.study)}</span><span class="sh"><i><u style="width:${Math.max(3, 100 * Math.sqrt(r.share / most))}%"></u></i>${percent(r.share)}</span><span class="ar"></span></summary>
<dl>${item('Study', `${E(x.title || r.study)}<br><small>${x.center ? `${E(x.center)}, ` : ''}<a href="${studyLink(r.study)}">${E(r.study)}</a></small>`)}${item(found.length > 1 ? 'Papers' : 'Paper', found.map(p => `<a href="${E(paperLink(p))}">${byline(p)}</a>${p.confirmed ? '' : ' (probable)'}`).join('<br>') || 'None found yet')}
${item('Reads', `${F(r.reads)} of ${F(r.region_reads)}, ${E(r.instrument || 'sequencer not stated')}`)}${item('In the submitter’s words', E(r.submitted_words || 'Nothing stated'))}
${item('Host', r.host ? `${r.host_common_name ? `${E(capital(r.host_common_name))}, ` : ''}<i>${E(r.host)}</i>${r.host_relation === 'associated' ? ' (growing with it)' : ''}` : NONE)}${item('Collected', `${when(r) || 'Date not stated'}${r.ecoregion ? `<br><small>${E(r.ecoregion)}</small>` : ''}${grown(r) ? '<br><small>Greenhouse or laboratory</small>' : ''}`)}
${item('Archive records', `${/^SAM/.test(r.id) ? `<a href="${ncbi('biosample', r.id)}">${E(r.id)}</a>, ` : ''}<a href="${ncbi('sra', r.run)}">${E(r.run)}</a>`)}${fromStudy.length ? item('How we know', `The ${and(fromStudy)} comes from the study’s description, so it may not fit this sample.`) : ''}</dl></details>`;
}
function drawSamples() {
  const list = s.samples.filter(r => passes(r)), order = $('sort').value, any = words || Object.values(filter).some(Boolean);
  if (order === 'new') list.sort((a, b) => year(b).localeCompare(year(a)) || (b.collected_from || '').localeCompare(a.collected_from || ''));
  if (order === 'place') list.sort((a, b) => (place(a) === NONE) - (place(b) === NONE) || place(a).localeCompare(place(b)));
  $('count').textContent = any ? `${F(list.length)} of ${many(s.samples.length, 'sample')}` : many(list.length, 'sample');
  $('count-more').textContent = list.length ? `from ${many(unique(list.map(r => r.study)).length, 'study', 'studies')}${filter.group ? `, sampled from ${filter.group.toLowerCase()}` : ''}` : '';
  $('clear').hidden = !any;
  const most = Math.max(...s.samples.map(r => r.share));
  $('list').innerHTML = list.slice(0, samplesShown).map(r => sampleRow(r, most)).join('') || '<p class="none">No sample fits all of these filters.</p>';
  $('more-samples').hidden = list.length <= samplesShown;
  $('more-samples').textContent = `Show ${Math.min(25, list.length - samplesShown)} more`;
}
const COPIED = ['study', 'run', 'id', 'state', 'country', 'collected_from', 'collected_to', 'material', 'habitat', 'host', 'submitted_words', 'reads', 'region_reads'];
const copied = () => [COPIED.join('\t'), ...s.samples.filter(r => passes(r)).map(r => COPIED.map(c => String(r[c] ?? '').replace(/\s+/g, ' ')).join('\t'))].join('\n');
const redraw = () => { drawBars('groups', 'group', 2, groupOf); drawBars('habitats', 'habitat', 3, habitatOf); drawFilters(); drawSamples(); drawMap(); };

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
    return `<article class="stu"><div><h3>${E(x.title || x.id)}</h3><p class="m">${x.center ? `${E(x.center)}, ` : ''}<a href="${studyLink(x.id)}">${E(x.id)}</a></p><p class="m">${many(of[x.id].length, 'sample')} with this sequence${places.length ? `, ${E(places.length > 3 ? many(places.length, 'place') : and(places))}` : ''}</p>${(x.sample_places || []).map(p => origin(x, p)).join('')}</div>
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
const apart = v => v.differences ? `${many(v.differences, 'base')} different` : 'No base different';
/** One line of the comparison: this sequence from end to end, marked where the other one differs. */
const compared = (v, type) => `<li class="${v.identity < 97 ? 'far' : ''}"><span class="nm">${link(v.url, styled(v.name))}${type ? '<span class="tag">Closest type</span>' : ''}</span><span class="d">${apart(v)}</span>
<span class="strip" role="img" aria-label="${v.identity}% similar">${v.positions.map(p => `<i style="left:${100 * p / s.length}%"></i>`).join('')}</span>
<small>${v.identity}% similar${v.compared < .9 * s.length ? ` over the ${F(v.compared)} bases they share` : ''}. ${type ? `${v.genbank ? `GenBank ${E(v.genbank)}` : recordName(v)}${v.country ? `, ${E(v.country)}` : ''}` : `${many(v.specimens, 'specimen')} this close${v.places.length ? `, from ${E(and(v.places.slice(0, 3)))}` : ''}${v.family ? `. ${E(v.family)}` : ''}`}</small></li>`;
function drawVouchers() {
  $('vouchers').innerHTML = exact.slice(0, vouchersShown).map(v => `<li class="v"><b>${link(v.url, recordName(v))}</b><span>${styled(v.name)}${v.type ? '<span class="tag">Type</span>' : ''}</span><span>${E(v.state || v.country || 'Place not stated')}, ${month(v.collected) || 'no date'}</span><span>${v.genbank ? `<a href="${ncbi('nuccore', v.genbank)}">${E(v.genbank)}</a>` : ''}</span></li>`).join('');
  $('more-vouchers').hidden = exact.length <= vouchersShown;
}
function voucherBand() {
  const region = s.region, near = s.nearest_vouchers[0], type = s.nearest_type, group = v => E([v?.family, v?.order].filter(Boolean).join(', '));
  const places = tally(named.map(v => v.state || v.country || NONE)), top = places.slice(0, 7);
  const lines = [...s.nearest_vouchers.slice(0, 4).map(v => [v]), ...(type && !exact.some(v => v.id === type.id) ? [[type, true]] : [])].sort((a, b) => b[0].identity - a[0].identity).map(x => compared(...x)).join('');
  const left = names.length ? `<p class="n">${F(named.length)}</p><p class="big">${named.length === 1 ? 'specimen has' : 'specimens have'} exactly this ${s.complete ? '' : 'partial '}${region}</p>
<div class="split" aria-hidden="true">${names.slice(0, 3).map(x => `<i style="flex:${x[1]}"></i>`).join('')}</div><ul class="nmz">${names.slice(0, 3).map(x => `<li><i class="k"></i><span>${styled(x[0])}</span><b>${F(x[1])}</b></li>`).join('')}</ul>${names.length > 3 ? `<small>and ${many(names.length - 3, 'more name')}</small>` : ''}
<p class="sub">${names.length > 1 ? `Close species can share an ${region}, and a record can be wrong. ` : ''}${group(named[0]) ? `${group(named[0])}.` : ''}</p>
<h3 style="margin:26px 0 8px">Where they were collected</h3><ul class="pls">${top.map(x => `<li><span>${E(x[0])}</span><i style="width:${100 * x[1] / top[0][1]}%"></i><b>${F(x[1])}</b></li>`).join('')}</ul>${places.length > 7 ? `<small>and ${many(places.length - 7, 'more place')}</small>` : ''}`
    : near ? `<p class="n">${near.differences ? many(near.differences, 'base') : `${near.identity}%`}</p><p class="big">${near.differences ? 'from' : 'similar to'} the closest specimen, ${styled(near.name)}</p><p class="sub">${s.counts.samples ? `A specimen that matched exactly would tie ${many(s.counts.samples, 'environmental sample')} to one that people can examine. ` : ''}${group(near) ? `${group(near)}.` : ''}</p>`
      : `<p class="big">No named specimen is within 20% of this ${region}</p>`;
  return `<section id="voucher"><div class="in"><div class="top"><div><h2>Closest specimen</h2></div></div><div class="vou"><div>${left}${!names.length && exact.length ? `<p class="warn">${many(exact.length, 'record')} ${exact.length === 1 ? 'has' : 'have'} exactly this ${region}, but none has a confirmed name.</p>` : ''}${flagged.length ? `<p class="note">${many(flagged.length, 'other record')} with these bases ${flagged.length === 1 ? 'is' : 'are'} flagged as a contaminant or as the wrong sequence, and left out here.</p>` : ''}</div>
<div><h3>${names.length ? 'Next closest names' : 'Closest names'}</h3>${lines ? `<p class="sub" style="margin:6px 0 14px;font-size:15px">Each bar is this sequence from end to end. Red marks show where the other one differs. A specimen’s record can also carry a read from another fungus, so one odd name among similar ones may be a mistake.</p><ul class="lad">${lines}</ul>` : '<p class="sub">No other name or type record is within 20%.</p>'}</div></div>
${exact.length ? `<h3 style="margin:34px 0 8px">${names.length ? 'Specimens' : 'Records'} with exactly this ${s.complete ? '' : 'partial '}${region}</h3><ul id="vouchers" class="vt"></ul><button type="button" class="btn more" id="more-vouchers">Show 25 more</button>` : ''}</div></section>`;
}

// ---------------------------------------------------------------- the other bands

function hero() {
  const c = s.counts, region = s.region, near = s.nearest_vouchers[0], one = c.studies === 1, part = s.complete ? region : `partial ${region}`;
  const places = unique(s.samples.map(r => r.state)).length, lost = s.samples.filter(r => !r.map).length;
  const say = names.length > 1 ? `Specimens with exactly this ${part} go by ${names.length === 2 ? 'two names' : many(names.length, 'name')}, mostly ${styled(names[0][0])}.`
    : names.length ? `${named.length === 1 ? 'The one specimen' : 'Every named specimen'} with exactly this ${part} is ${styled(names[0][0])}.`
      : `No named specimen has exactly this ${part}.${near ? ` The nearest is ${styled(near.name)}, a neighbor and not a name for this sequence.` : ''}`;
  const facts = [
    ...(c.samples ? [['where', F(c.samples), false, c.samples === 1 ? 'sample has it' : 'samples have it', `of ${F(c.samples_checked)} checked${places ? `, in ${many(places, 'state or province', 'states and provinces')}` : ''}`]] : []),
    ...(c.samples ? [['evidence', F(c.studies), one, one ? 'study, not yet replicated' : 'separate studies found it', `${many(c.reads, 'read')} in all`]] : []),
    ['voucher', names.length ? 'Exact' : near ? `${near.identity}%` : 'None', !names.length, names.length ? `match to ${many(named.length, 'specimen')}` : near ? 'similar to the closest specimen' : 'close among the specimens', names.length ? styled(names[0][0]) : near ? styled(near.name) : 'within 20%'],
    ...(c.samples ? [] : [['where', 'Not yet', true, 'found in public samples', `only ${F(c.samples_checked)} are checked so far`]]),
  ];
  return `<div class="hero"><div class="in"><div><p class="kind"><a href="/search">Sequences</a> › ${region}, ${many(s.length, 'base')}${s.complete ? '' : ', partial'}</p><h1>${short(s.id)}</h1><p class="say">${say}</p>${s.complete ? '' : '<p class="say">The sequence stops before the end of the region, so it can fit more than one full sequence.</p>'}
<div class="facts">${facts.map(([to, value, soft, strong, note]) => `<a href="#${to === 'where' && !c.samples ? 'top' : to}"><b${soft ? ' class="soft"' : ''}>${value}</b><span><strong>${strong}</strong>${note}</span></a>`).join('')}</div>
<div class="tip"><p id="spot" aria-live="polite">${c.samples ? 'Select a green dot to see its sample. Larger dots hold a larger share of the reads.' : 'The map shows the samples checked so far. They are a small part of the public data.'}${lost ? ` ${many(lost, 'sample')} without a reliable location ${lost === 1 ? 'is' : 'are'} not shown.` : ''}</p><div class="cap">${c.samples ? '<span><i></i>Has it</span>' : ''}<label><input type="checkbox" id="all" checked><span><i class="o"></i>Checked, not found yet</span></label></div></div></div>
<figure><svg id="map" viewBox="110 10 770 770" role="img" aria-label="Map of the samples checked in the USA, Canada and Mexico, with those holding this sequence filled in"></svg></figure></div></div>`;
}
const jump = () => `<nav class="jump" aria-label="On this page"><div class="in">${[...(s.counts.samples ? [['where', 'Where'], ['evidence', 'Evidence']] : []), ['voucher', 'Closest specimen'], ...(s.counts.samples ? [['studies', 'Studies and papers'], ['samples', 'Samples']] : []), ['similar', 'Similar sequences'], ['use', 'Use this data']].map(([to, label]) => `<a href="#${to}">${label}</a>`).join('')}</div></nav>`;

const whereBand = () => `<section id="where"><div class="in"><div class="top"><div><h2>${s.counts.studies === 1 ? 'Where it turned up' : 'Where it turns up most'}</h2><p class="sub">The share of checked samples of each kind that have this sequence. Select a row to filter the map and the sample list. Gray bars rest on fewer than 20 samples.</p></div></div><div class="two"><div><h3 style="margin-bottom:10px">What was sampled</h3><div id="groups"></div></div><div><h3 style="margin-bottom:10px">Habitat</h3><div id="habitats"></div></div></div></div></section>`;

const mark = (fill, path, ring) => `<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="${ring ? 10 : 11}" ${ring ? 'fill="none" stroke="#cbb9a6" stroke-width="2" stroke-dasharray="4 3"' : `fill="${fill}"`}/>${path}</svg>`;
const GOOD = mark('#96c43f', '<path d="M7 12.5l3.4 3.4L17 9" fill="none" stroke="#2f241b" stroke-width="2.4"/>'), LOOK = mark('#f0b95a', '<path d="M12 6v7.5M12 16.5v1.6" stroke="#2f241b" stroke-width="2.6"/>'), UNKNOWN = mark('', '', true);
function evidenceBand() {
  const c = s.counts, k = s.checks, one = c.studies === 1, bins = pilot.bins[s.region], total = bins.reduce((n, b) => n + b[2], 0);
  const mine = bins.findIndex(([lo, hi]) => c.studies >= lo && (hi === null || c.studies <= hi)), asMany = bins.slice(mine).reduce((n, b) => n + b[2], 0) / total, tallest = Math.log10(Math.max(...bins.map(b => b[2])));
  const single = s.samples.filter(r => r.reads === 1).length, years = unique(s.samples.map(year)).sort(), centers = unique(s.studies.map(x => x.center)).length;
  const share = v => v >= .01 ? percent(v) : v >= .0001 ? `${(100 * v).toFixed(v >= .001 ? 1 : 2)}%` : '<0.01%', blanks = k.negative_controls, mocks = k.mock_communities;
  const check = (icon, title, text) => `<li>${icon}<b>${title}</b><small>${text}</small></li>`;
  return `<section id="evidence" class="dark"><div class="in ev"><div><h2>${one ? 'One study so far' : `Found by ${F(c.studies)} separate studies`}</h2>
<p class="sub">${one ? 'It stays on record, and gains support if another study finds the same sequence. Most sequences here have been seen by one study.' : `Only ${asMany < .001 ? `about ${Math.max(1, Math.round(asMany * 1e4))} in 10,000` : percent(asMany)} of the ${F(total)} ${s.region} sequences in this preview were found by ${bins[mine][0]} or more studies.`}</p>
<div class="cols" role="img" aria-label="Share of all sequences by the number of studies that found them: ${bins.map(b => `${b[0]}${b[1] === null ? ' or more' : b[1] === b[0] ? '' : ` to ${b[1]}`}, ${share(b[2] / total)}`).join('; ')}">${bins.map((b, i) => `<div class="${i === mine ? 'me' : ''}"><span>${share(b[2] / total)}</span><i style="height:${b[2] ? Math.max(3, Math.round(170 * Math.log10(b[2]) / tallest)) : 0}px"></i><u>${b[0] === b[1] ? b[0] : b[1] === null ? `${b[0]}+` : `${b[0]}–${b[1]}`}</u></div>`).join('')}</div>
<p class="sub" style="font-size:14px">Number of studies that found a sequence, and the share of all sequences that is. Column heights are on a log scale. This one is green.</p></div>
<div><h3 style="margin-bottom:12px">Checks</h3><ul class="chk">
${check(k.possible_copying_error ? LOOK : GOOD, k.possible_copying_error ? `Could be a copying error in ${many(k.possible_copying_error, 'sample')}` : 'No sign of a copying error', `${k.possible_copying_error ? 'There, a' : 'No'} repeated sequence one base away has 10 times as many reads.`)}
${check(single > c.samples * .4 ? LOOK : GOOD, single && c.samples === 1 ? 'Only a single read' : single ? `A single read in ${F(single)} of ${many(c.samples, 'sample')}` : 'More than one read in every sample', `Highest share of a sample: ${percent(Math.max(...s.samples.map(r => r.share)))} of its ${s.region} reads.`)}
${check(blanks ? LOOK : UNKNOWN, blanks ? `Also in ${F(blanks)} of ${many(pilot.negatives, 'negative control')}` : `In none of the ${many(pilot.negatives, 'negative control')}`, `${blanks ? 'It could be a lab contaminant in some studies.' : `Only ${F(pilot.negatives)} could be read, so this is a weak check.`}${mocks ? ` It is also in ${F(mocks)} of ${F(pilot.mocks)} mock communities, which are known mixtures made in a laboratory.` : ''}`)}
${check(centers > 1 ? GOOD : LOOK, centers ? `Sent in by ${many(centers, 'institution')}` : 'Institution not stated', `${years.length ? `Collected ${years.length === 1 ? `in ${years[0]}` : `${years[0]} to ${years.at(-1)}`}` : 'Collection years not stated'}, on ${many(unique(s.samples.map(r => r.instrument)).length, 'sequencer model')}. Studies can share a lab or a contaminant, so many studies is support, not proof.`)}
${check(UNKNOWN, 'Not checked yet', 'Chimeras and known contaminants. These checks are still being built.')}</ul></div></div></section>`;
}

function studiesBand() {
  const all = unique(s.studies.flatMap(x => x.papers.map(p => p.doi))).length, inLibrary = unique(s.studies.flatMap(x => x.papers.filter(p => p.library_id).map(p => p.doi))).length;
  return `<section id="studies" class="cream"><div class="in"><div class="top"><div><h2>Studies and papers</h2><p class="sub">${s.studies.length === 1 ? 'The study that found this sequence, and what it published.' : `The ${F(s.studies.length)} studies that found this sequence, and what they published.`}</p></div><a class="lib" href="https://library.mycomap.org"><img src="/assets/library-logo.png" alt=""><span><b><span>MycoMap</span> Library</b>${inLibrary ? `${F(inLibrary)} of ${all === 1 ? 'this' : 'these'} ${many(all, 'paper')} ${inLibrary === 1 ? 'opens' : 'open'} there` : 'Our separate site for fungus literature'}</span></a></div><div class="chips" id="chips"></div><div id="studies-list"></div><button type="button" class="btn more" id="more-studies"></button></div></section>`;
}
const samplesBand = () => `<section id="samples"><div class="in"><h2>Samples</h2><div style="margin-top:22px"><div class="fil" id="fil"></div><div class="find"><label for="q">Search these samples<input type="search" id="q" placeholder="A study, author, host or accession" autocomplete="off"></label><label for="sort">Sort by<select id="sort"><option value="">Share of reads</option><option value="new">Newest</option><option value="place">Place</option></select></label></div></div>
<div class="res" aria-live="polite"><b id="count"></b><span id="count-more" style="color:var(--dim)"></span><button type="button" class="btn txt" id="clear">Clear filters</button><button type="button" class="btn" id="copy" style="margin-inline-start:auto">Copy this list</button></div>
<div class="gr hd"><span>Place</span><span>Collected</span><span>Sampled from</span><span>Study</span><span>Share of reads</span><span></span></div><div id="list"></div><button type="button" class="btn more" id="more-samples"></button><p class="note">Select a sample for its host, papers, archive records and the submitter’s own words. Terms are standardized so that studies can be compared.</p></div></section>`;
function lastBand() {
  const list = s.similar.most_widespread, n = s.similar.by_differences, api = `/api/v1/sequences/${s.id}?region=${s.region}`, file = `DM${s.id.slice(0, 12)}`;
  return `<section class="cream"><div class="in end"><div id="similar"><h2>Similar sequences</h2>${list.length ? `<ul class="sim">${list.map(x => `<li><b><a href="/sequences/${x.id}">${short(x.id)}</a></b><span>${many(x.differences, 'base')} different</span><span>${many(x.studies, 'study', 'studies')}</span></li>`).join('')}</ul><p class="note">The most widespread within three bases. ${many(n[1], 'repeated sequence')} ${n[1] === 1 ? 'is' : 'are'} one base away, ${F(n[2])} two and ${F(n[3])} three. They are never merged with this one.</p>` : '<p class="sub">No repeated sequence is within three bases.</p>'}</div>
<div id="use"><h2>Use this data</h2><div class="acts">${s.counts.samples ? `<a class="btn" href="${api}&amp;format=tsv" download="${file}-samples.tsv">Download the samples</a>` : ''}<a class="btn" href="${api}&amp;format=fasta" download="${file}.fasta">Download FASTA</a><button type="button" class="btn" id="fasta">Copy as FASTA</button><a class="btn" href="${api}">Open as JSON</a><button type="button" class="btn" id="near">Search for close matches</button></div><p class="note">CC BY 4.0. More on <a href="/downloads">Downloads and API</a>. Full ID: <span style="overflow-wrap:anywhere">${s.id}</span></p><code>${E(s.bases)}</code></div></div></section>
<div class="in source"><p class="note" style="margin:0">Counts come from the first pilot, not all of the public data: ${F(s.counts.samples_checked)} samples with ${s.region} reads. Matching is exact over the whole ${s.region}. A place with no dot has no sample here, which says nothing about the fungus. Names count only on validated records named at least to genus. Places from papers are summarized in our own words.</p></div>`;
}

// ---------------------------------------------------------------- putting it together

function say(button, text) {
  const was = button.textContent;
  navigator.clipboard.writeText(text).then(() => 'Copied', () => 'Copying was blocked').then(t => { button.textContent = t; setTimeout(() => { button.textContent = was; }, 1800); });
}
function draw() {
  study = Object.fromEntries(s.studies.map(x => [x.id, { ...x, papers: x.papers || [] }]));
  s.studies = Object.values(study);
  checked = pilot.samples.filter(p => p[s.region === 'ITS1' ? 4 : 5] > 0);
  flagged = s.vouchers.filter(v => v.flags);
  // A specimen can have several reads with the same bases. It counts once.
  const seen = new Set();
  exact = s.vouchers.filter(v => !v.flags).sort((a, b) => !!b.name_counted - !!a.name_counted).filter(v => !seen.has(v.observation || v.id) && seen.add(v.observation || v.id));
  named = exact.filter(v => v.name_counted);
  names = tally(named.map(v => v.name));
  const order = Object.fromEntries(names.map((x, i) => [x[0], i]));
  exact.sort((a, b) => !!b.name_counted - !!a.name_counted || !!b.type - !!a.type || (order[a.name] ?? 1e6) - (order[b.name] ?? 1e6) || !!b.genbank - !!a.genbank);
  document.title = `${short(s.id)} | MycoMap DataMine`;
  const some = s.counts.samples > 0;
  $('top').innerHTML = hero() + jump() + (some ? whereBand() + evidenceBand() : '') + voucherBand() + (some ? studiesBand() + samplesBand() : '') + lastBand();
  zoomMap($('map'));
  if (exact.length) { drawVouchers(); $('more-vouchers').onclick = () => { vouchersShown += 25; drawVouchers(); }; }
  if (some) { redraw(); drawStudies(); listen(); } else drawMap();
  $('all').onchange = e => $('map').classList.toggle('hide', !e.target.checked);
  $('fasta').onclick = e => say(e.target, `>${short(s.id).replaceAll(' ', '')} ${s.region}\n${s.bases}\n`);
  $('near').onclick = () => { sessionStorage.setItem('datamine-search', `>${short(s.id)} ${s.region}\n${s.bases}`); location.assign('/search'); };
  if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
}
function listen() {
  const change = (key, value) => { filter[key] = value; samplesShown = 12; redraw(); };
  $('where').onclick = e => {
    const b = e.target.closest('.hb');
    if (!b) return;
    const { k, v } = b.dataset;
    change(k, filter[k] === v ? '' : v);
    document.querySelector(`.hb[data-k="${k}"][data-v="${CSS.escape(v)}"]`)?.focus();
  };
  $('fil').onchange = e => { const k = e.target.dataset.k; change(k, e.target.value); $(`f-${k}`).focus(); };
  $('q').oninput = e => { words = e.target.value.trim().toLowerCase(); samplesShown = 12; drawFilters(); drawSamples(); drawMap(); };
  $('sort').onchange = drawSamples;
  $('clear').onclick = () => { filter = {}; words = $('q').value = ''; samplesShown = 12; redraw(); $('q').focus(); };
  $('copy').onclick = e => say(e.target, copied());
  $('more-samples').onclick = () => { samplesShown += 25; drawSamples(); };
  $('more-studies').onclick = () => { studiesShown += 10; drawStudies(); };
  $('chips').onclick = e => {
    const b = e.target.closest('.chip');
    if (!b) return;
    kind = b.dataset.kind; studiesShown = 6; drawStudies();
    document.querySelector(`.chip[data-kind="${kind}"]`).focus();
  };
  $('map').onclick = e => {
    const dot = e.target.closest('.yes');
    if (!dot) return;
    document.querySelector('.yes.on')?.classList.remove('on');
    dot.classList.add('on');
    const r = s.samples[dot.dataset.i];
    $('spot').innerHTML = `<b>${E(place(r))}</b>${when(r) ? `, ${when(r)}` : ''}. ${E(capital([r.material || r.material_group, r.habitat].filter(Boolean).join(', ')) || 'Material not stated')}, ${percent(r.share)} of reads. ${E(study[r.study]?.title || r.study)}`;
  };
}

function sorry(e) {
  $('top').innerHTML = `<div class="in wait"><h1 class="long">${e.code === 'several' ? 'Several sequences match' : e.code === 'not_found' ? 'No sequence with that ID' : 'This page did not load'}</h1>
<p>${e.code === 'several' ? 'More than one sequence starts with that ID. Pick the one you mean.' : e.code === 'not_found' ? 'The preview holds MycoMap’s specimen sequences and those found in two or more of the pilot’s samples. A sequence seen in only one sample is not in it yet.' : E(e.message)}</p>
${(e.ids || []).map(id => `<p><a href="/sequences/${E(id)}">${E(typeof id === 'string' ? short(id) : '')}</a></p>`).join('')}<p><a href="/search">Search with your own sequence</a></p></div>`;
}
const id = decodeURIComponent(location.pathname.split('/').pop()), region = new URLSearchParams(location.search).get('region');
Promise.all([json(`/api/v1/sequences/${encodeURIComponent(id)}${region ? `?region=${encodeURIComponent(region)}` : ''}`), json('/data/land.json'), json('/data/pilot.json')])
  .then(([sequence, l, p]) => { s = sequence; land = l; pilot = p; draw(); }).catch(sorry);
}
