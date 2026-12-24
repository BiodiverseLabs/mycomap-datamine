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
const PAGE = 25, KINDS = { negative: 'Negative control', positive: 'Mock community or other positive control' };

const REGIONS = ['ITS1', 'ITS2', ...LOCI.windows];
let regions = ['ITS1', 'ITS2']; // those with reads in this study's searched samples
let s, region = '', rows = [], total = 0, job = 0, hideErrors = false;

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
<td data-l="Archive">${/^SAM/.test(r.id) ? `<a href="${ncbi('biosample', r.id)}">${E(r.id)}</a> ` : ''}<a href="${ncbi('sra', r.run)}">${E(r.run)}</a></td></tr>`;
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
<td data-l="Archive">${/^SAM/.test(c.biosample) ? `<a href="${ncbi('biosample', c.biosample)}">${E(c.biosample)}</a> ` : ''}<a href="${ncbi('sra', c.run)}">${E(c.run)}</a>${c.runs > 1 ? `<small>and ${many(c.runs - 1, 'other')}</small>` : ''}</td></tr>`;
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
/** What the study's own controls held of one sequence, or nothing if none of that kind was read. */
const own = q => [['negative', 'negative'], ['positive', 'positive or mock']].filter(([k]) => q[`own_${k}_runs`] > 0)
  .map(([k, label]) => `${many(q[`own_${k}_reads`], 'read')} in ${F(q[`own_${k}_runs`])} ${label}`).join('<br>') || 'Not seen';
const hasOwn = () => s.controls?.some(read);
const outOf = (n, of) => n ? `${F(n)}${of ? ` of ${F(of)}` : ''}` : '–';
const checked = q => s.checked_against.by_region?.[q.region] || s.checked_against;
const sequenceRow = q => `<tr><td><a href="/sequences/${q.id}?region=${q.region}">${short(q.id)}</a>${q.likely_error ? '<span class="tag">Likely error</span>' : ''}</td><td data-l="Region">${LOCI.region(q.region)}${q.fungal ? `<small>${LOCI.fungal(q.fungal)}</small>` : ''}</td><td class="r" data-l="Reads here">${F(q.reads_here)}</td>
<td class="r" data-l="Studies with it">${F(q.studies)}</td><td class="r" data-l="Samples with it">${F(q.samples)}</td>${hasOwn() ? `<td data-l="In this study’s controls">${own(q)}</td>` : ''}<td class="r" data-l="All negative controls with it">${outOf(q.negative_controls, checked(q).negative_controls)}</td><td class="r" data-l="All mock communities with it">${outOf(q.mock_communities, checked(q).mock_communities)}</td><td data-l="Specimens with the same bases">${q.specimen_name ? `${styled(q.specimen_name)}<small>${many(q.specimens, 'specimen')} in all</small>` : 'None'}</td></tr>`;

/** Reads the next sequences of the list. `fresh` starts it again, for another region. */
async function more(fresh) {
  const mine = fresh ? ++job : job, path = `/api/v1/studies/${encodeURIComponent(s.id)}/sequences`, only = `${region ? `region=${region}&` : ''}${hideErrors ? 'likely_errors=hide&' : ''}`;
  if (fresh) rows = [];
  $('more').disabled = true;
  const answer = await json(`${path}?${only}limit=${PAGE}&offset=${rows.length}`).catch(e => ({ failed: e.message }));
  if (mine !== job) return;
  $('more').disabled = false;
  if (answer.failed) { $('found').textContent = answer.failed; return; }
  rows.push(...answer.sequences); total = answer.total;
  $('list').innerHTML = rows.map(sequenceRow).join('');
  $('found').textContent = total ? `${many(total, 'sequence')}, those with the most reads first` : `No repeated ${region ? `${LOCI.region(region)} ` : onlyITS() ? 'ITS ' : ''}sequence was found in this study.`;
  // An edition made without the flags answers null, and then there is nothing to hide.
  if (rows.some(q => typeof q.likely_error === 'boolean')) $('errors').hidden = false;
  $('errors').setAttribute('aria-pressed', hideErrors);
  $('errornote').hidden = !hideErrors && !rows.some(q => q.likely_error);
  $('more').hidden = rows.length >= total;
  $('more').textContent = `Show ${F(Math.min(PAGE, total - rows.length))} more`;
  $('t').hidden = $('file').hidden = !total;
  $('file').href = `${path}?${only}limit=5000&format=tsv`;
  $('file').textContent = total > 5000 ? 'Download the first 5,000 (TSV)' : 'Download the list (TSV)';
  for (const b of $('regions').children) b.setAttribute('aria-pressed', b.dataset.r === region);
}

