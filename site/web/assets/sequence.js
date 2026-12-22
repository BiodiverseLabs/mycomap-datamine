// One sequence: where it has been found, how strong the evidence is, its closest voucher, its studies and its samples.
{
const $ = id => document.getElementById(id), F = n => Number(n).toLocaleString('en-US');
const E = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const many = (n, one, more = `${one}s`) => `${F(n)} ${n === 1 ? one : more}`;
const short = id => `DM ${id.slice(0, 4)} ${id.slice(4, 8)} ${id.slice(8, 12)}`;
const styled = n => { const m = /^(.*?)( sp\. '.*| sp\..*)$/.exec(n); return m ? `<i>${E(m[1])}</i>${E(m[2])}` : n ? `<i>${E(n)}</i>` : 'No name'; };
const capital = t => t.charAt(0).toUpperCase() + t.slice(1);
const unique = list => [...new Set(list.filter(Boolean))];
const tally = list => [...list.reduce((m, v) => m.set(v, (m.get(v) || 0) + 1), new Map())].sort((a, b) => b[1] - a[1]);
const percent = v => v >= .1 ? `${Math.round(v * 100)}%` : v >= .001 ? `${(v * 100).toFixed(1)}%` : v > 0 ? 'under 0.1%' : '0%';
const safe = url => /^https:\/\//.test(url || '') ? E(url) : '';
const link = (url, text) => safe(url) ? `<a href="${safe(url)}">${text}</a>` : text;
const ncbi = (kind, id) => `https://www.ncbi.nlm.nih.gov/${kind}/${encodeURIComponent(id)}`;
const studyLink = id => `https://www.ncbi.nlm.nih.gov/sra/?term=${encodeURIComponent(id)}`;
const json = path => fetch(path).then(async r => { const body = await r.json(); if (!r.ok) throw Object.assign(new Error(body.error?.message || 'It did not load.'), body.error); return body; });

/** "2017-05-18" as "May 2017". The day says little here and is often made up by the submitter's form. */
function month(date) {
  const m = /^(\d{4})(?:-(\d\d))?/.exec(date || '');
  return !m ? '' : m[2] ? new Date(Date.UTC(m[1], m[2] - 1, 1)).toLocaleDateString('en-US', { month: 'long', year: 'numeric', timeZone: 'UTC' }) : m[1];
}
const span = dates => { const d = unique(dates).sort(), [a, b] = [month(d[0]), month(d.at(-1))]; return !a ? '' : a === b ? a : `${a} to ${b}`; };
const when = r => span([r.collected_from, r.collected_to]);
const place = r => [r.state, r.country === 'USA' && r.state ? '' : r.country].filter(Boolean).join(', ') || 'Place not stated';
const from = v => [v.state, v.country === 'US' && v.state ? '' : v.country].filter(Boolean).join(', ') || 'Place not stated';
const grown = r => /^greenhouse/.test(r.setting || '');
const size = share => share >= .01 ? 17 : share >= .001 ? 12 : 8;

const ICONS = {
  papers: '<path d="M4 5a2 2 0 0 1 2-2h5v17H6a2 2 0 0 0-2 2zM20 5a2 2 0 0 0-2-2h-5v17h5a2 2 0 0 1 2 2z"/>', map: '<path d="M12 21s-7-6-7-11a7 7 0 0 1 14 0c0 5-7 11-7 11z"/><circle cx="12" cy="10" r="2.5"/>',
  evidence: '<path d="M4 20V10M10 20V4M16 20v-7M21 20H3"/>', voucher: '<path d="M12 4C7 4 3 8 3 12h18c0-4-4-8-9-8zM10 12v5a2 2 0 0 0 4 0v-5"/>', table: '<path d="M3 5h18v14H3zM3 10h18M9 5v14"/>',
  similar: '<path d="M8 4v16M16 4v16M8 8h8M8 16h8"/>', details: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8v.1"/>', download: '<path d="M12 4v11M7 11l5 5 5-5M4 20h16"/>',
};
const card = (id, icon, title, body, extra = '') => `<section class="card" id="${id}"><header><h2><svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[icon]}</svg>${title}</h2>${extra}</header><div>${body}</div></section>`;
const facts = rows => `<dl>${rows.map(([a, b]) => `<div><dt>${a}</dt><dd>${b}</dd></div>`).join('')}</dl>`;

let s, land, pilot, checked, vouchers, flagged;
let group = '', by = 'material_group', samplesShown = 8, vouchersShown = 5, studiesShown = 5;
/** Where each grouping sits in a row of the pilot's sample list. */
const COLUMN = { material_group: 2, habitat: 3 };
const groupOf = r => r[by] || 'Not stated', inGroup = r => !group || groupOf(r) === group;

// ---------------------------------------------------------------- the parts of the page

function heading() {
  const c = s.counts, names = tally(vouchers.filter(v => v.name_counted).map(v => v.name)), named = names.reduce((n, x) => n + x[1], 0), near = s.nearest_vouchers[0];
  const region = s.region, one = c.studies === 1;
  const text = !s.complete ? `A partial ${region}${names.length ? ` from ${many(vouchers.length, 'record')}, ${names.length === 1 ? `named ${styled(names[0][0])}` : `${F(names[0][1])} of them named ${styled(names[0][0])}`}` : ''}. The sequence stops before the end of the region, so it can fit more than one full sequence.`
    : names.length > 1 ? `${F(names[0][1])} of the ${F(named)} named voucher specimens with exactly this ${region} are ${styled(names[0][0])}. <b>${names.length === 2 ? `${F(names[1][1])} ${names[1][1] === 1 ? 'is' : 'are'} named ${styled(names[1][0])}.` : `${F(named - names[0][1])} carry other names.`}</b> ${region} alone cannot always separate close species.`
      : names.length ? `${many(named, 'voucher specimen')} with exactly this ${region} ${named === 1 ? 'is' : 'are'} named ${styled(names[0][0])}. ${region} alone cannot always separate close species.`
        : `${vouchers.length ? `${many(vouchers.length, 'voucher or type record')} ${vouchers.length === 1 ? 'has' : 'have'} exactly this ${region}, but none has a confirmed species name.` : `No voucher has this ${region}.`}${near ? ` The nearest named one is ${styled(near.name)}, ${near.identity}% similar. That is a neighbor, not a name for this sequence.` : ' No named voucher is within 20% of it.'}`;
  const tiles = [
    ['where', 'Found in', c.samples ? many(c.samples, 'sample') : 'No public sample', c.samples ? `of ${F(c.samples_checked)} checked, in ${many(unique(s.samples.map(r => r.state || r.country)).length, 'place')}` : `of ${F(c.samples_checked)} checked in the pilot`, !c.samples],
    ['evidence', 'Evidence', !c.samples ? vouchers.length ? 'Voucher only' : 'No sample yet' : one ? 'Not yet replicated' : many(c.studies, 'study', 'studies'), !c.samples ? 'not seen in the pilot’s studies' : one ? `${many(c.reads, 'read')} in 1 study` : `${many(c.reads, 'read')} in all`, c.studies < 2],
    ['voucher', 'Closest voucher', vouchers.length ? 'Exact match' : near ? `${near.identity}% similar` : 'None close', vouchers.length ? many(vouchers.length, 'record') + (names.length > 1 ? `, ${F(named - names[0][1])} with another name` : '') : near ? styled(near.name) : 'within 20%', !vouchers.length],
  ];
  return `<section class="card"><div class="top"><p class="id">Sequence · ${region} · ${many(s.length, 'base')}${s.complete ? '' : ' · partial'}</p><h1>${short(s.id)}</h1><p>${text}</p></div>
<div class="three">${tiles.map(([to, label, value, note, soft]) => `<a href="#${to}"><span>${label}</span><b${soft ? ' class="soft"' : ''}>${value}</b><span>${note}</span></a>`).join('')}</div>
<nav class="jump" aria-label="More on this page">${c.samples ? '<a href="#studies">Studies and papers</a><a href="#samples">Samples and metadata</a>' : ''}<a href="#similar">Similar sequences</a><a href="#use">Use this data</a></nav></section>`;
}

const key = (r, fill, label) => `<span><svg viewBox="0 0 14 14"><circle cx="7" cy="7" r="${r}" ${fill ? `fill="${fill}"` : 'class="no"'}/></svg>${label}</span>`;
function where() {
  const lost = s.samples.filter(r => !r.map).length;
  return card('where', 'map', 'Where it has been found', `<div class="where"><div><svg class="map" id="map" viewBox="90 10 800 780" role="img" aria-label="Map of the samples checked in the USA, Canada and Mexico, with those holding this sequence marked"></svg>
<p class="key">${key(3, '#4f7a16', 'Under 0.1% of reads')}${key(4.6, '#4f7a16', '0.1 to 1%')}${key(7, '#4f7a16', '1% or more')}${key(4, '', 'Checked, not detected')}${s.samples.some(r => r.map && grown(r)) ? key(4.6, '#a36a48', 'Greenhouse or laboratory') : ''}</p>
<label class="tog"><input type="checkbox" id="all" checked> Show samples where it was not detected</label>
<p class="say" id="say" aria-live="polite">${s.counts.samples ? 'Select a filled dot to see its sample. ' : ''}${lost ? `${many(lost, 'sample')} without usable coordinates ${lost === 1 ? 'is' : 'are'} not on the map. ` : ''}Blank areas have no samples here, which says nothing about the fungus.</p></div>
<div><h3>Share of samples with it</h3><div class="sw" role="group" aria-label="Group samples by"><button type="button" data-by="material_group">What was sampled</button><button type="button" data-by="habitat">Habitat</button></div><div id="groups"></div></div></div>`);
}

function evidence() {
  const c = s.counts, k = s.checks, bins = pilot.bins[s.region], total = bins.reduce((n, b) => n + b[2], 0);
  const mine = bins.findIndex(([lo, hi]) => c.studies >= lo && (hi === null || c.studies <= hi)), asMany = bins.slice(mine).reduce((n, b) => n + b[2], 0) / total;
  const name = ([lo, hi]) => lo === hi ? lo : hi === null ? `${lo} or more` : `${lo} to ${hi}`;
  const lead = !c.samples ? `Not found in any of the pilot's ${F(c.samples_checked)} samples with ${s.region} reads. That is a small part of the public data, so it says little about where the fungus lives.`
    : c.studies === 1 ? `Seen in one study so far. It stays on record and gains support if another study turns up the same sequence.`
      : `Seen in ${F(c.studies)} separate studies. ${asMany < .001 ? 'Fewer than 1 in 1,000' : `About ${(100 * asMany).toFixed(1)}% of`} ${s.region} sequences in the pilot were seen in ${bins[mine][0]} or more.`;
  const years = unique(s.samples.flatMap(r => [r.collected_from, r.collected_to]).map(d => d?.slice(0, 4))).sort(), centers = unique(s.studies.map(x => x.center)).length;
  return card('evidence', 'evidence', 'How strong the evidence is', `<p class="lead">${lead}</p>${c.samples ? `<div class="ev"><div><h3>Replication</h3>${facts([
    ['Studies', F(c.studies)], ['Samples', F(c.samples)], ['Submitting centers', centers || 'Not stated'], ['Sequencer models', F(unique(s.samples.map(r => r.instrument)).length)],
    ['Collection years', years.length ? years.length === 1 ? years[0] : `${years[0]} to ${years.at(-1)}` : 'Not stated'], ['Reads in total', F(c.reads)], ['Largest share of a sample', percent(Math.max(...s.samples.map(r => r.share)))]])}</div>
<div><h3>Quality checks</h3>${facts([
    ['Samples with only one read of it', `${F(s.samples.filter(r => r.reads === 1).length)} of ${F(c.samples)}`], ['Samples where it could be a copying error of a commoner sequence', `${F(k.possible_copying_error)} of ${F(c.samples)}`],
    ['Negative controls with it', `${F(k.negative_controls)} of ${F(pilot.negatives)}`], ['Mock communities with it', `${F(k.mock_communities)} of ${F(pilot.mocks)}`], ['Chimera', 'Not checked yet'], ['Known contaminant', 'Not checked yet']])}</div></div>
<p class="note">Copying error: a repeated sequence one base away has at least 10 times the reads in the same sample. A mock community is a known mixture made in a laboratory. Studies can share a lab or a contaminant, so many studies is support, not proof.</p>
<details><summary>Compare with all ${F(total)} ${s.region} sequences</summary><h3>Number of studies each sequence was seen in</h3><div class="hist short">${bins.map((b, i) => {
    const share = 100 * b[2] / total, me = i === mine ? 'me' : '';
    return `<span class="${me}">${name(b)}</span><i class="${me}" style="width:${share}%"></i><span class="${me}">${share >= 1 ? Math.round(share) : share >= .1 ? share.toFixed(1) : share >= .01 ? share.toFixed(2) : 'under 0.01'}%${me ? ' · this one' : ''}</span>`;
  }).join('')}</div></details>` : ''}`);
}

function voucherCard() {
  const names = tally(vouchers.filter(v => v.name_counted).map(v => v.name)), type = s.nearest_type, region = s.region;
  const wrong = flagged.length ? ` ${many(flagged.length, 'other record')} with these bases ${flagged.length === 1 ? 'is' : 'are'} flagged as a contaminant or as the wrong sequence, and ${flagged.length === 1 ? 'is' : 'are'} left out here.` : '';
  const list = vouchers.length ? `<p class="lead">${many(vouchers.length, 'voucher or type record')} ${vouchers.length === 1 ? 'has' : 'have'} exactly this ${s.complete ? '' : 'partial '}${region}.</p>${names.length > 1 ? `<p class="warn"><b>Names differ.</b> ${names.slice(0, 6).map(([n, c]) => `${F(c)} ${c === 1 ? 'is' : 'are'} named ${styled(n)}`).join(', ')}${names.length > 6 ? `, and ${F(names.length - 6)} more names` : ''}. The same ${region} can be shared by close species, or a record can be wrong.</p>` : ''}
<table class="stack"><thead><tr><th>Record</th><th>Name on record</th><th>Collected</th><th>Notes</th></tr></thead><tbody id="vouchers"></tbody></table><p class="after"><button class="b" id="more-vouchers" type="button">Show 25 more</button></p>
<p class="note">Names count only when the record is validated and named at least to genus.${wrong}</p>`
    : `<p class="lead">No voucher has exactly this ${region}.${s.counts.samples ? ` A collection that matched it would tie ${many(s.counts.samples, 'environmental sample')} to a specimen.` : ''}</p>${s.nearest_vouchers.length ? `<table class="stack"><thead><tr><th>Nearest named specimens</th><th>${region} similarity</th><th>Collected</th></tr></thead><tbody>${s.nearest_vouchers.map(v =>
      `<tr><td>${link(v.url, styled(v.name))}<small>${E([v.family, v.order].filter(Boolean).join(', '))}</small></td><td data-l="${region} similarity">${v.identity}%</td><td>${E(from(v))}<small>${month(v.collected)}</small></td></tr>`).join('')}</tbody></table>` : ''}${wrong ? `<p class="note">${wrong}</p>` : ''}`;
  return card('voucher', 'voucher', 'Closest voucher', `${list}<p class="say2"><b>Closest type record:</b> ${type ? `${link(type.url, styled(type.name))}, ${E(type.id)}, ${type.identity}% similar. Many species have no type record with ${region}, so the closest can be distant.` : 'none is 80% similar or more.'}</p>`);
}
function drawVouchers() {
  if (!$('vouchers')) return;
  $('vouchers').innerHTML = vouchers.slice(0, vouchersShown).map(v => `<tr><td>${link(v.url || (v.genbank && ncbi('nuccore', v.genbank)), E(v.record_number || v.id))}${/^MM\d+$/.test(v.id) ? `<small><a href="https://mycomap.org/sequences/${v.id.slice(2)}">${v.id} on MycoMap</a></small>` : ''}</td>
<td>${styled(v.name)}</td><td>${E(from(v))}<small>${month(v.collected)}</small></td><td>${[v.type && 'type', v.validated && 'validated', v.in_fungarium && 'in a fungarium'].filter(Boolean).join(', ')}</td></tr>`).join('');
  $('more-vouchers').hidden = vouchers.length <= vouchersShown;
}

/** Studies with a stated place first, then those with papers, then by samples. */
const ranked = () => s.studies.map(x => ({ ...x, samples: s.samples.filter(r => r.study === x.id) }))
  .sort((a, b) => !!b.sample_places?.length - !!a.sample_places?.length || b.papers.some(p => p.confirmed) - a.papers.some(p => p.confirmed) || b.papers.length - a.papers.length || b.samples.length - a.samples.length);
function studiesCard() {
  const all = s.studies, sure = all.filter(x => x.papers.some(p => p.confirmed)).length, maybe = all.filter(x => x.papers.length).length - sure, none = all.length - sure - maybe, stated = all.filter(x => x.sample_places?.length).length;
  const lead = all.length === 1 ? sure ? `This study has ${many(all[0].papers.length, 'paper')}.` : maybe ? 'This study has a possible paper, not confirmed.' : 'No paper has been found for this study yet.'
    : `${F(sure)} of ${F(all.length)} studies have a paper${maybe ? `, ${F(maybe)} more ${maybe === 1 ? 'has' : 'have'} a possible one` : ''}${none ? `, and ${F(none)} ${none === 1 ? 'has' : 'have'} none found yet` : ''}.${stated ? ` For ${F(stated)}, a paper or GlobalFungi says where the samples came from.` : ''}`;
  return card('studies', 'papers', 'Studies and papers', `<p class="lead">${lead}</p><a class="lib" href="https://library.mycomap.org"><img src="/assets/library-logo.png" alt="" width="35" height="48"><span><span class="ln"><b>MycoMap</b> Library</span><small>MycoMap’s separate site for mushroom and fungus literature. Papers it holds will open there.</small></span></a>
<div id="study-list"></div><p class="after"><button class="b" id="more-studies" type="button">Show 10 more studies</button></p><p class="note">Places are summarized in our own words. A paper that the Library doesn't hold yet opens at its publisher.</p>`);
}
const byline = p => [p.authors.length && E(p.authors.join(', ')) + (p.author_count > p.authors.length ? ` and ${many(p.author_count - p.authors.length, 'other')}` : ''), E([p.year, p.journal].filter(Boolean).join(' · '))].filter(Boolean).join(' · ');
const doi = d => `https://doi.org/${encodeURI(d).replaceAll('#', '%23')}`;
const paperLink = p => p.library_id ? `https://library.mycomap.org/works/${encodeURIComponent(p.library_id)}` : doi(p.doi);
function drawStudies() {
  const list = ranked();
  $('study-list').innerHTML = list.slice(0, studiesShown).map(x => {
    const places = unique(x.samples.map(place)), dates = span(x.samples.flatMap(r => [r.collected_from, r.collected_to]));
    const said = (x.sample_places || []).map(p => { const paper = x.papers.find(q => q.doi === p.source); return `<p>${E(p.where)} <span>From ${paper ? `${E(paper.authors[0])}${paper.author_count > 1 ? ' and others' : ''}, ${E(paper.year)}` : 'GlobalFungi'}${p.covers === 'study' ? '. Describes the whole study' : ''}.</span></p>`; }).join('');
    return `<article class="stu"><h3><a href="${studyLink(x.id)}">${E(x.title || x.id)}</a></h3><p class="meta">Study ${E(x.id)}${x.center ? ` · ${E(x.center)}` : ''}</p>${said ? `<div class="said"><h4>Where the samples came from</h4>${said}</div>` : ''}
${x.papers.length ? `<h4>${x.papers.length === 1 ? 'Paper' : 'Papers'}</h4><ul class="pap">${x.papers.map(p => `<li><a href="${E(paperLink(p))}">${E(p.title)}</a><small>${byline(p)}${p.library_id ? ` · <a href="${E(doi(p.doi))}">Publisher</a>` : ''}</small>${p.confirmed ? '' : '<small class="un">Possible match, not confirmed</small>'}</li>`).join('')}</ul>` : '<p class="none"><b>No paper found yet.</b> The details below come from the archive only.</p>'}
<details><summary>${many(x.samples.length, 'sample')} here: ${E(places.slice(0, 3).join('; '))}${places.length > 3 ? ' and more' : ''}, ${dates || 'date not stated'}</summary><ul class="sam">${x.samples.map(r =>
      `<li><a href="${ncbi('biosample', r.id)}">${E(r.id)}</a> ${E([place(r), when(r) || 'date not stated', r.material || 'material not stated', r.habitat].filter(Boolean).join(' · '))}</li>`).join('')}</ul></details></article>`;
  }).join('');
  $('more-studies').hidden = list.length <= studiesShown;
}

const samplesCard = () => card('samples', 'table', 'Samples and their metadata', `<table class="stack"><thead><tr><th>Study</th><th>Place and date</th><th>Sampled from</th><th class="r">Share of reads</th></tr></thead><tbody id="sample-rows"></tbody></table><p class="after"><button class="b" id="more-samples" type="button">Show 25 more</button></p>
<p class="note">Terms are standardized from the submitters' records, and the downloaded table keeps the original words. * Known only from the study's title or abstract, so it may not fit every sample.</p>`,
'<label class="head-note">Sort by <select id="sort"><option value="">Share of reads</option><option value="new">Newest</option><option value="place">Place</option></select></label><span id="sample-count" class="head-note"></span>');
function drawSamples() {
  const list = s.samples.filter(inGroup), order = $('sort').value, study = Object.fromEntries(s.studies.map(x => [x.id, x]));
  if (order === '') list.sort((a, b) => b.share - a.share);
  if (order === 'new') list.sort((a, b) => String(b.collected_from || '').localeCompare(String(a.collected_from || '')));
  if (order === 'place') list.sort((a, b) => place(a).localeCompare(place(b)));
  const guess = basis => basis === 'study' ? ' *' : '';
  $('sample-rows').innerHTML = list.slice(0, samplesShown).map(r => {
    const x = study[r.study] || {}, papers = (x.papers || []).filter(p => p.confirmed);
    return `<tr><td><a href="${ncbi('sra', r.run)}">${E(x.title || r.study)}</a><small>${papers.length ? `${papers.length === 1 ? 'Paper' : 'Papers'}: ${papers.slice(0, 3).map(p => `<a href="${E(paperLink(p))}">${E(p.authors[0] || 'Paper')}${p.author_count > 1 ? ' and others' : ''}, ${E(p.year)}</a>`).join('; ')}${papers.length > 3 ? ` and ${papers.length - 3} more` : ''} · ` : ''}${E(x.center || '')}</small></td>
<td data-l="Place">${E(place(r))}<small>${when(r) || 'Date not stated'}</small>${r.ecoregion ? `<small>${E(r.ecoregion)}</small>` : ''}</td><td data-l="Sampled from">${r.material ? E(capital(r.material)) + guess(r.material_basis) : 'Not stated'}${r.habitat ? `<small>${E(capital(r.habitat))}${guess(r.habitat_basis)}</small>` : ''}${grown(r) && !/greenhouse/.test(r.habitat || '') ? '<small>Greenhouse or laboratory</small>' : ''}${r.host ? `<small>${r.host_relation === 'sampled' ? 'Host' : 'With'}: ${r.host_common_name ? `${E(r.host_common_name)}, ` : ''}<i>${E(r.host)}</i></small>` : ''}</td>
<td class="r" data-l="Share of ${s.region} reads">${percent(r.share)}<small>${F(r.reads)} of ${F(r.region_reads)}</small></td></tr>`;
  }).join('');
  $('sample-count').textContent = many(list.length, 'sample') + (group ? `, ${group.toLowerCase()}` : '');
  $('more-samples').hidden = list.length <= samplesShown;
}

const similarCard = () => {
  const n = s.similar.by_differences, list = s.similar.most_widespread;
  return card('similar', 'similar', 'Similar sequences', list.length ? `<ul class="sim">${list.map(x => `<li><a href="/sequences/${x.id}">${short(x.id)}</a><small>${many(x.differences, 'base')} different · ${many(x.studies, 'study', 'studies')}</small></li>`).join('')}</ul>
<p class="note">The most widespread of those within three bases. ${many(n[1], 'repeated sequence')} ${n[1] === 1 ? 'is' : 'are'} one base away, ${F(n[2])} two and ${F(n[3])} three. They are never merged with this one.</p>` : '<p class="note">None of the pilot’s repeated sequences is within three bases.</p>');
};
const side = () => {
  const api = `/api/v1/sequences/${s.id}?region=${s.region}`;
  return card('use', 'download', 'Use this data', `<div class="acts">${s.counts.samples ? `<a class="b" href="${api}&amp;format=tsv" download="DM${s.id.slice(0, 12)}-samples.tsv">Download the sample table</a>` : ''}<a class="b" href="${api}&amp;format=fasta" download="DM${s.id.slice(0, 12)}.fasta">Download FASTA</a><a class="b" href="${api}">Open as JSON</a><button class="b" type="button" id="near">Search for close matches</button></div>
<p class="note">CC BY 4.0. More on <a href="/downloads">Downloads and API</a>.</p>`) + similarCard()
    + card('details', 'details', 'Details', `<dl class="facts"><div><dt>Region</dt><dd>${s.region}, ${s.complete ? 'complete' : 'partial'}</dd></div><div><dt>Length</dt><dd>${many(s.length, 'base')}</dd></div><div><dt>Edition</dt><dd>${E(s.edition)}</dd></div></dl><h3>Full ID</h3><code>${s.id}</code><details><summary>Show the bases</summary><code>${E(s.bases)}</code></details>`);
};

// ---------------------------------------------------------------- the map and its groups

function drawMap() {
  $('map').innerHTML = `<path class="land" d="${land.paths.join('')}"/>`
    + checked.filter(p => p[0] !== null).map(p => `<circle class="no${group && (p[COLUMN[by]] || 'Not stated') !== group ? ' off' : ''}" cx="${p[0]}" cy="${p[1]}" r="4"/>`).join('')
    + s.samples.map((r, i) => !r.map ? '' : `<circle class="yes${grown(r) ? ' lab' : ''}${inGroup(r) ? '' : ' off'}" data-i="${i}" cx="${r.map[0]}" cy="${r.map[1]}" r="${size(r.share)}"><title>${E(place(r))}: ${percent(r.share)} of reads</title></circle>`).join('');
}
function drawGroups() {
  const found = Object.fromEntries(tally(s.samples.map(groupOf)));
  const rows = tally(checked.map(p => p[COLUMN[by]] || 'Not stated')).map(([name, of]) => ({ name, of, n: found[name] || 0 }))
    .sort((a, b) => (a.name === 'Not stated') - (b.name === 'Not stated') || b.n / b.of - a.n / a.of || b.of - a.of);
  const full = Math.max(.2, ...rows.map(r => r.n / r.of)), without = rows.filter(r => !r.n), withIt = rows.filter(r => r.n);
  $('groups').innerHTML = withIt.map(r => `<button type="button" class="hb" data-group="${E(r.name)}" aria-pressed="${group === r.name}"><span>${percent(r.n / r.of)} · ${F(r.n)} of ${F(r.of)}</span>${E(capital(r.name))}<span class="bar" style="float:none"><i style="width:${100 * r.n / r.of / full}%"></i></span></button>`).join('')
    + (without.length ? `<p class="zero">Not detected in: ${without.map(r => `${E(r.name.toLowerCase())} (0 of ${F(r.of)})`).join(', ')}.</p>` : '') + (withIt.length ? `<p class="note">Select a row to filter the map and the sample list. A full bar is ${percent(full)}.</p>` : '');
  for (const b of document.querySelectorAll('[data-by]')) b.setAttribute('aria-pressed', b.dataset.by === by);
}
function regroup() { samplesShown = 8; drawGroups(); drawMap(); if (s.counts.samples) drawSamples(); }

// ---------------------------------------------------------------- putting it together

function draw() {
  vouchers = s.vouchers.filter(v => !v.flags); flagged = s.vouchers.filter(v => v.flags);
  checked = pilot.samples.filter(p => p[s.region === 'ITS1' ? 4 : 5] > 0);
  document.title = `${short(s.id)} | MycoMap DataMine`;
  $('cid').textContent = short(s.id); $('crumb-region').textContent = `${s.region} ›`;
  $('scope').textContent = `Based on the first pilot: ${F(s.counts.samples_checked)} public samples with ${s.region} reads, compared by exact match.`;
  $('body').innerHTML = heading() + where() + evidence() + voucherCard() + (s.counts.samples ? studiesCard() + samplesCard() : '');
  $('side').innerHTML = side();
  regroup(); drawVouchers();
  if (s.counts.samples) {
    drawStudies();
    $('more-studies').onclick = () => { studiesShown += 10; drawStudies(); };
    $('more-samples').onclick = () => { samplesShown += 25; drawSamples(); };
    $('sort').onchange = drawSamples;
  }
  if ($('more-vouchers')) $('more-vouchers').onclick = () => { vouchersShown += 25; drawVouchers(); };
  $('all').onchange = e => $('map').classList.toggle('hide', !e.target.checked);
  $('groups').onclick = e => {
    const b = e.target.closest('[data-group]');
    if (!b) return;
    group = group === b.dataset.group ? '' : b.dataset.group;
    const name = b.dataset.group;
    regroup();
    $('groups').querySelector(`[data-group="${CSS.escape(name)}"]`)?.focus();
  };
  for (const b of document.querySelectorAll('[data-by]')) b.onclick = () => { by = b.dataset.by; group = ''; regroup(); };
  $('map').onclick = e => {
    const dot = e.target.closest('.yes');
    if (!dot) return;
    for (const other of document.querySelectorAll('.yes.on')) other.classList.remove('on');
    dot.classList.add('on');
    const r = s.samples[dot.dataset.i];
    $('say').innerHTML = `<b>${E(place(r))}</b>, ${when(r) || 'date not stated'}. ${E([capital(r.material || 'material not stated'), r.habitat, grown(r) && 'greenhouse or laboratory'].filter(Boolean).join(', '))}. ${percent(r.share)} of reads. <a href="${ncbi('sra', r.run)}">${E(r.run)}</a>`;
  };
  $('near').onclick = () => { sessionStorage.setItem('datamine-search', `>${short(s.id)} ${s.region}\n${s.bases}`); location.assign('/search'); };
  if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
}

function sorry(e) {
  $('side').innerHTML = '';
  $('body').innerHTML = `<section class="card"><div class="sorry"><h1>${e.code === 'several' ? 'Several sequences match' : e.code === 'not_found' ? 'No sequence with that ID' : 'This page did not load'}</h1>
<p>${e.code === 'several' ? 'More than one sequence starts with that ID. Pick the one you mean.' : e.code === 'not_found' ? 'The preview holds MycoMap’s voucher sequences and those found in two or more of the pilot’s samples. A sequence seen in only one sample is not in it yet.' : E(e.message)}</p>
${(e.ids || []).map(id => `<p><a href="/sequences/${E(id)}">${E(typeof id === 'string' ? short(id) : '')}</a></p>`).join('')}<p><a href="/search">Search with your own sequence</a></p></div></section>`;
}
const id = decodeURIComponent(location.pathname.split('/').pop()), region = new URLSearchParams(location.search).get('region');
Promise.all([json(`/api/v1/sequences/${encodeURIComponent(id)}${region ? `?region=${encodeURIComponent(region)}` : ''}`), json('/data/land.json'), json('/data/pilot.json')])
  .then(([sequence, l, p]) => { s = sequence; land = l; pilot = p; draw(); }).catch(sorry);
}