function draw() {
  regions = REGIONS.filter(g => s.searched.some(r => readsOf(r, g)));
  if (regions.every(g => LOCI.of(g) === 'ITS')) regions = ['ITS1', 'ITS2'];
  const n = s.samples_searched, unknown = '<small>Not stated</small>', list = (values, most = 6) => values?.length ? folded(values.map(E), most) : unknown;
  const reads = s.reads === null ? unknown : `${F(s.reads)}${s.reads_partial ? ' <small>or more</small>' : ''}`;
  document.title = `${s.title || s.id} | MycoMap DataMine`;
  if (location.pathname.split('/').pop() !== s.id) history.replaceState(null, '', `/studies/${encodeURIComponent(s.id)}${location.hash}`);
  $('top').innerHTML = `<div class="hero"><div class="in"><p class="kind"><a href="/studies">Studies</a> › ${E(s.id)}</p><h1>${E(s.title || s.id)}</h1>
<p class="by">${s.center ? `${E(s.center)}, released ` : 'Released '}${E(s.released)}. At NCBI: <a href="https://www.ncbi.nlm.nih.gov/sra/?term=${encodeURIComponent(s.id)}">${E(s.id)}</a>${s.bioproject ? `, <a href="${ncbi('bioproject', s.bioproject)}">${E(s.bioproject)}</a>` : ''}</p>
<p class="state${n ? '' : ' no'}">${n ? `<b>${F(n)} of its ${many(s.samples, 'sample')} ${n === 1 ? 'has' : 'have'} been searched.</b> <a href="#sequences">See the sequences found</a>` : `<b>Not searched yet.</b> The study is in the catalog, but its sequences ${s.loci && !['ITS', '18S', '28S'].some(l => s.loci[l]) ? 'are not searchable. DataMine compares only ITS, 18S and 28S so far, so it' : 'have not been collected. DataMine'} can’t say which fungi are in it.`}</p>
<dl class="about"><div><dt>Samples</dt><dd>${F(s.samples)}</dd></div>${controls()}<div><dt>Reads</dt><dd>${reads}</dd></div>${s.loci ? `<div><dt>Loci, with samples</dt><dd>${Object.entries(s.loci).sort((a, b) => b[1] - a[1]).map(([l, k]) => LOCI.chip(l, k)).join(' ') || '<small>Not settled</small>'}</dd></div>` : ''}${!s.loci || s.loci.ITS ? `<div><dt>ITS region</dt><dd>${E(s.region) || '<small>Not read</small>'}</dd></div>` : ''}<div><dt>Platform</dt><dd>${list(s.platforms)}</dd></div>
<div><dt>Status</dt><dd>${STATUS[s.status] || E(s.status)}</dd></div><div><dt>Where</dt><dd>${s.places.length ? folded(s.places.map(placeLink), 6) : unknown}</dd></div><div><dt>Sampled from</dt><dd>${list(s.sampled)}</dd></div><div><dt>Habitat</dt><dd>${list(s.habitats)}</dd></div>${s.hosts?.length ? `<div><dt>Host</dt><dd>${list(s.hosts)}</dd></div>` : ''}</dl>
<p class="note">Counts are for the study’s samples from the USA, Canada and Mexico${s.negative_controls || s.mock_communities ? ', control samples included' : ''}. <a href="/studies#screen">How studies are screened</a></p></div></div>
<section id="papers" class="cream"><div class="in"><h2>Papers</h2>${s.papers.length ? `<div class="papers">${s.papers.map(paper).join('')}</div>` : `<p class="sub">${n ? 'No paper found yet. What we know comes from the archive.' : 'This page shows papers only for studies that have been searched so far.'}</p>`}
${s.sample_places.map(p => `<p class="note">${E(p.where)}${p.covers === 'study' ? '. Describes the whole study' : ''}. <small>From ${s.papers.some(q => q.doi === p.source) ? 'the paper' : 'GlobalFungi'}, in our words.</small></p>`).join('')}</div></section>
${n ? `<section id="sequences"><div class="in"><h2>Sequences found</h2><p class="sub">Only sequences also found in at least one other searched sample are listed. ${onlyITS() ? '' : 'Regions are counted apart, because sequences of different regions can’t be compared. '}They have not been checked for chimeras or contamination yet.${s.checked_against.negative_controls ? ` The last columns say in how many of the ${F(s.checked_against.negative_controls)} ${onlyITS() ? '' : 'ITS '}negative controls searched (blanks) and ${F(s.checked_against.mock_communities)} mock communities (known mixtures made in a laboratory) each one also turned up, whichever study they belong to.` : ''}${hasOwn() ? ' “In this study’s controls” is about <a href="#controls">its own controls</a>, and counts only the first 10,000 reads of each.' : ''}</p>
<div class="bar"><span id="regions" role="group" aria-label="Region" style="display:contents">${[['', onlyITS() ? 'Both regions' : 'All regions'], ...regions.map(g => [g, LOCI.region(g)])].map(([r, label]) => `<button type="button" class="chip" data-r="${r}">${label}</button>`).join('')}</span><button type="button" class="chip" id="errors" hidden>Hide likely errors</button><a class="btn" id="file" download="${E(s.id)}-sequences.tsv" style="margin-inline-start:auto">Download</a></div>
<p class="note" id="errornote" hidden>“Likely error” means a sequence one base away has at least 200 times as many reads over all samples searched. Some are real close relatives.</p>
<p id="found" role="status">Loading the sequences…</p><table class="stack" id="t" hidden><thead><tr><th>Sequence</th><th>Region</th><th class="r">Reads here</th><th class="r">Studies with it</th><th class="r">Samples with it</th>${hasOwn() ? '<th>In this study’s controls</th>' : ''}<th class="r">All negative controls</th><th class="r">All mock communities</th><th>Specimens with the same bases</th></tr></thead><tbody id="list"></tbody></table><button type="button" class="btn more" id="more" hidden></button></div></section>
<section id="samples" class="cream"><div class="in"><h2>${n === 1 ? 'The sample searched' : 'Samples searched'}</h2><table class="stack"><thead><tr><th>Place</th><th>Collected</th><th>Sampled from</th>${onlyITS() ? regions.map(g => `<th class="r">${g} reads</th>`).join('') : '<th>Reads by region</th>'}<th>Archive</th></tr></thead><tbody>${s.searched.map(searchedRow).join('')}</tbody></table></div></section>` : ''}${controlList()}`;
  if ($('allcontrols')) $('allcontrols').onclick = e => { $('controlled').innerHTML = s.controls.map(controlRow).join(''); e.target.remove(); };
  if (!n) return;
  $('more').onclick = () => more(false);
  $('errors').onclick = () => { hideErrors = !hideErrors; more(true); };
  $('regions').onclick = e => { const b = e.target.closest('button'); if (b) { region = b.dataset.r; more(true); } };
  more(true);
  if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
}

json(`/api/v1/studies/${encodeURIComponent(decodeURIComponent(location.pathname.split('/').pop()))}`).then(study => { s = study; draw(); }).catch(e => {
  const missing = e.code === 'not_found';
  $('top').innerHTML = `<div class="in wait"><h1 class="long">${missing ? 'No study with that accession' : 'This page did not load'}</h1><p>${missing ? 'The catalog holds public studies from the USA, Canada and Mexico that contain or are likely to contain fungal barcode genes.' : E(e.message)}</p><p><a href="/studies">Browse all studies</a></p></div>`;
});
}
