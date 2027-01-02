// The search page, laid out like MycoBLAST: the box and its map, the DataMine matches, and MycoBLAST's databases beside them,
// each searched only when its tab is chosen.
{
const $ = id => document.getElementById(id), F = n => Number(n).toLocaleString('en-US');
const E = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const many = (n, one, more = `${one}s`) => `${F(n)} ${n === 1 ? one : more}`;
const VALIDATED = 1, TYPE = 2, FUNGARIUM = 4;
const LONGEST_LIST = 100, SHORTEST = 50, PAGE = 25, GENE_58S = 175;
const DATABASES = [['mycomap', 'MycoMap'], ['genbank', 'GenBank'], ['types', 'Types'], ['unite', 'UNITE'], ['trash', 'Trash']];
const ABOUT_DATABASE = {
  mycomap: 'Every sequence in MycoMap.', genbank: 'NCBI’s collection of published sequences.', types: 'Sequences from type specimens, in MycoMap and GenBank.',
  unite: 'The UNITE fungal ITS database and its species hypotheses.', trash: 'Sequences MycoMap’s curators have thrown out, to spot a shared problem.',
};

let job = 0, searched = .03, results = [], shown = 0, tab = 'datamine', region = '', cut = null, page = PAGE, hideErrors = false, hideOthers = false, onlySpecimens = false;
/** Whether searches look on GenBank too. The browser remembers it. */
let withGenBank = true;
try { withGenBank = localStorage.getItem('datamine-genbank') !== 'out'; } catch { /* storage is blocked */ }
let searchErrors = false, searchOthers = false; // whether likely errors, and what is likely not a fungus, were asked for where the server leaves them out
const moreToSearch = () => ({ ...(searchErrors && { likely_errors: 'show' }), ...(searchOthers && { non_fungi: 'show' }) });
const MERGE_AT = 99.2; // percent identical to the pasted sequence
let merge = { on: true, at: MERGE_AT }; // the DataMine tab shows everything this close as one result
// What each classic table is sorted by: a column's title, and whether the most comes first.
const FIRST_SORTS = { datamine: { by: 'Differences', down: false }, blast: { by: 'Adjusted, %', down: true } };
let sorts = { ...FIRST_SORTS };
/**
 * The saved search that these results are: its ID and `base`, the settings it was saved with. `versions` are its kept results, the first one first, and
 * `version` the number of the one on the page, or null when these results are not kept. `keeping` is on while the server keeps them, `notKept` says why it
 * could not, and `open` whether people who have not signed in can read them.
 */
let link = null;
let editionShown = null; // the data edition that the results on the page came from, or '' if it changed on the way
let stored = null; // for each pasted sequence its kept result, in saved.js, when the page shows a version of a link
let from = null; // the saved search these results were opened from
let open = new Map(); // row → which of its details is showing
let view = 'modern'; // or 'classic', which leaves nothing out
const limitBox = $('limit');
/** On /embed/search, the address of the site that shows this page inside its own, mycomap.org. See "inside another site" below. */
const shownBy = document.body.dataset.shownBy || '';
/** The ID of the cited result that this page shows, at /cited/<ID>: a saved result that is kept for good. It opens without a sign-in, and nothing can be searched on it. */
const cited = location.pathname.match(/^\/cited\/([\w-]+)$/)?.[1];
/** Whether someone who has not signed in reads the kept results of a link. They can look at everything that was kept, and search nothing. */
const reader = 'reader' in document.body.dataset;
let rows = new Map(); // row → what it holds, for the panel that opens under it

// ---------------------------------------------------------------- the server

/**
 * Inside another site. That site sends { type: 'search', name, bases, view } and is told how the search went: { type: 'ready' }, 'signed-out',
 * 'shown' with { matches, answer, note }, or 'failed' with { message }. Then { type: 'size', height } is the height of all that is drawn, now and
 * whenever it changes, so that only that site's page scrolls. { type: 'full', on } says when the full map opens and closes, for the whole window.
 * 'ready' comes with margins: false, because this page leaves the side margins to that site.
 *
 * It can also send { type: 'show', result, view, search } to have a saved result drawn, without a search, and save: true with a search, to be told
 * 'saved' or 'not-saved'. site/saved-results.md has all of that.
 */
const tell = what => { if (shownBy && parent !== window) parent.postMessage(what, shownBy); };
let height = 0, mapOpen = false;
/** Only for results: while a search runs the page keeps its height. The full map takes the whole window, which would give a false one. */
function tellSize(again) {
  const r = results[shown]?.result, now = Math.ceil(document.body.getBoundingClientRect().height);
  if (!shownBy || !r || r.error || mapOpen || (now === height && !again)) return;
  height = now;
  tell({ type: 'size', height });
}
if (shownBy) new ResizeObserver(() => tellSize()).observe(document.body);
const say = text => { $('state').textContent = text; };
/** Asks the API. Its refusals are written for people, so they are shown as they are. */
async function ask(path, body, format) {
  // No kept result has these: they are about the sequence and not about what was found, so they go on when the page turns to another result.
  if (!shownBy && !cited && /^(place|tree|mycoblast)\b/.test(path)) return askServer(path, body, format);
  const mine = switches;
  try { return await (saved ? saved.answer(path, body) : askServer(path, body, format)); } finally {
    // What was asked for a result that is no longer the one on the page is not wanted any more, by anyone.
    if (mine !== switches) await new Promise(() => {});
  }
}
let saved = null; // the saved result on the page, in saved.js, if it is one
let switches = 0; // counts how often the page went from one saved result to another, or between those and searches
/** Whether this person can search from here. On a saved result only the other site knows. */
let maySearch = true;
/** With a version of a link on the page, takes answers from what was kept for the sequence that is shown. */
function followShown() {
  if (shownBy || cited) return;
  const next = stored?.[shown] || null;
  if (next !== saved) answerFrom(next, !reader);
}
/** Takes answers from a saved result from now on, or from the server if there is none. */
function answerFrom(result, search = true) {
  switches++;
  saved = result; maySearch = search;
  loci = result ? result.loci : lociNow;
  limitBox.disabled = !search;
  limitBox.title = search ? '' : 'This saved result was searched with this setting.';
  for (const known of [sums, wholes, listedSamples, asked, finds, chart]) (known.forget || known.clear).call(known);
}
async function askServer(path, body, format = JSON.stringify) {
  const response = await fetch(`/api/v1/${path}`, body === undefined ? {} : { method: 'POST', body: format(body) }).catch(() => { throw new Error('The server could not be reached. Try again in a moment.'); });
  if (response.status === 401 && shownBy) { tell({ type: 'signed-out' }); throw Object.assign(new Error('Sign in to MycoMap to see DataMine’s results.'), { code: 'sign_in' }); }
  if (response.status === 401) { location.assign(`/signin?to=${encodeURIComponent(location.pathname + location.search)}`); throw new Error('Sign in again to go on.'); }
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(answer.error?.message || 'The search failed. Try again in a moment.'), { code: answer.error?.code });
  return answer;
}

/** Short code of a voucher's state or province for the small map, or the part of the world it comes from. */
const EUROPE = new Set('Albania Andorra Austria Belarus Belgium Bulgaria Croatia Cyprus Czechia Denmark Estonia Finland France Germany Greece Hungary Iceland Ireland Italy Latvia Lithuania Luxembourg Malta Moldova Netherlands Norway Poland Portugal Romania Serbia Slovakia Slovenia Spain Sweden Switzerland Ukraine|Bosnia and Herzegovina|Czech Republic|North Macedonia|United Kingdom'.split('|').flatMap((x, i) => i ? [x] : x.split(' ')));
const ASIA = new Set('Afghanistan Armenia Azerbaijan Bangladesh Bhutan Cambodia China Georgia India Indonesia Iran Iraq Israel Japan Jordan Kazakhstan Laos Lebanon Malaysia Mongolia Myanmar Nepal Pakistan Philippines Singapore Syria Taiwan Thailand Turkey Uzbekistan Vietnam|Hong Kong|South Korea|Sri Lanka|Viet Nam'.split('|').flatMap((x, i) => i ? [x] : x.split(' ')));
const CODES = Object.fromEntries(`Alabama AL,Alaska AK,Arizona AZ,Arkansas AR,California CA,Colorado CO,Connecticut CT,Delaware DE,District of Columbia DC,Florida FL,Georgia GA,Hawaii HI,Idaho ID,Illinois IL,Indiana IN,Iowa IA,Kansas KS,Kentucky KY,Louisiana LA,Maine ME,Maryland MD,Massachusetts MA,Michigan MI,Minnesota MN,Mississippi MS,Missouri MO,Montana MT,Nebraska NE,Nevada NV,New Hampshire NH,New Jersey NJ,New Mexico NM,New York NY,North Carolina NC,North Dakota ND,Ohio OH,Oklahoma OK,Oregon OR,Pennsylvania PA,Rhode Island RI,South Carolina SC,South Dakota SD,Tennessee TN,Texas TX,Utah UT,Vermont VT,Virginia VA,Washington WA,West Virginia WV,Wisconsin WI,Wyoming WY,Puerto Rico PR,Alberta AB,British Columbia BC,Manitoba MB,New Brunswick NB,Newfoundland and Labrador NL,Nova Scotia NS,Northwest Territories NT,Nunavut NU,Ontario ON,Prince Edward Island PE,Québec QC,Saskatchewan SK,Yukon YT`.split(',').map(x => [x.slice(0, -3), x.slice(-2)]));
function squareOf(state, country) {
  if (state && CODES[state] && (!country || /^(US|USA|CA|Canada)$/.test(country))) return CODES[state];
  return !country || /^(US|USA|CA|Canada)$/.test(country) ? '' : EUROPE.has(country) ? 'Europe' : ASIA.has(country) ? 'Asia' : 'Elsewhere';
}

const live = liveRecords({ ask, validated: VALIDATED });
const LIVE_THEN = { now: 'Names, validation and flags of MycoMap records are as MycoMap.org had them that day.', partly: 'Names, validation and flags of the closest MycoMap records are as MycoMap.org had them that day. The others are from DataMine’s copy of then.',
  copy: 'MycoMap.org did not answer that day, so names, validation and flags of its records are from DataMine’s copy of then.' };
const LIVE = { now: 'Names, validation and flags of MycoMap records are as MycoMap.org has them now.', partly: 'Names, validation and flags of the closest MycoMap records are as MycoMap.org has them now. The others are from DataMine’s copy.',
  copy: 'MycoMap.org did not answer, so names, validation and flags of its records are from DataMine’s copy and can be out of date.' };
/** Corrects the MycoMap records of a sequence's matches, closest first, and draws them again. */
async function bringUpToDate(one) {
  const { pieces } = one.result, hits = pieces.flatMap(p => p.hits).sort((a, b) => a.edits - b.edits), records = hits.flatMap(h => h.records);
  if (!records.length) return;
  one.live = await live(records, one.saved && (async (path, body) => one.saved.answer(path, body)));
  if (!results.includes(one)) return; // another search has taken its place
  for (const h of hits) h.records = h.records.filter(x => !x.gone);
  for (const x of records) x.square = squareOf(...placeParts(x.place));
  for (const p of pieces) { const n = p.hits.length; p.hits = p.hits.filter(h => h.samples || h.records.length || h.aside); p.total -= n - p.hits.length; p.modern = p.kin = p.short = null; }
  one.result.both = null;
  redraw();
}

/** A record of a specimen as the page has it. */
const recordOf = v => ({ record: v.id, name: v.name || '', place: v.place || '', square: squareOf(...placeParts(v.place)), observation: v.observation || '', specimen: v.specimen || '',
  marks: (v.validated ? VALIDATED : 0) | (v.type ? TYPE : 0) | (v.in_fungarium ? FUNGARIUM : 0), flags: v.flags || '' });
/** A search result as the page draws it: every match with its voucher records and the samples it was found in. */
function prepare(result, pasted) {
  if (result.error) return result;
  const pieces = result.pieces.map(p => ({
    region: p.region, checked: p.checked, within: p.within, start: p.start, end: p.start + p.bases.length, left: p.left, right: p.right, bases: p.bases, total: p.total,
    beyond: p.total > p.matches.length ? Math.max(0, ...p.matches.map(m => m.differences)) : null, // the fewest differences of a match that isn't listed
    hits: p.matches.map(m => ({
      id: m.id, bases: m.bases, edits: m.differences, unsure: m.ambiguous, span: m.compared, ops: m.alignment, q: m.query_start, t: m.match_start, same: m.bases === p.bases,
      likelyError: m.likely_error, oneSample: m.one_sample, fungal: m.fungal, group: m.group, samples: m.samples, studies: m.studies, aside: m.set_aside, materials: m.materials, places: m.places.map(([state, country, n]) => ({ place: placeOf(state, country), square: squareOf(state, country), n })),
      records: m.vouchers.map(recordOf),
    })),
  }));
  const placed = pieces.length > 0 && !['unplaced', 'conflict', 'joined'].includes(result.status);
  // A read without a boundary was compared with every region. Those of 18S and 28S without a match say nothing.
  if (!placed) for (const p of pieces.filter(x => !isITS(x) && !x.total)) pieces.splice(pieces.indexOf(p), 1);
  return { errorsLeftOut: result.likely_errors === 'hide', othersLeftOut: result.non_fungi === 'hide', status: result.status, reversed: result.reversed, pieces, placed, regions: placed ? regionsOf(pieces, pasted.length) : [] };
}
const placeOf = (state, country) => [state, { USA: 'US', Canada: 'CA', Mexico: 'MX' }[country] || country].filter(Boolean).join(', ');
/** "Indiana, US" as a state and a country; "Italy" as a country alone. */
const placeParts = text => { const at = (text || '').lastIndexOf(', '); return at < 0 ? (CODES[text] ? [text, ''] : ['', text || '']) : [text.slice(0, at), text.slice(at + 2)]; };

// ---------------------------------------------------------------- the box and its map

/** Bases in the text, past headers, spaces and position numbers. */
function read(text) {
  const out = [];
  for (const line of text.split(/\r?\n/)) {
    if (line.startsWith('>')) out.push({ name: line.slice(1).trim() || `Sequence ${out.length + 1}`, bases: '' });
    else if (line.trim()) {
      if (!out.length) out.push({ name: 'Your sequence', bases: '' });
      out.at(-1).bases += line.replace(/[\s\d]/g, '');
    }
  }
  return out;
}

/** The genes and spacers around ITS. A stretch whose place is not certain has no name. */
function itsRegions(pieces, length) {
  const out = [], add = (name, from, to) => { if (to > from) out.push({ name, from, to }); };
  const one = pieces.find(p => p.region === 'ITS1'), two = pieces.find(p => p.region === 'ITS2');
  const gene = (from, to) => (to - from <= GENE_58S ? '5.8S' : null);
  if (one) {
    add(one.left === 'closed' ? 'SSU' : null, 0, one.start);
    add('ITS1', one.start, one.end);
    if (!two) add(one.right === 'closed' ? gene(one.end, length) : null, one.end, length);
  }
  if (two) {
    const from = one ? one.end : 0;
    add(two.left === 'closed' ? gene(from, two.start) : null, from, two.start);
    add('ITS2', two.start, two.end);
    add(two.right === 'closed' ? 'LSU' : null, two.end, length);
  }
  return out;
}
const isITS = p => LOCI.of(p.region) === 'ITS';
/** The genes, spacers and regions along a sequence: ITS and what is beside it, with the regions of 18S and 28S cut out of that. */
function regionsOf(pieces, length) {
  const its = pieces.filter(isITS), others = pieces.filter(p => !isITS(p)).sort((a, b) => a.start - b.start), gene = p => ({ '18S': 'SSU', '28S': 'LSU' })[LOCI.of(p.region)];
  if (!others.length) return itsRegions(its, length);
  const base = its.length ? itsRegions(its, length) : [{ name: null, from: 0, to: length }], out = [];
  for (const b of base) {
    let at = b.from, before = null;
    const inside = others.filter(p => p.start < b.to && p.end > b.from);
    for (const p of inside) {
      const from = Math.max(at, p.start), to = Math.min(b.to, p.end), g = gene(p);
      if (to <= from) continue;
      // What lies between two regions of one gene is that gene.
      if (from > at) out.push({ name: b.name || (!before || before === g ? g : null), from: at, to: from });
      out.push({ name: p.region, from, to });
      at = to; before = g;
    }
    if (b.to > at) out.push({ ...b, name: b.name || before, from: at });
  }
  return out;
}

const share = (n, of) => `${(100 * n / of).toFixed(2)}%`;
const strip = (regions, length, element = 'span') => regions.map((r, i) => {
  const size = r.to - r.from, wide = size / length;
  return `<${element} class="region" data-name="${r.name || 'none'}" ${element === 'button' ? `type="button" data-pick="${i}" aria-label="Highlight ${r.name ? LOCI.region(r.name) : 'unplaced bases'}, bases ${r.from + 1} to ${r.to}"` : ''} title="${r.name ? LOCI.region(r.name) : 'Not placed'}: bases ${r.from + 1} to ${r.to}" style="flex:${size} 1 0">${
    r.name && wide >= (element === 'button' ? .065 : .085) ? `<b${wide < .1 ? ' class="slim"' : ''}>${LOCI.region(r.name)}</b>${element === 'button' && wide >= .1 ? `<i style="font-style:normal"> ${size}</i>` : ''}` : ''}</${element}>`;
}).join('');

let mapJob = 0, mapped = null;
function lookAtBox() {
  const list = read($('bases').value);
  mapJob++;
  $('map').hidden = reader || !list.length || !list[0].bases;
  if ($('map').hidden) return;
  mapped = { list, bases: list[0].bases };
  drawMap(null);
  const mine = mapJob;
  if (mapped.bases.length < SHORTEST) return;
  ask('place', mapped.bases, String).then(map => { if (mine === mapJob) drawMap(map); }).catch(e => { if (mine === mapJob) drawMap({ error: e.message }); });
}

function drawMap(map) {
  const { list, bases } = mapped, length = bases.length;
  if (map?.error) { $('map').innerHTML = `<div class="facts"><b>${many(length, 'base')}</b><span class="bad">${E(map.error)}</span></div>`; return; }
  const regions = map?.pieces.length ? regionsOf(map.pieces, length) : [];
  const unclear = [...bases].flatMap((c, i) => (/[ACGTU]/i.test(c) ? [] : [map?.reversed ? length - i : i + 1]));
  const spacers = regions.map(r => r.name).filter(n => n && !['SSU', 'LSU', '5.8S'].includes(n)).map(LOCI.region);
  const step = [50, 100, 200, 500, 1000, 2000, 5000].find(s => length / s <= 8) || 10000, marks = [1];
  for (let at = step; at < length - step * .45; at += step) marks.push(at);
  marks.push(length);
  mapped.regions = regions; mapped.reversed = map?.reversed;
  $('map').innerHTML = `<div class="facts"><b>${many(length, 'base')}</b>
<span class="${unclear.length ? 'bad' : 'good'}">${unclear.length ? many(unclear.length, 'unclear base') : '✓ No unclear bases'}</span>
${!map ? length < SHORTEST ? '' : '<span class="plain">Finding its regions…</span>' : regions.length ? `<span class="${map.reversed ? 'bad' : 'good'}">${map.reversed ? 'Reads backwards, turned around here' : '✓ Reads forward'}</span><span class="good">✓ ${spacers.length > 2 ? `${spacers.slice(0, -1).join(', ')} and ${spacers.at(-1)}` : spacers.join(' and ')} found</span>`
    : `<span class="plain">${map.status === 'joined' ? 'Looks like two ITS copies joined' : loci ? 'No boundary of ITS, 18S or 28S regions found' : 'No ITS boundary found'}</span>`}
<button type="button" class="lk" data-clear>Clear</button></div>
<div class="strip"><div class="regions">${strip(regions.length ? regions : [{ name: null, from: 0, to: length }], length, regions.length ? 'button' : 'span')}</div>${unclear.slice(0, 200).map(at => `<span class="unclear" style="left:${share(at - .5, length)}"></span>`).join('')}</div>
<div class="scale" aria-hidden="true">${marks.map((at, i) => `<span style="left:${i ? share(at, length) : 0}">${F(at)}</span>`).join('')}</div>
${list.length > 1 ? `<p class="hint">${many(list.length, 'sequence')} pasted. The map shows the first.</p>` : regions.length ? '<p class="hint">Select a region to highlight its bases above.</p>' : ''}`;
}

/** Selects bases `from` to `to` of the first sequence in the box. */
function highlight({ from, to }) {
  const box = $('bases'), text = box.value, length = mapped.bases.length;
  if (mapped.reversed) [from, to] = [length - to, length - from];
  let n = 0, start = -1, header = false, fresh = true;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === '\n') { fresh = true; header = false; continue; }
    if (fresh) { header = c === '>'; fresh = false; }
    if (header || /[\s\d]/.test(c)) continue;
    if (n++ === from) start = i;
    if (n === to) {
      box.focus();
      box.setSelectionRange(start, i + 1);
      box.scrollTop = box.scrollHeight * start / text.length - 30;
      return;
    }
  }
}
let wait;
$('bases').addEventListener('input', () => { clearTimeout(wait); wait = setTimeout(lookAtBox, 300); });
$('map').addEventListener('click', e => {
  const pick = e.target.closest('[data-pick]');
  if (pick) highlight(mapped.regions[pick.dataset.pick]);
  if (e.target.closest('[data-clear]')) { job++; results = []; submitted = ''; keep(); say(''); $('out').innerHTML = ''; $('bases').value = ''; link = from = null; followLink(); lookAtBox(); $('bases').focus(); }
});

/**
 * Searches what is in the box. `before` is what a search kept in this tab, or a saved one, looked like, to be shown as it was left. A new search opens in the
 * modern view, unless `sameView` says it is the one on the page looked at anew. With `kept`, the results of a version, nothing is searched.
 */
async function search(before, sameView = false, kept = null) {
  const list = read($('bases').value);
  const short = list.find(s => s.bases.length < SHORTEST);
  const problem = !list.length ? 'Paste a sequence first.' : list.length > LONGEST_LIST ? `Search up to ${LONGEST_LIST} sequences at a time.`
    : short ? `“${short.name}” has ${many(short.bases.length, 'base')}. The shortest search is ${SHORTEST}.` : '';
  if (problem) { say(problem); tell({ type: 'failed', message: problem }); return; }
  const mine = ++job, limit = Number(limitBox.value);
  if ($('bases').value !== submitted) link = null;
  if (link) Object.assign(link, { version: null, keeping: false, notKept: '' });
  results = list; searched = limit; submitted = $('bases').value; from = null; unsaved = ''; stored = kept; editionShown = null; choose(0);
  if (before) lookAgain(before); else { searchErrors = searchOthers = onlySpecimens = false; if (!sameView) view = 'modern'; }
  $('out').innerHTML = ''; draw();
  if (!saved) tell({ type: 'searching', difference: limit });
  say(shownBy || kept ? '' : list.length > 1 ? `Searching 1 of ${list.length}…` : 'Searching…');
  // One at a time, so that a long list shows its first answers early and never crowds out other people's searches.
  for (const [i, one] of list.entries()) {
    try {
      one.saved = kept?.[i];
      const { edition, results: [answer] } = kept ? one.saved.answer('search') : await ask('search', { sequences: `>${i + 1}\n${one.bases}`, difference: limit, ...moreToSearch(), ...(withGenBank && !saved && !shownBy && { genbank: 'show' }) });
      editionShown = editionShown === null || editionShown === edition ? edition : '';
      one.genbank = withGenBank ? genbankIn(answer) : null;
      one.result = prepare(answer, one.bases);
    } catch (e) { one.result = { error: e.message, code: e.code }; }
    if (mine !== job) return;
    say(shownBy || kept ? '' : i + 1 < list.length ? `Searched ${i + 1} of ${list.length}` : 'Done.');
    draw();
    if (one.result.pieces) bringUpToDate(one);
    if (i === shown) { if (before?.scroll !== undefined) scrollTo(0, before.scroll); else if (!shownBy && $('out').getBoundingClientRect().top > innerHeight / 2) $('out').scrollIntoView(); }
  }
  if (!shownBy && !saved && !list.every(s => s.result.error)) {
    if (!link) saveSearch(true);
    // Someone opened a link that has no kept results yet, or asked to search again, or the link would open an older version than this.
    else if (link.toKeep || versionFor(link, settings())) keepResultsOf(link);
  }
  if (keepResults && !saved && !list[0].result.error) saveResult(list[0].bases, limit);
}
/** The same search of one sequence, among the likely errors too, or what is likely not a fungus. The server reads those from its disk. */
async function withMore(one, what) {
  const mine = job, before = [searchErrors, searchOthers];
  if (what === 'errors') searchErrors = true; else searchOthers = true;
  one.adding = what; redraw(); say(`Searching ${what === 'errors' ? 'the likely errors' : 'plants, animals and other life'} too. This takes longer.`);
  try {
    const { results: [answer] } = await ask('search', { sequences: `>1\n${one.bases}`, difference: searched, ...moreToSearch() });
    if (mine !== job) return;
    if (answer.error) throw new Error(answer.error);
    one.result = prepare(answer, one.bases); if (what === 'errors') hideErrors = false; else hideOthers = false; page = PAGE;
    bringUpToDate(one); say('Done.');
    if (link && !shownBy) { link.version = null; if (versionFor(link, settings())) keepResultsOf(link); redraw(); }
  } catch (e) { if (mine !== job) return; [searchErrors, searchOthers] = before; say(e.message); }
  one.adding = ''; redraw(`[data-${what}]`);
}
/** What MycoMap's curators set aside, near one sequence: only when asked for, and in a list of its own. */
async function searchAside(one) {
  if (one.aside === 'waiting') return;
  const mine = job, difference = searched;
  one.aside = 'waiting'; redraw('[data-aside]'); say('Searching single reads that MycoMap set aside.');
  try {
    const { results: [answer] } = await ask('search', { sequences: `>1\n${one.bases}`, difference, set_aside: 'show' });
    if (answer.error) throw new Error(answer.error);
    one.aside = answer.pieces.filter(p => p.set_aside).map(p => ({ region: p.region, ...p.set_aside }));
    if (mine === job) say('Done.');
  } catch (e) { one.aside = null; if (mine === job) say(e.message); }
  if (mine === job) redraw('[data-aside]');
}
/** GenBank's sequences near one sequence, by region. Null when they were not asked for, and empty when the edition doesn't have them. */
const genbankIn = answer => answer.pieces?.some(p => 'genbank' in p) ? answer.pieces.filter(p => p.genbank).map(p => ({ region: p.region, ...p.genbank })) : null;
async function toggleGenBank(one) {
  const mine = job, difference = searched;
  if (one.genbank === 'waiting') return;
  withGenBank = !Array.isArray(one.genbank);
  try { localStorage.setItem('datamine-genbank', withGenBank ? 'in' : 'out'); } catch { /* storage is blocked, so it holds for this page only */ }
  if (!withGenBank) { one.genbank = null; redraw('[data-genbank]'); return; }
  one.genbank = 'waiting'; redraw('[data-genbank]'); say('Searching GenBank.');
  try {
    const { results: [answer] } = await ask('search', { sequences: `>1\n${one.bases}`, difference, genbank: 'show' });
    if (answer.error) throw new Error(answer.error);
    one.genbank = genbankIn(answer);
    if (mine === job) say('Done.');
  } catch (e) { one.genbank = null; if (mine === job) say(e.message); }
  if (mine === job) redraw('[data-genbank]');
}
/** What GenBank has nearby: a list of its own, because its records are neither samples nor MycoMap's specimens, and its names are only what was written there. */
function genbankPart(one, p) {
  if (shownBy || (saved && !saved.genbank)) return '';
  const waiting = one.genbank === 'waiting';
  if (!Array.isArray(one.genbank)) return `<div class="wrap tools slimmer"><button type="button" class="lk" data-genbank ${waiting ? 'disabled' : ''}>${waiting ? 'Searching GenBank…' : 'Search GenBank too'}</button></div>`;
  const lists = one.genbank.filter(x => p.region === 'both' ? isITS(x) : x.region === p.region);
  if (!lists.length) return '';
  const total = lists.reduce((n, x) => n + x.total, 0);
  const row = (x, m) => { const names = [...new Map(m.records.map(r => [r.name, r])).values()], held = [m.record_count && many(m.record_count, 'record'), m.environmental && many(m.environmental, 'environmental record'), m.sets && many(m.sets, 'bulk set')].filter(Boolean);
    return `<li><a href="/sequences/${m.id}?region=${x.region}#genbank">${short(m.id)}</a> ${LOCI.region(x.region)}${m.complete ? '' : ' (partial)'}, ${m.differences ? many(m.differences, 'difference') : 'no difference counted'}. ${names.length ? `Submitted as ${names.slice(0, 3).map(r => styled(r.name) + (r.current ? ` (now ${r.current.names.map(styled).join(' or ')} on MycoMap)` : '')).join(', ')}${names.length > 3 ? ' and others' : ''}. ` : ''}<span class="soft">${held.join(', ')}${m.in_samples ? '' : '. Not in the public samples searched'}</span></li>`; };
  const part = x => !x.matches.length ? '' : `<ul>${x.matches.slice(0, 10).map(m => row(x, m)).join('')}</ul>${x.matches.length > 10 ? `<details><summary>${F(x.matches.length - 10)} more ${LOCI.region(x.region)}</summary><ul>${x.matches.slice(10).map(m => row(x, m)).join('')}</ul></details>` : ''}${x.total > x.matches.length ? `<p class="soft">The closest ${F(x.matches.length)} of ${F(x.total)} ${LOCI.region(x.region)} are listed.</p>` : ''}`;
  return `<div class="wrap aside" data-genbank tabindex="-1"><h3>On GenBank</h3> <span class="soft">${total ? `${many(total, 'different sequence')} within ${searched * 100}%. They are in no list or count above, and each name is only what the submitter wrote.` : `Nothing within ${searched * 100}%.`} <button type="button" class="lk" data-genbank>Leave GenBank out</button></span>${lists.map(part).join('')}</div>`;
}
function asidePart(one, p) {
  if (saved || shownBy || !isITS(p)) return '';
  if (!Array.isArray(one.aside)) return `<div class="wrap tools slimmer"><button type="button" class="lk" data-aside ${one.aside ? 'disabled' : ''}>${one.aside ? 'Searching single reads that MycoMap set aside…' : 'Search single reads that MycoMap set aside too'}</button></div>`;
  const lists = one.aside.filter(x => p.region === 'both' || x.region === p.region), total = lists.reduce((n, x) => n + x.total, 0);
  const row = (x, m) => `<li><a href="/sequences/${m.id}?region=${x.region}#aside">${short(m.id)}</a> ${x.region}, ${m.differences ? many(m.differences, 'difference') : 'no difference counted'}. ${many(m.record_count, 'sequence')} set aside: ${E([...new Set(m.records.flatMap(r => r.reasons))].join(', ') || 'no reason given')}</li>`;
  return `<div class="wrap aside" data-aside tabindex="-1"><h3>Single reads set aside on MycoMap</h3> <span class="soft">${total ? `${many(total, 'sequence')} within ${searched * 100}% that MycoMap’s curators took out of its collection, and that were read only once. They are in no list, count or name above.` : `Nothing within ${searched * 100}%, or this edition doesn’t have the list.`}</span>${lists.map(x => x.matches.length ? `<ul>${x.matches.slice(0, 50).map(m => row(x, m)).join('')}</ul>${x.total > 50 ? `<span class="soft">The closest 50 of ${F(x.total)} ${x.region} are listed.</span>` : ''}` : '').join('')}</div>`;
}
let keepResults = false; // whether the other site wants each search saved, for a version of its own
/** Has the server save what was found, by a search of its own, so that nothing in it comes from this browser. */
async function saveResult(sequence, difference) {
  const mine = job, told = what => { if (mine === job) tell(what); };
  try { told({ type: 'saved', result: await ask('saved-results', { sequence, difference, ...moreToSearch() }) }); } catch (e) { told({ type: 'not-saved', message: e.message }); }
}

// The search is kept in this browser tab only, so that opening a match and coming back, or reloading, loses nothing.
const KEPT = 'datamine-last-search';
let submitted = '';
const asLeft = () => ({ text: submitted, limit: limitBox.value, shown, tab, view, region, cut, page, merge, sorts, hideErrors, searchErrors, hideOthers, searchOthers, link, from, cites: results.map(s => s.cite), open: [...open] });
function keep() {
  if (shownBy || cited || reader) return;
  const last = { ...asLeft(), limit: String(searched), address: location.pathname + location.search, scroll: scrollY };
  const done = results.map(s => Object.fromEntries(Object.entries(s.blast || {}).filter(x => x[1].status === 'done').map(([db, { modern, ...state }]) => [db, state])));
  try {
    if (!submitted) sessionStorage.removeItem(KEPT);
    else try { sessionStorage.setItem(KEPT, JSON.stringify({ ...last, blast: done })); } catch { sessionStorage.setItem(KEPT, JSON.stringify(last)); } // without MycoBLAST's answers when they don't fit
  } catch { /* storage is blocked or full, so the search is lost on leaving */ }
}
function lookAgain(before) {
  ({ shown, tab, region, cut, page } = before);
  open = new Map(before.open);
  merge = before.merge || merge;
  sorts = { ...FIRST_SORTS, ...before.sorts };
  hideErrors = !!before.hideErrors; searchErrors = !!before.searchErrors;
  hideOthers = !!before.hideOthers; searchOthers = !!before.searchOthers;
  view = before.view || 'modern';
  ({ link = null, from = null } = before);
  if (!link?.base) link = null;
  else link = { versions: [], version: null, ...link, keeping: false, notKept: '' };
  followShown();
  before.cites?.forEach((cite, i) => { if (results[i] && cite?.id) results[i].cite = cite; });
  before.blast?.forEach((done, i) => {
    if (results[i]) results[i].blast = Object.fromEntries(Object.entries(done).filter(x => x[1].matches).map(([db, state]) => [db, { ...state, modern: listOf(state.matches) }]));
  });
}
addEventListener('pagehide', keep);

/** Shows one of the pasted sequences. */

// ---------------------------------------------------------------- the address of these results

// A finished search is saved under an ID, and its address is /search/<ID>. What the page is set to follows in the address, so changing it saves nothing.

/** Everything that decides what the page shows, as short words for the address. */
const inWords = s => ({ within: `${Math.round(s.limit * 1000) / 10}%`, sequence: s.shown + 1, tab: s.tab, view: s.view, region: s.region || 'auto', cut: s.cut ?? 'none', merge: s.merge.on ? s.merge.at : 'off',
  sort: s.sorts.datamine.by + (s.sorts.datamine.down ? ', down' : ''), blastsort: s.sorts.blast.by + (s.sorts.blast.down ? ', down' : ''), errors: s.hideErrors ? 'hidden' : s.searchErrors ? 'searched' : 'shown', nonfungi: s.hideOthers ? 'hidden' : s.searchOthers ? 'searched' : 'shown' });
const PLAIN = { limit: .03, shown: 0, tab: 'datamine', view: 'modern', region: '', cut: null, merge: { on: true, at: MERGE_AT }, sorts: FIRST_SORTS, hideErrors: false, searchErrors: false, hideOthers: false, searchOthers: false };
const settings = () => ({ limit: searched, shown, tab, view, region: region === usual ? '' : region, cut, merge, sorts, hideErrors, searchErrors, hideOthers, searchOthers });
/** The version that a link opens which names none: the first one that was searched with the same settings. So what a link opens never changes. */
const versionFor = ({ versions = [] }, now) => versions.find(v => v.difference === now.limit && v.likely_errors === now.searchErrors && v.non_fungi === now.searchOthers);
/** The address names only what differs from `link.base`, the settings the search was saved with, and a version if it would open another one without. */
function pathOf(link, now = settings()) {
  const { id, base, cited, version } = link;
  const said = Object.entries(inWords(now)).filter(([k, v]) => String(v) !== String(inWords(base)[k]));
  if (version && versionFor(link, now)?.number !== version) said.push(['version', version]);
  return `/${cited ? 'cited' : 'search'}/${id}${said.length ? `?${new URLSearchParams(said)}` : ''}`;
}
const addressOf = link => location.origin + pathOf(link);
/** The other way round: the settings an address asks for, over those the search was saved with. `readSaved` checks them. */
function fromWords(query, base) {
  const w = { ...inWords(base), ...Object.fromEntries(new URLSearchParams(query)) }, sort = x => ({ by: x.replace(/, down$/, ''), down: x.endsWith(', down') });
  return { limit: Math.round(parseFloat(w.within) * 10) / 1000, shown: w.sequence - 1, tab: w.tab, view: w.view, region: w.region === 'auto' ? '' : w.region, cut: w.cut === 'none' ? null : Number(w.cut),
    merge: w.merge === 'off' ? { on: false } : { on: true, at: Number(w.merge) }, sorts: { datamine: sort(w.sort), blast: sort(w.blastsort) }, hideErrors: w.errors === 'hidden', searchErrors: w.errors === 'searched', hideOthers: w.nonfungi === 'hidden', searchOthers: w.nonfungi === 'searched' };
}
function followLink() {
  const path = link ? pathOf(link) : '/search';
  if (!shownBy && location.pathname + location.search !== path) history.replaceState(null, '', path);
}
/** A cited result has one sequence and DataMine's own matches, so the address says nothing about others. It keeps the view that is on the page. */
const citePath = ({ id, difference }) => pathOf({ id, cited: true, base: { ...PLAIN, limit: difference } }, { ...settings(), limit: difference, shown: 0, tab: 'datamine', sorts: { ...sorts, blast: FIRST_SORTS.blast } });
const citation = x => `MycoMap DataMine (${new Date(x.made * 1000).getFullYear()}). Search result of ${dayOf(x.made)}, data edition ${x.edition}. ${location.origin}${citePath(x)}`;
const citeBox = x => `<div class="share cite"><label for="citation">Cite this result</label><textarea id="citation" rows="2" readonly>${E(citation(x))}</textarea><button type="button" class="b" data-copy-cite>Copy citation</button><span class="soft">Kept for good, as it was on ${dayOf(x.made)}. Anyone with the link can open it without signing in.</span></div>`;
/** What a result is searched with, besides the sequence. One that was cited with other choices is another result. */
const askedWith = one => JSON.stringify([searched, moreToSearch(), mergedPast(one)]);
/** What is merged on the page past the matches it lists, which a cited result has to hold as well. */
function mergedPast(one) {
  const { p, inside } = piecesOf(one.result);
  return p && merged(inside).group.length ? pastList(one.result, p) : null;
}
function citeTools(one) {
  if (!one.result?.pieces?.some(p => p.total)) return '';
  if (one.cite?.asked === askedWith(one)) return citeBox(one.cite);
  return `<div class="share cite"><button type="button" class="b" data-cite ${one.citing ? 'disabled' : ''}>${one.citing ? 'Saving the result…' : 'Cite this result'}</button><span class="soft" role="status">${one.citing ? 'This can take up to a minute.' : `${one.notCited ? `It could not be saved. ${E(one.notCited)} ` : ''}Keeps DataMine’s matches for ${results.length > 1 ? 'the sequence shown' : 'this sequence'} for good, as they are today, at a link that anyone can open without signing in. The tree, GenBank and MycoBLAST are not part of it.`}</span></div>`;
}
/** Has the server search again and keep what it finds, so that nothing in a cited result comes from this browser but the sequence. */
async function cite(one) {
  const mine = job, asked = askedWith(one), past = mergedPast(one);
  one.citing = true; one.notCited = ''; redraw();
  try { one.cite = { ...await askServer('saved-results', { sequence: one.bases, difference: searched, ...moreToSearch(), cite: true, ...(past && { merged: past }) }), asked }; } catch (e) { one.notCited = e.message; }
  one.citing = false;
  if (mine === job) redraw(one.cite?.asked === asked ? '[data-copy-cite]' : '[data-cite]');
}
const yours = () => `your ${results.length > 1 ? 'sequences and their names' : 'sequence and its name'}`;
function linkTools() {
  if (reader) return '';
  if (cited) return citeBox({ id: cited, made: saved.made, edition: saved.edition, difference: saved.difference });
  if (link && shownBy) return `<div class="share"><label for="link">Link to this search</label><input id="link" readonly value="${E(addressOf(link))}"><button type="button" class="b" data-copy-link>Copy link</button><span class="soft" id="share-note">${whoOpens()}</span></div>`;
  if (link) return versionTools();
  if (shownBy || results.some(s => !s.result)) return '';
  return `<div class="share"><span class="soft" role="status">${unsaved ? `This search has no link. ${E(unsaved)} <button type="button" class="lk" data-share>Try again</button>` : 'Saving this search, so that it has its own link…'}</span></div>`;
}
const whoOpens = () => `Anyone with the link can open it, without signing in, and see ${yours()}.`;
const versionName = v => `${v.number}: ${new Date(v.made * 1000).toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' })}, ${v.difference ? `within ${Math.round(v.difference * 100)}%` : 'identical only'}${v.likely_errors ? ', likely errors too' : ''}${v.non_fungi ? ', plants and animals too' : ''}`;
/** Which version of a link is on the page. A reader who has not signed in can choose another one too. */
const versionPicker = () => !link?.versions?.length ? '' : `<label>Version <select class="b" id="version">${link.version ? '' : '<option value="" selected>Not kept yet</option>'}${[...link.versions].reverse().map(v => `<option value="${v.number}"${v.number === link.version ? ' selected' : ''}>${E(versionName(v))}</option>`).join('')}</select></label>`;
const searchAgain = () => reader ? `<a href="/signin?to=${E(encodeURIComponent(location.pathname + location.search))}">Sign in to search again</a>` : '<button type="button" class="b" data-search-again>Search again</button>';
/** The link of these results, the versions it has, and what is kept of them. */
function versionTools() {
  const { version, keeping, notKept } = link, now = link.versions.find(v => v.number === version);
  // While the link would still open an older version than what is on the page, it is not offered.
  const ready = version || !versionFor(link, settings());
  const note = keeping ? `Keeping these results${ready ? ', so that the link opens them as they are now' : ' as a new version'}. ${results.length > 1 ? 'That can take minutes for a long list.' : 'That can take up to a minute.'} You can leave this page.`
    : version ? `Version ${version}, from data edition ${E(now.edition)}, is kept for good, so this link always opens these results. ${whoOpens()}`
    : notKept ? `These results are not kept. ${E(notKept)} <button type="button" class="lk" data-keep>Try again</button>`
    : link.versions.length ? 'These results are not kept yet. Copy the link, and they are kept for good as a new version.'
    : `This search is saved. Copy or open the link once, and its results are kept for good as well, so that it can be cited. ${whoOpens()} If nobody uses it for 90 days, it is deleted.`;
  return `<div class="share"><div class="row-of-tools"><label for="link">Link to these results</label>${ready ? `<input id="link" readonly value="${E(addressOf(link))}"><button type="button" class="b" data-copy-link>Copy link</button>` : ''}${now ? '<button type="button" class="b" data-copy-version>Copy citation</button>' : ''}
${link.versions.length ? `${versionPicker()}${keeping ? '' : searchAgain()}` : ''}</div><span class="soft line" id="share-note" role="status">${note}</span></div>${saved || version ? '' : citeTools(results[shown])}`;
}
const citationOf = v => `MycoMap DataMine (${new Date(v.made * 1000).getFullYear()}). Search result of ${dayOf(v.made)}, data edition ${v.edition}. ${addressOf(link)}`;

/** What the page adds up for one sequence past its list, for a link as it opens: in the modern view, with nothing but the region chosen. */
function mergedToKeep(one) {
  if (!one.result?.pieces?.length) return null;
  const left = [region, usual, view, cut, onlySpecimens, merge];
  if (one !== results[shown]) region = '';
  view = 'modern'; cut = null; onlySpecimens = false; merge = { on: true, at: merge.at };
  try { return mergedPast(one); } finally { [region, usual, view, cut, onlySpecimens, merge] = left; }
}
/** Has the server keep the results of a link as its next version. It searches by itself, and goes on when this page is closed. */
async function keepResultsOf(mine) {
  if (mine.keeping || mine.version) return;
  const now = job, here = () => job === now && link === mine, edition = editionShown;
  Object.assign(mine, { keeping: true, notKept: '', toKeep: false }); redraw();
  try {
    const wished = { edition, difference: searched, ...moreToSearch(), merged: results.map(mergedToKeep) }, limits = settings();
    let { number } = await askServer(`searches/${mine.id}/versions`, wished);
    if (number) { // the same search of the same data is kept already
      if (!here()) return;
      if (!mine.versions.some(v => v.number === number)) mine.versions = (await askServer(`searches/${mine.id}/versions`)).versions;
      if (here()) await openVersion(number);
      return;
    }
    while (!number) {
      await pause(3000);
      if (!here()) return;
      const { versions, keeping, failed } = await askServer(`searches/${mine.id}/versions`);
      if (!here()) return;
      number = [...versions].reverse().find(v => v.edition === edition && versionFor({ versions: [v] }, limits))?.number;
      if (number) Object.assign(mine, { versions, version: number });
      else if (!keeping) throw new Error(failed || 'Something went wrong on our side.');
    }
  } catch (e) { mine.notKept = e.message; }
  mine.keeping = false;
  if (here()) redraw();
}
/** Shows a version of the link, without searching. `left` is how the page is set, and stays so. */
async function openVersion(number, left = asLeft()) {
  const mine = ++job, version = left.link.versions.find(v => v.number === number);
  say('Opening the kept results…');
  try {
    const list = read(left.text), files = await Promise.all(list.map((_, i) => askServer(`searches/${left.link.id}/versions/${number}/${i}`)));
    if (mine !== job) return;
    const kept = files.map(savedResult);
    if (kept.some((one, i) => one.sequence !== list[i].bases)) throw new Error('What was kept is not for these sequences.');
    begin({ ...left, limit: String(version.difference), searchErrors: version.likely_errors, searchOthers: version.non_fungi, link: { ...left.link, version: number, toKeep: false } }, kept);
  } catch (e) {
    if (mine !== job) return;
    say(`These results could not be opened. ${e.message}`);
    if (results.length) { if (link) link.keeping = false; redraw(); } else { $('bases').value = left.text; lookAtBox(); }
  }
}
/** The first to open a link may not have signed in. The server then keeps the results for it, once, and they open here. */
async function keptForReader(state) {
  const { link: mine } = state, wished = { limit: Number(state.limit), searchErrors: state.searchErrors, searchOthers: state.searchOthers };
  try {
    if (!mine.versions.length) {
      say('You are the first to open this link. Its results are being put together, which can take a minute…');
      await askServer(`searches/${mine.id}/versions`, { edition: mine.now, difference: wished.limit, ...(wished.searchErrors && { likely_errors: 'show' }), ...(wished.searchOthers && { non_fungi: 'show' }) });
      for (let keeping = true; keeping;) {
        await pause(3000);
        const now = await askServer(`searches/${mine.id}/versions`);
        if (now.failed) throw new Error(now.failed);
        ({ keeping, versions: mine.versions } = now);
      }
    }
    const version = versionFor(mine, wished);
    if (!version) throw new Error('The results of this link are not kept with these settings.');
    return openVersion(version.number, state);
  } catch (e) { say(`${e.message} You can sign in to search.`); }
}
/** The search of a link: its kept results if it has any, or else a new search, whose results are then kept. `left` is how this tab showed it before a reload. */
async function openLink(id, left) {
  say('Opening the saved search…');
  const found = await askServer(`searches/${encodeURIComponent(id)}`), base = readSaved(found);
  const plain = { ...PLAIN, ...Object.fromEntries(Object.keys(PLAIN).map(k => [k, base[k]])), limit: Number(base.limit) };
  const state = left || readSaved({ ...found, settings: fromWords(location.search, plain) });
  if (reader) state.tab = 'datamine'; // the tree and MycoBLAST are not kept, and need a sign-in
  state.link = { id: found.id, base: plain, versions: found.versions, version: null, toKeep: true, now: found.current_edition };
  const named = Number(new URLSearchParams(location.search).get('version')), version = found.versions.find(v => v.number === named) || versionFor(state.link, { ...state, limit: Number(state.limit) });
  if (version) return openVersion(version.number, state);
  if (reader) return keptForReader(state);
  begin(state);
}
const dayOf = seconds => new Date(seconds * 1000).toLocaleDateString('en-US', { year: 'numeric', month: 'long', day: 'numeric' });
const fromNote = () => stored && saved ? `<p class="from">Kept results, version ${link.version}: searched on ${dayOf(saved.made)} in data edition ${E(saved.edition)}.${link.now && link.now !== saved.edition ? ' <b>The data has been updated since.</b>' : ''} Nothing was searched to open them.${reader ? ` ${searchAgain()} ${link.versions.length > 1 ? versionPicker() : ''}` : ''}</p>` : saved ? `<p class="from">Saved result of ${dayOf(saved.made)}, from data edition ${E(saved.edition)}.${cited ? ' It does not change. <button type="button" class="lk" data-anew>Search again in today’s data</button>' : ''}</p>` : !from ? '' : `<p class="from">Opened from a link to a search of ${dayOf(from.made)}. ${from.edition === from.now ? `The data is the same as then (edition ${E(from.now)}).` : `<b>The data has been updated since,</b> so the results can differ: the search was made with edition ${E(from.edition)}, and these are from edition ${E(from.now)}.`}</p>`;

let unsaved = ''; // why the search on the page could not be saved
/** Saves the search on the page, by itself when it has finished, or because someone asked for a link where that isn't done. */
async function saveSearch(automatic) {
  const mine = job;
  unsaved = '';
  try {
    const { id, versions = [] } = await askServer('searches', { sequences: submitted, settings: {}, automatic, ...(!shownBy && { keep: { difference: searched, ...moreToSearch(), merged: results.map(mergedToKeep) } }) });
    if (mine !== job) return;
    link = { id, base: PLAIN, versions: shownBy ? [] : versions, version: null };
  } catch (e) { if (mine !== job) return; unsaved = e.message; }
  redraw();
  // This search was made before in the same data, and is kept: its link opens that.
  if (link && !shownBy && versionFor(link, settings())) keepResultsOf(link);
}
async function makeLink(button) {
  button.disabled = true;
  await saveSearch(!shownBy);
  if (!shownBy) return;
  if (link) { $('link').select(); copyLink($('out').querySelector('[data-copy-link]')); } else $('share-note').textContent = unsaved;
}
function copyLink(button) {
  $('link').select();
  copy(button, addressOf(link), 'Copied');
  linkUsed();
}
/** Once its link is copied, a search and its results are kept for good. */
function linkUsed() {
  if (!shownBy) return keepResultsOf(link);
  // Inside another site nothing is said of it: if it can't be kept now, the first one to open the link has it searched again and kept.
  askServer(`searches/${link.id}/versions`, { edition: editionShown, difference: searched, ...moreToSearch(), merged: results.map(mergedToKeep) }).catch(() => {});
}

/** A saved search as the page may use it. Someone else made it, so nothing in it is taken unless it is one of the page's own choices. */
function readSaved({ id, made, edition, current_edition: now, sequences, settings: s }) {
  const one = (x, list) => (list.includes(x) ? x : list[0]), number = (x, least, most) => typeof x === 'number' && x >= least && x <= most;
  const limits = [...limitBox.options].map(o => Number(o.value));
  const sort = which => { const x = s.sorts?.[which]; return COLUMNS[which].some(c => c.by && c.title === x?.by) ? { by: x.by, down: !!x.down } : FIRST_SORTS[which]; };
  return {
    view: one(s.view, ['modern', 'classic']), text: String(sequences), limit: String(limits.includes(s.limit) ? s.limit : .03), shown: number(s.shown, 0, read(String(sequences)).length - 1) ? Math.floor(s.shown) : 0, tab: one(s.tab, ['datamine', 'tree', ...DATABASES.map(d => d[0])]),
    region: one(s.region, ['', 'both', 'ITS1', 'ITS2', ...LOCI.windows]), cut: number(s.cut, 0, 10_000) ? Math.floor(s.cut) : null, page: PAGE, open: [], hideErrors: s.hideErrors === true, searchErrors: s.searchErrors === true, hideOthers: s.hideOthers === true, searchOthers: s.searchOthers === true,
    merge: { on: s.merge?.on !== false, at: number(s.merge?.at, 50, 100) ? s.merge.at : MERGE_AT }, sorts: { datamine: sort('datamine'), blast: sort('blast') },
    from: { id, made: Number(made), edition: String(edition), now: String(now) },
  };
}

function choose(i) { shown = i; region = ''; cut = null; page = PAGE; open = new Map(); showLost = false; followShown(); }

// ---------------------------------------------------------------- pieces shared by every tab

/**
 * Why the modern view leaves out a MycoMap record, or ''. A flag is worded one way in MycoMap's data downloads ("contaminant",
 * "wrong") and another in its live answers ("non-target", "wrong-specimen").
 */
const REASONS = { unvalidated: 'not validated', nontarget: 'non-target', wrong: 'from the wrong specimen' };
const whyNot = (flags, validated) => /(^|,)\s*(contaminant|non[-_ ]?target)\s*(,|$)/i.test(flags || '') ? 'nontarget' : /(^|,)\s*wrong([-_ ]specimen)?\s*(,|$)/i.test(flags || '') ? 'wrong' : validated ? '' : 'unvalidated';
const total = out => Object.values(out).reduce((a, b) => a + b, 0);
/** The two views by name. Inside MycoBLAST, which has a Modern and a Classic of its own, they are named for what they show. */
const VIEW_NAMES = shownBy ? [['modern', 'Charts and map'], ['classic', 'Full table']] : [['modern', 'Modern'], ['classic', 'Classic']];
const CLASSIC = shownBy ? 'the full table' : 'classic view';
const VIEWS = () => `<div class="sw" role="group" aria-label="View">${VIEW_NAMES.map(([id, label]) => `<button type="button" data-view="${id}" aria-pressed="${id === view}">${label}</button>`).join('')}</div>`;
/** What the modern view left out, so that nobody takes a short list for everything. */
const leftOut = (one, more, out, also = '') => {
  const n = total(out);
  return n || also ? `<div class="wrap left"><span>${n ? `${many(n, one, more)} left out: ${Object.keys(REASONS).filter(k => out[k]).map(k => `${F(out[k])} ${REASONS[k]}`).join(', ')}.` : ''}${also}</span> <button type="button" class="lk" data-view="classic">Show everything in ${CLASSIC}</button></div>` : '';
};

const styled = n => { const m = /^(\S+)( sp\. .*| sp\.)$/.exec(n); return m ? `<i>${E(m[1])}</i>${E(m[2])}` : n ? `<i>${E(n)}</i>` : 'No name'; };
const short = id => `DM ${id.slice(0, 4)} ${id.slice(4, 8)} ${id.slice(8, 12)}`;
/** Adds up [value, count] pairs by value, the most common first. */
const addUp = pairs => [...pairs.reduce((m, [v, n]) => m.set(v, (m.get(v) || 0) + n), new Map())].sort((a, b) => b[1] - a[1]);
const tally = values => addUp(values.map(v => [v, 1]));
/** Records flagged as contaminants or wrong sequences stay in the list of records, but give no name and are not counted. */
const trusted = records => records.filter(r => !r.flags);
/** How many specimens carry each value of a field. */
const bySpecimen = (records, field) => tally([...new Set(trusted(records).map(r => `${specimenOf(r)}\t${r[field]}`))].map(x => x.slice(x.indexOf('\t') + 1)));
/** Which specimen a record is of. Records of one specimen are linked in the edition: two reads of an observation, or one collection on two sites. */
const specimenOf = r => r.specimen || r.observation || r.record;
const specimens = records => new Set(trusted(records).map(specimenOf)).size;
/** The records of each specimen, by specimen. */
const linked = records => {
  const all = new Map();
  for (const x of new Map(records.map(r => [r.record, r])).values()) all.has(specimenOf(x)) ? all.get(specimenOf(x)).push(x) : all.set(specimenOf(x), [x]);
  return all;
};
const some = (list, most, one) => `${list.slice(0, most).join(', ')}${list.length > most ? ` and ${many(list.length - most, `other ${one}`)}` : ''}`;

const SQUARES = `YT0,0 NT1,0 NU2,0 AK0,1 BC1,1 AB2,1 SK3,1 MB4,1 ON6,1 QC8,1 NL12,0 NB11,1 NS12,1 PE12,2 ME11,2 VT9,2 NH10,2 WA1,2 ID2,2 MT3,2 ND4,2 MN5,2 WI6,3 MI7,3 NY8,3 MA9,3 RI10,3
OR1,3 NV2,3 WY3,3 SD4,3 IA5,3 IL6,4 IN7,4 OH8,4 PA9,4 NJ10,4 CT11,3 CA1,4 UT2,4 CO3,4 NE4,4 MO5,4 KY6,5 WV7,5 VA8,5 MD9,5 DE10,5 DC11,5 AZ2,5 NM3,5 KS4,5 AR5,5 TN6,6 NC7,6 SC8,6 OK4,6 LA5,6 MS6,7
AL7,7 GA8,7 HI0,7 TX4,7 FL9,8 PR11,8`.split(/\s+/).map(x => /^(..)(\d+),(\d+)$/.exec(x)).map(([, code, x, y]) => [code, x * 10, y * 10, 9, 9])
  .concat([['Europe', 136, 0, 22, 28], ['Asia', 136, 31, 22, 28], ['Elsewhere', 136, 62, 22, 28]]);
/** The states and provinces a match comes from, given as [square, count], drawn as squares, with Europe, Asia and elsewhere at the right. */
function smallMap(squares, width) {
  const counts = new Map(addUp(squares.filter(x => x[0])));
  if (!counts.size) return '<span></span>';
  const most = Math.max(...counts.values()), paths = { none: '', few: '', many: '' };
  for (const [code, x, y, w, h] of SQUARES) {
    const n = counts.get(code) || 0;
    paths[!n ? 'none' : n >= 3 || n === most ? 'many' : 'few'] += `M${x} ${y}h${w}v${h}h-${w}z`;
  }
  return `<svg viewBox="0 0 158 90" width="${width}" aria-hidden="true">${Object.entries(paths).map(([k, d]) => `<path d="${d}" fill="var(--${k})"/>`).join('')}</svg>`;
}

/** Lines over the pasted sequence's length, marked where each match differs. */
function bar(lines, length) {
  let y = 0, d = { axis: '', plain: '', valid: '', ignored: '', counted: '' };
  for (const { height, parts, ...only } of lines) {
    const mid = y + height / 2, thin = Math.min(.5, height / 4);
    d.axis += `M0 ${mid - thin}H${length}V${mid + thin}H0Z`;
    for (const { from, to, marks, valid } of parts || [only]) {
      d[valid ? 'valid' : 'plain'] += `M${from - 1} ${y}H${to}V${y + height}H${from - 1}Z`;
      for (const [at, ignored] of marks) d[ignored ? 'ignored' : 'counted'] += `M${at - .5} ${y}V${y + height}`;
    }
    y += height + 1;
  }
  const close = lines[0].close, tall = Math.max(1, y - 1);
  return `<svg class="diff" viewBox="0 0 ${length} ${tall}" preserveAspectRatio="none" aria-hidden="true"${lines.length > 1 ? ` style="height:${Math.max(18, tall)}px"` : ''}>
<path d="${d.axis}" fill="var(--edge)"/><path d="${d.plain}" fill="var(--${close ? 'close' : 'far'})"/><path d="${d.valid}" fill="var(--${close ? 'close-valid' : 'rule'})"/>
${['ignored', 'counted'].map(k => `<path d="${d[k]}" stroke="var(--${k})" stroke-width="2" vector-effect="non-scaling-stroke"/>`).join('')}</svg>`;
}

/** One line of a list. Opening it shows `rows.get(key).panel(detail)` or the rows inside it. */
function line(key, { kind = '', name, title, href, tag = '', note, bar, identity, squares = [], where = [], first, second, held }) {
  rows.set(key, held);
  const isOpen = open.has(key);
  const arrow = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--soft)" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>';
  const button = `<button type="button" class="open${href || title ? ' only' : ''}" data-row="${E(key)}" aria-expanded="${isOpen}"${href || title ? ` aria-label="Details of ${name}"` : ''}>${arrow}`, under = `<span class="sub cut">${note}</span></span>`;
  return `<div class="row r ${kind}"><div class="name">${href || title ? `${button}</button><span>${title || `<span class="t cut"><a href="${href}">${name}</a>${tag}</span>`}${under}` : `${button}<span><span class="t cut">${name}${tag}</span>${under}</button>`}</div>
${bar}<div class="id"><b>${identity[0]}</b><span class="soft">${identity[1]}</span></div>
<div class="found">${kind.includes('kid') ? '<span></span>' : smallMap(squares, kind.includes('lead') ? 120 : 76)}<span>${where.map(x => `<span class="cut">${E(x)}</span>`).join('')}</span></div>
${[first, second].map(([text, unit, tone = '']) => `<div class="num ${tone}" data-unit="${unit}">${text}</div>`).join('')}</div>${isOpen ? held.inside(open.get(key), key) : ''}`;
}

const listHead = (length, regions, titles) => `<div class="head"><div class="row"><div class="name" style="padding-inline-start:24px">${titles[0]}</div>
<div class="regions" title="Your sequence">${strip(regions.length ? regions : [{ name: null, from: 0, to: length }], length)}</div>
<div class="id"><span>${titles[1]}</span><span>${titles[2]}</span></div><div class="found" style="font-weight:600">Found in</div><div class="num">${titles[3]}</div><div class="num">${titles[4]}</div></div></div>`;
const detailSwitch = (key, options, now) => `<div class="sw" role="group" aria-label="Details">${options.map(([id, label]) =>
  `<button type="button" data-detail="${id}" data-of="${E(key)}" aria-pressed="${id === now}">${label}</button>`).join('')}</div>`;

/** Two sequences lined up, 60 columns at a time. `ops`: = same, ~ fits an unclear base, X changed, + only in the pasted one, - only in the match. */
function lineUp(query, match, ops, q, t, back = false) {
  const blocks = [];
  for (let at = 0; at < ops.length; at += 60) {
    const part = [...ops.slice(at, at + 60)], from = [q, t], text = [[], []];
    const kind = { '=': '', '~': 'u', X: 'x', '+': 'g', '-': 'g', x: 'u', '>': 'u', '<': 'u' }; // u: not counted
    part.forEach((op, i) => {
      const a = query[at + i], b = match[at + i];
      if (a !== '-') q++;
      if (b !== '-') t += back ? -1 : 1;
      for (const [side, base] of [[0, a], [1, b]]) text[side].push(kind[op] ? `<span class="${kind[op]}">${base}</span>` : base);
    });
    const start = n => String(n).padStart(5);
    blocks.push(`<div><em>Yours ${start(from[0])}</em> ${text[0].join('')} <em>${q - 1}</em>\n<em>Match ${start(from[1])}</em> ${text[1].join('')} <em>${back ? t + 1 : t - 1}</em></div>`);
  }
  return `<div class="align" tabindex="0" role="region" aria-label="Alignment">${blocks.join('')}</div>`;
}

// ---------------------------------------------------------------- the DataMine tab

/** Gapped texts and marks of a match, along the pasted sequence. */
function along(h, p) {
  if (h.marks) return h;
  let q = h.q, t = h.t;
  h.marks = []; h.query = ''; h.match = '';
  for (const op of h.ops) {
    h.query += '-<'.includes(op) ? '-' : p.bases[q++];
    h.match += '+>'.includes(op) ? '-' : h.bases[t++];
    if (op !== '=') h.marks.push([p.start + Math.max(1, q), 'X+-'.includes(op) ? 0 : 1]);
  }
  h.from = p.start + h.q + 1; h.to = p.start + q;
  return h;
}

const pct = n => n.toFixed(2);
const SITES = { inat: ['iNat', 'iNaturalist', 'https://www.inaturalist.org/observations/'], mo: ['MO', 'Mushroom Observer', 'https://mushroomobserver.org/'],
  mp: ['MP', 'MyCoPortal', 'https://www.mycoportal.org/portal/collections/individual/index.php?occid='] };
/** The number of an observation or collection where it is kept, "iNat 5" for "inat:5", or nothing if it is on none of the three sites. */
const numberOf = key => { const [site, id] = (key || '').split(':'); return SITES[site] && id ? `${SITES[site][0]} ${id}` : ''; };
/** That number as a link, which opens in a new window. */
const observationLink = key => {
  const [site, id] = (key || '').split(':'), number = numberOf(key);
  return number && `<a class="obs" href="${SITES[site][2]}${encodeURIComponent(id)}" target="_blank" rel="noopener" title="Open on ${SITES[site][1]} in a new window">${E(number)}<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 17L17 7M8 7h9v9"/></svg></a>`;
};
const source = x => observationLink(x.observation);
const recordLink = x => /^MM\d+$/.test(x.record) ? `https://mycomap.org/sequences/${x.record.slice(2)}` : `https://www.ncbi.nlm.nih.gov/nuccore/${encodeURIComponent(x.record)}`;
const FEW = 50;

/**
 * Specimens whose records the modern view left out. `unseen` is record → [record, why], and `hits` what is still shown. A specimen can have
 * several reads: it is left out only if none of them is shown, and `again` counts the left out reads of the others.
 */
function specimensLeftOut(unseen, hits) {
  const shows = new Set(hits.flatMap(h => h.records).map(specimenOf)), out = Object.fromEntries(Object.keys(REASONS).map(k => [k, 0])), lost = new Map();
  for (const [x, why] of unseen.values()) {
    const key = specimenOf(x);
    if (!lost.has(key)) lost.set(key, { reads: [], listed: shows.has(key) });
    lost.get(key).reads.push([x, why]);
  }
  for (const s of lost.values()) if (!s.listed) out[Object.keys(REASONS).find(k => s.reads.some(r => r[1] === k))]++;
  const list = [...lost.values()].sort((a, b) => a.listed - b.listed || b.reads.length - a.reads.length);
  return { unseen, out, lost: list, again: list.filter(s => s.listed).reduce((n, s) => n + s.reads.length, 0) };
}
let showLost = false;
/** The line that says what was left out of a region's matches, and the list of it. */
function leftOutPart(p) {
  if (!p.lost?.length) return '';
  const also = p.again ? ` ${total(p.out) ? 'Also left out: ' : 'Left out: '}${many(p.again, `${total(p.out) ? 'more ' : ''}read`)} of observations that are listed.` : '';
  const most = 200, open = `<button type="button" class="lk" data-lost aria-expanded="${showLost}">${showLost ? 'Hide them' : 'Show them'}</button>`;
  return `${leftOut('MycoMap observation', 'MycoMap observations', p.out, also).replace('<button', `${open} <button`)}${!showLost ? '' : `<div class="wrap lost"><table class="stack"><thead><tr><th>Observation</th><th>Name on it</th><th>Place</th><th>Reads left out</th></tr></thead><tbody>${p.lost.slice(0, most).map(({ reads, listed }) =>
    `<tr><td>${[...new Set(reads.map(([x]) => source(x)).filter(Boolean))].join('<br>') || 'No outside record'}${listed ? '<span class="tag">Listed by another read</span>' : ''}</td><td>${styled(reads[0][0].name)}</td><td>${E(reads[0][0].place)}</td><td>${reads.map(([x, why]) => `<a href="${recordLink(x)}" target="_blank" rel="noopener" title="Open the sequence">${REASONS[why]}</a>`).join('<br>')}</td></tr>`).join('')}</tbody></table>${p.lost.length > most ? `<p class="soft">And ${F(p.lost.length - most)} more. ${shownBy ? 'The full table' : 'The classic view'} has them all.</p>` : ''}</div>`}`;
}

/** The samples a match was found in, which are asked for when someone first looks at them. */
function samplesTable(h, p, key) {
  const now = listedSamples.get(`${p.region}:${h.id}`);
  if (!now) { loadSamples(h, p); return '<p class="soft">Loading the samples…</p>'; }
  if (now.error) return `<p class="soft">${E(now.error)} <button type="button" class="lk" data-samples="${E(key)}">Try again</button></p>`;
  return `<table class="stack"><thead><tr><th>Sampled</th><th>Place</th><th>Collected</th><th>Copies</th><th>Study</th></tr></thead><tbody>${now.map(s =>
    `<tr><td>${E([s.material, s.habitat, s.host].filter(Boolean).join(', ') || 'Not stated')}</td><td>${E(placeOf(s.state, s.country))}</td><td>${E((s.collected_from || '').slice(0, 7))}</td><td>${many(s.reads, 'copy', 'copies')}</td><td>${E(s.study_title)} <a href="${ARCHIVE.study(s.study)}">${E(s.study)}</a></td></tr>`).join('')}</tbody></table>${h.samples > now.length ? `<p class="soft">And ${F(h.samples - now.length)} more samples.</p>` : ''}`;
}
const listedSamples = new Map(); // region and ID → its first samples, or why they could not be loaded
const asked = new Set();
async function loadSamples(h, p) {
  const what = `${p.region}:${h.id}`;
  if (asked.has(what)) return;
  asked.add(what);
  try { listedSamples.set(what, (await ask(`sequences/${h.id}/samples?region=${p.region}&limit=${FEW}`)).samples); } catch (e) { listedSamples.set(what, { error: e.message }); }
  asked.delete(what);
  redraw();
}

const regionTag = p => `<span class="reg ${p.region} ${LOCI.color(LOCI.of(p.region))}">${LOCI.region(p.region)}</span>`;
/** The page of a sequence. The same bases can be a region of 18S and the end of a wider one, so those say which. */
const pageOf = (h, p) => `/sequences/${h.id}${isITS(p) ? '' : `?region=${p.region}`}`;
/** For ITS only what is likely not a fungus is tagged, because nearly all the others are. */
const kindTag = h => { const said = h.group ? LOCI.other(h.group) : LOCI.fungal(h.fungal); return said ? `<span class="tag">${said}</span>` : ''; };
/** What people call a region, or both of them together. */
const named = p => (p.region === 'both' ? 'ITS1 and ITS2' : LOCI.region(p.region));

/** The other records of a record's specimen among a region's matches, each with the sequence it has. */
function kinOf(x, p) {
  if (!p.kin) {
    p.kin = new Map();
    for (const h of p.hits) for (const r of h.records) p.kin.set(specimenOf(r), [...(p.kin.get(specimenOf(r)) || []), [r, h.id]]);
  }
  return (p.kin.get(specimenOf(x)) || []).filter(([r]) => r.record !== x.record);
}
const marksOf = x => [x.marks & TYPE && 'type', x.marks & VALIDATED && 'validated', x.marks & FUNGARIUM && 'in a fungarium', x.flags && `flagged: ${E(x.flags)}`];
/** Every record that has a match's bases, by its own number, for the classic view. */
const recordsTable = (h, p) => `<p class="soft">${many(h.records.length, 'record')} from ${many(specimens(h.records), 'specimen')}. A specimen with several records counts once, and flagged records are not counted.</p><table class="stack"><thead><tr><th>Sequence</th><th>Name on the specimen</th><th>Place</th><th>Specimen</th><th>Notes</th></tr></thead><tbody>${h.records.slice(0, FEW).map(x =>
      `<tr><td><a href="${recordLink(x)}">${E(x.record)}</a></td><td>${styled(x.name)}</td><td>${E(x.place)}</td><td>${source(x)}</td><td>${[...marksOf(x), (kin => kin.length && `same specimen as ${some(kin.map(([r, id]) => `<a href="${recordLink(r)}">${E(r.record)}</a>${id === h.id ? '' : ` on ${short(id)}`}`), 3, 'record')}`)(kinOf(x, p))].filter(Boolean).join(', ')}</td></tr>`).join('')}</tbody></table>${h.records.length > FEW ? `<p class="soft">And ${F(h.records.length - FEW)} more records.</p>` : ''}`;
/** Its specimens, by the number of their observation, for the modern view. A specimen with several records is one line. */
function specimensTable(h) {
  const all = [...linked(h.records).values()];
  return `<table class="stack"><thead><tr><th>Specimen</th><th>Name on it</th><th>Place</th><th>Notes</th><th>Sequences</th></tr></thead><tbody>${all.slice(0, FEW).map(reads => {
    const x = reads.find(r => !r.flags) || reads[0], numbers = [...new Set(reads.map(source).filter(Boolean))];
    return `<tr><td>${numbers.join('<br>') || (isRead(x) ? 'No observation number' : 'GenBank record')}</td><td>${styled(x.name)}</td><td>${E(x.place)}</td><td>${[...new Set(reads.flatMap(marksOf).filter(Boolean))].join(', ')}</td><td>${reads.map((r, i) => `<a href="${recordLink(r)}" target="_blank" rel="noopener">${isRead(r) ? `Sequence${reads.length > 1 ? ` ${i + 1}` : ''}` : E(r.record)}</a>`).join(', ')}</td></tr>`;
  }).join('')}</tbody></table>${all.length > FEW ? `<p class="soft">And ${F(all.length - FEW)} more specimens.</p>` : ''}`;
}
function dataminePanel(h, p, detail, key) {
  const now = detail || 'alignment', whole = h.to - h.from + 1 >= p.bases.length;
  const body = {
    alignment: () => `${lineUp(h.query, h.match, h.ops, h.from, h.t + 1)}<div class="legend"><span><i></i>Changed base</span><span><i class="g"></i>Extra or missing base</span>${/[~x<>]/.test(h.ops) ? '<span><i class="u"></i>Not counted: an unclear base that fits, a repeat of another length (AAG against AGG, for example), or more of the same gap</span>' : ''}${whole ? '' : `<span>Compared over ${h.to - h.from + 1} of your bases, because one of the two stops there</span>`}</div>`,
    samples: () => samplesTable(h, p, key),
    vouchers: () => (view === 'classic' ? recordsTable(h, p) : specimensTable(h)),
    sequence: () => `<pre>&gt;${short(h.id).replaceAll(' ', '_')} ${p.region}\n${h.bases}</pre>`,
  };
  return `<div class="panel"><div class="wrap"><h3><a href="${pageOf(h, p)}">${short(h.id)}</a>${regionTag(p)}${kindTag(h)}</h3><p class="ref">Full ID ${h.id}</p>${asideOf(h)}<p class="links"><a class="b" href="${pageOf(h, p)}">Open its page</a></p>
${detailSwitch(key, [['alignment', 'Alignment'], h.samples && ['samples', `Samples ${F(h.samples)}`], h.records.length && ['vouchers', view === 'classic' ? `Specimen records ${F(h.records.length)}` : `Specimens ${F(linked(h.records).size)}`], ['sequence', 'Sequence']].filter(Boolean), now)}
${body[now]()}</div></div>`;
}

/** The most common places with their counts, and how many more there are. */
const placesOf = (where, most) => [...where.slice(0, most).map(([x, c]) => `${/^(US|CA)$/.test(x) ? `${x}, no state` : x.replace(/, (US|CA)$/, '')} ${F(c)}`), where.length > most ? `and ${many(where.length - most, 'more place')}` : ''];

/** One sequence. In the combined list it is `row`, and `h` holds only the records that stand on that line. */
function datamineRow(h, p, length, kid = false, row = null) {
  along(h, p);
  const labels = bySpecimen(h.records.filter(r => r.name), 'name'), type = h.records.some(r => r.marks & TYPE), n = specimens(h.records);
  const spots = [...h.places, ...h.records.map(x => ({ ...x, n: 1 }))], where = addUp(spots.filter(x => x.place).map(x => [x.place, x.n]));
  return line(row ? row.key : `${p.region}:${h.id}`, {
    kind: kid ? 'kid' : h.same ? 'lead' : '', name: short(h.id), href: pageOf(h, p), tag: (row ? regionTag(p) : '') + kindTag(h) + (type ? '<span class="tag">Type</span>' : '') + errorTag(h),
    note: labels.length ? `Specimen name: ${some(labels.map(x => styled(x[0])), 1, 'name')}` : n ? 'Specimen without a name' : h.records.length ? 'Only flagged records' : onlyAside(h) ? `On MycoMap: ${E(h.aside.records[0].reasons.join(', ') || 'no reason given')}` : 'No specimen',
    bar: bar([{ from: h.from, to: h.to, marks: h.marks, close: !h.edits, height: 16 }], length),
    identity: [pct(100 * (1 - h.edits / h.span)), h.edits], squares: spots.map(x => [x.square, x.n]),
    where: [...placesOf(where, h.same && !kid ? 3 : 1), h.materials.join(', ')].filter(Boolean),
    first: [h.samples ? F(h.samples) : '–', 'samples'], second: [n || '–', 'specimens', n ? 'v' : ''],
    held: { inside: (detail, key) => (row ? panelsOf(row) : dataminePanel(h, p, detail, key)) },
  });
}

/**
 * A line of the combined list: the ITS1 and the ITS2 that the same specimens have, or one sequence alone. Samples are counted for
 * each sequence, because no read of a sample holds both.
 */
function joinedRow(row, p, length, kid = false) {
  const { parts, records } = row, labels = bySpecimen(records.filter(x => x.name), 'name'), n = specimens(records);
  if (parts.length === 1) return datamineRow({ ...parts[0].h, records }, parts[0].p, length, kid, row);
  parts.forEach(({ h, p: of }) => along(h, of));
  const homes = homesOf(records), where = addUp(homes.filter(x => x.place).map(x => [x.place, x.n]));
  return line(row.key, {
    kind: kid ? 'kid' : row.same ? 'lead' : '', name: parts.map(x => short(x.h.id)).join(' and '), href: `/sequences/${parts[0].h.id}`,
    title: parts.map(({ h, p: of }, i) => `<span class="t cut"><a href="/sequences/${h.id}">${short(h.id)}</a>${regionTag(of)}${errorTag(h)}${!i && records.some(x => x.marks & TYPE) ? '<span class="tag">Type</span>' : ''}</span>`).join(''),
    note: labels.length ? `Specimen name: ${some(labels.map(x => styled(x[0])), 1, 'name')}` : n ? 'Specimen without a name' : 'Only flagged records',
    bar: bar([{ parts: parts.map(x => x.h), close: !row.edits, height: 16 }], length), identity: [pct(alike(row)), row.edits],
    squares: [...homes, ...parts.flatMap(x => x.h.places)].map(x => [x.square, x.n]), where: placesOf(where, row.same && !kid ? 3 : 1).filter(Boolean),
    first: [inLines(parts.map(x => (x.h.samples ? F(x.h.samples) : '–'))), 'samples'], second: [n || '–', 'specimens', n ? 'v' : ''],
    held: { inside: () => panelsOf(row) },
  });
}
const inLines = texts => texts.map(x => `<span class="each">${x}</span>`).join('');
/** The details of each sequence on a line, one under the other, each with its own switch. */
const panelsOf = row => row.parts.map(({ h, p }) => { along(h, p); const key = `${row.key}:${p.region}:${h.id}`; return dataminePanel(h, p, open.get(key), key); }).join('');
/** Where the specimens of some records come from. One with several records counts once. */
const homesOf = records => [...new Map(records.map(x => [specimenOf(x), x])).values()].map(x => ({ ...x, n: 1 }));

/** How alike a match and the pasted region are, in percent, as the page writes it: so 99.2 holds what reads 99.20. */
const alike = h => Number(pct(100 * (1 - h.edits / h.span)));
/** The matches that are merged into one result, closest first, and the others. One alone has nothing to be merged with. */
function merged(hits) {
  const close = merge.on ? hits.filter(h => alike(h) >= merge.at) : [];
  return close.length > 1 ? { group: close, rest: hits.filter(h => alike(h) < merge.at) } : { group: [], rest: hits };
}

/** The sequences of some matches that public samples hold, by region. */
function sampledIds(group, p) {
  const lists = Object.fromEntries((p.region === 'both' ? ['ITS1', 'ITS2'] : [p.region]).map(x => [x, new Set()]));
  for (const row of group) for (const { h, p: of } of row.parts || [{ h: row, p }]) if (h.samples) lists[of.region].add(h.id);
  return Object.fromEntries(Object.entries(lists).map(([k, v]) => [k, [...v]]));
}
const sums = new Map(); // region and IDs → the samples that hold any of them, or why they could not be counted
/** What some matches add up to over the public samples, each sample counted once. Undefined while the server counts. */
function addedUp(group, p, checked = false) {
  const ids = sampledIds(group, p), what = JSON.stringify(ids);
  if (!checked && Object.values(ids).every(x => !x.length)) return { samples: 0, studies: 0, places: [], materials: [] };
  if (!sums.has(what)) {
    sums.set(what, undefined);
    ask('sequences/together', ids).catch(e => ({ error: e.message })).then(sum => { sums.set(what, sum); redraw(); });
  }
  return sums.get(what);
}

/** What to ask the server to merge, besides the sequence, where matches past the list are alike enough. Null where the list will do. */
function pastList(r, p) {
  if (!merge.on || view === 'classic' || cut !== null || !goesPast(p.beyond, p.bases.length, merge.at)) return null;
  return { region: p.region, identity: merge.at, likely_errors: hideErrors || r.errorsLeftOut ? 'hide' : 'show', non_fungi: hideOthers || r.othersLeftOut ? 'hide' : 'show', ...(onlySpecimens && { specimens: 'only' }) };
}
const wholes = new Map(); // what was asked → every match that is merged, added up by the server, or why it could not
/**
 * What is merged where a search lists only the closest matches and more of them are alike enough: all of them, added up by the server. Null where
 * the list holds them all, and undefined while the server adds them up. A saved result has only its list, unless it was cited with the same
 * options, and the classic view shows what is listed.
 */
function wholeOf(one, r, p) {
  const options = pastList(r, p);
  if (!options || saved && !saved.hasMerged(options)) return null;
  const question = JSON.stringify({ sequence: one.bases, difference: searched, ...options });
  if (!wholes.has(question)) {
    if (wholes.size > 20) wholes.delete(wholes.keys().next().value);
    wholes.set(question, undefined);
    ask('merged', question, x => x).then(async sum => {
      const records = sum.records.map(recordOf);
      await live(records);
      for (const x of records) x.square = squareOf(...placeParts(x.place));
      return { ...sum, question, records: records.filter(x => !x.gone && !hiddenFor(x)) };
    }).catch(e => ({ error: e.message })).then(sum => { wholes.set(question, sum); redraw(); });
  }
  return wholes.get(question);
}
/** The merged matches as the map and the totals need them: the sequences, the specimens' records and what to call them. */
const allMerged = (group, p, whole) => whole ? { ids: whole, records: whole.records, name: countMerged(whole.matches, p) } : { ids: sampledIds(group, p), records: group.flatMap(h => h.records), name: mergedName(group, p) };

const rowOf = (h, ...rest) => (h.parts ? joinedRow : datamineRow)(h, ...rest);

/** The land under the maps. A saved result has its own, because the spots of its finds only fit that. */
const land = async () => {
  if (saved?.land) return saved.land;
  const response = await fetch('/data/land.json');
  if (!response.ok) throw new Error('The map could not be loaded.');
  return response.json();
};
const finds = mergedFinds({ E, F, many, some, tally, addUp, styled, source, recordLink, placeOf, placeParts, ask, land, open: key => open.has(key), redraw: () => redraw(), TYPE,
  showing: on => {
    mapOpen = on;
    tell({ type: 'full', on });
    if (!on) tellSize(true);
    // The other site first makes this frame as large as its window. Opened before that, the map would make the browser scroll that site to it.
    else if (shownBy) return new Promise(ready => { addEventListener('resize', ready, { once: true }); setTimeout(ready, 300); });
  } });
const chart = distanceChart({ E, F, many, some, styled, ask, redraw: () => redraw() });
/** For the classic view: what is merged and how it is counted, or that the samples could not be. */
function mergedNote(group, p, sum) {
  const far = Math.max(...group.map(h => h.edits));
  return `<div class="wrap sec"><h3>${merge.at}% or closer to your ${named(p)}, merged</h3> <span class="soft">${sum?.error ? `The samples could not be counted. ${E(sum.error)} <button type="button" class="lk" data-recount>Try again</button>`
    : `${far ? `Up to ${many(far, 'difference')}. ` : ''}Each sample, study and specimen counts once.${sum?.samples ? ` The samples are from ${many(sum.studies, 'study', 'studies')}.` : ''}${group.length === p.hits.length && p.total > p.hits.length ? ' More sequences may be this close than are listed.' : ''}`}</span></div>`;
}
const countMerged = (n, p) => `${F(n)} ${p.region === 'both' ? 'matches' : 'sequences'} merged`;
const mergedName = (group, p) => countMerged(group.length, p);
/** The samples of what is merged: '…' while the server counts them. */
const mergedSamples = sum => !sum ? '…' : sum.error ? '?' : sum.samples ? F(sum.samples) : '–';
/** From the least to the most, or the one value they all have. */
const range = (values, write = F) => { const [a, b] = [Math.min(...values), Math.max(...values)].map(write); return a === b ? a : `${a}–${b.replace(/\.0+$/, '')}`; };
const moreMerged = (group, p) => moreOf(group.length, p.region === 'both' ? 'merged line' : 'merged sequence');

/** The merged result of the modern view: what it adds up to, and its matches when they are asked for. `whole` is what the server added up, where the list doesn't hold all of it. */
function mergedPart(group, p, length, regions, checked, whole) {
  if (whole === undefined) return `<div class="wrap"><div class="sum"><p class="adding" role="status">Adding up every match ${merge.at}% or closer…</p></div></div>`;
  if (whole?.error) return `<div class="wrap"><div class="sum"><p class="adding">The merged matches could not be added up. ${E(whole.error)} <button type="button" class="lk" data-recount>Try again</button></p></div></div>`;
  const { ids, records, name } = allMerged(group, p, whole), far = whole ? whole.counts.length - 1 : Math.max(...group.map(h => h.edits));
  const key = `${p.region}:merged`, isOpen = open.has(key), labels = bySpecimen(records.filter(r => r.name), 'name');
  return `<div class="wrap"><div class="sum"><div class="top"><div><h3>${name}${records.some(r => r.marks & TYPE) ? '<span class="tag">Type</span>' : ''}</h3><p>${range(whole ? whole.identity : group.map(alike), pct)}% identical to your ${named(p)}, ${far ? `with ${many(far, 'difference')} at most` : 'with no difference counted'}. ${labels.length ? `Specimen names: ${some(labels.map(([x, c]) => `${styled(x)} (${F(c)})`), 3, 'name')}.` : records.length ? 'The specimens have no name.' : 'No specimen is this close.'}${whole ? ` The closest ${F(group.length)} are listed.` : group.length === p.hits.length && p.total > p.hits.length ? ' More sequences may be this close than are listed.' : ''}</p></div>
<button type="button" class="b" data-row="${key}" aria-expanded="${isOpen}">${isOpen ? 'Hide' : 'Show'} the merged matches</button></div>${finds.summary(key, ids, records, checked?.samples)}</div></div>${isOpen ? `${listHead(length, regions, HEADS)}${group.slice(0, page).map(h => rowOf(h, p, length, true)).join('')}${moreMerged(group, p)}` : ''}`;
}
const HEADS = ['Sequence', 'Identity, %', 'Differences', 'Samples', 'Specimens'];

/** The switch for merging and its percentage, and what that does when it isn't plain to see. */
function mergeTools(inside) {
  const close = inside.filter(h => alike(h) >= merge.at).length, short = merge.at < 100 * (1 - searched) - 1e-9;
  return `<span class="merge"><label><input type="checkbox" id="merge-on"${merge.on ? ' checked' : ''}> Merge if at least</label> <input class="b" type="number" id="merge-at" min="50" max="100" step="0.1" value="${merge.at}" aria-label="Percent identical to yours"> <label for="merge-at">% identical</label></span>${!merge.on ? ''
    : short ? `<span>This search only looks up to ${searched * 100}% away.${maySearch ? ' Choose more under “Show matches” to merge more.' : ''}</span>` : close < 2 ? `<span>${close ? 'Only one match is' : 'No match is'} that close, so nothing is merged.</span>` : ''}`;
}

/**
 * A region's matches as the chosen view shows them. The modern view leaves out MycoMap records that are not validated, are
 * non-targets or come from the wrong specimen, and with them a sequence that nothing else vouches for. GenBank types are not MycoMap's to validate, so they stay.
 */
const hiddenFor = x => /^MM\d+$/.test(x.record) ? whyNot(x.flags, x.marks & VALIDATED) : '';
function seen(p) {
  if (view === 'classic') return p;
  if (p.modern) return p.modern;
  const unseen = new Map();
  const hits = p.hits.map(h => ({ ...h, records: h.records.filter(x => {
    const why = hiddenFor(x);
    if (why) unseen.set(x.record, [x, why]);
    return !why;
  }) })).filter(h => h.samples || h.records.length || h.aside);
  return p.modern = { ...p, short: null, hits, total: p.total - p.hits.length + hits.length, ...specimensLeftOut(unseen, hits) };
}

const errorTag = h => (h.oneSample ? '<span class="tag" title="Read twice or more, but in one sample only">One sample</span>' : '') + (h.likelyError ? '<span class="tag">Likely error</span>' : '') + (onlyAside(h) ? ' <span class="soft" title="MycoMap’s curators took it out of the collection. No public sample and no specimen listed here has it">Set aside</span>' : '');
/** Whether only what MycoMap's curators set aside has a sequence. */
const onlyAside = h => !!h.aside && !h.samples && !h.records.length;
/** What MycoMap set aside with exactly a match's bases, each with its specimen. */
const asideOf = h => (!h.aside ? '' : `<p class="ref">Set aside on MycoMap: ${h.aside.records.map(r => `<a href="${E(r.url)}">${view === 'classic' ? E(r.id) : 'a sequence'}</a>, ${E(r.reasons.join(', ') || 'no reason given')}${r.observation_url ? `, ${E(r.relation)} <a href="${E(r.observation_url)}" target="_blank" rel="noopener">${E(numberOf(r.observation) || r.observation)}</a>` : ''}`).join('; ')}${h.aside.total > h.aside.records.length ? `; <a href="/sequences/${h.id}#aside">and ${F(h.aside.total - h.aside.records.length)} more</a>` : ''}</p>`);
/** Whether a match is likely a plant, an animal or other life that isn't a fungus. */
const isOther = h => h.fungal === 'not fungal';
/** The matches without likely one-base machine errors, and without what is likely not a fungus, if that was asked for. The sequence that was pasted always stays, and so do those of specimens. */
function filtered(p) {
  if (onlySpecimens) { const hits = p.hits.filter(h => h.records.some(x => /^MM\d+$/.test(x.record))); p = { ...p, hits, total: p.total - p.hits.length + hits.length, withoutSpecimens: p.hits.length - hits.length }; }
  if (!hideErrors && !hideOthers) return p;
  const wrong = h => hideErrors && !h.same && !h.records.length && h.likelyError, other = h => hideOthers && !h.same && !h.records.length && !wrong(h) && isOther(h);
  const hits = p.hits.filter(h => !wrong(h) && !other(h));
  return { ...p, hits, total: p.total - p.hits.length + hits.length, hiddenErrors: p.hits.filter(wrong).length, hiddenOthers: p.hits.filter(other).length };
}

/**
 * Both regions as one list. The ITS1 and the ITS2 that the same specimens have make one line, compared over both. A sequence that no
 * listed specimen ties to the other region is a line of its own: a read from a public sample holds only one of the two.
 */
function join(pieces) {
  const ties = new Map(), lines = new Map(), used = new Set();
  for (const p of pieces) for (const h of p.hits) for (const x of h.records) {
    if (!ties.has(x.record)) ties.set(x.record, { record: x, parts: {} });
    ties.get(x.record).parts[p.region] ||= { h, p };
  }
  const add = (parts, records) => {
    const key = `both:${parts.map(x => x.h.id.slice(0, 16)).join('+')}:${parts.map(x => x.p.region).join('+')}`;
    if (!lines.has(key)) lines.set(key, { key, parts, records: [] });
    lines.get(key).records.push(...records);
    parts.forEach(x => used.add(x.h));
  };
  for (const { record, parts } of ties.values()) add(pieces.map(p => parts[p.region]).filter(Boolean), [record]);
  for (const p of pieces) for (const h of p.hits) if (!used.has(h)) add([{ h, p }], h.records);
  const sum = (list, of) => list.reduce((n, x) => n + of(x), 0);
  const hits = [...lines.values()].map(x => ({ ...x, edits: sum(x.parts, y => y.h.edits), span: sum(x.parts, y => y.h.span), same: x.parts.length === pieces.length && x.parts.every(y => y.h.same), likelyError: x.parts.some(y => y.h.likelyError), fungal: x.parts.some(y => isOther(y.h)) ? 'not fungal' : null }))
    .sort((a, b) => a.edits - b.edits || b.same - a.same || b.span - a.span || b.records.length - a.records.length);
  const left = pieces[0].unseen && specimensLeftOut(new Map(pieces.flatMap(p => [...p.unseen])), hits);
  const beyond = pieces.map(p => p.beyond).filter(x => x !== null);
  return { region: 'both', bases: pieces.map(p => p.bases).join(''), hits, beyond: beyond.length ? Math.min(...beyond) : null, total: hits.length + sum(pieces, p => p.total - p.hits.length), ...left, hiddenErrors: sum(pieces, p => p.hiddenErrors || 0), hiddenOthers: sum(pieces, p => p.hiddenOthers || 0), withoutSpecimens: sum(pieces, p => p.withoutSpecimens || 0) };
}

let loci = false; // whether the edition that answers also has 18S and 28S
let lociNow = false; // and today's
fetch('/data/facts.json').then(x => x.json()).then(f => {
  if (!f.loci) return;
  lociNow = true;
  if (!saved) loci = true;
  if ($('lede')) $('lede').textContent = 'Find every close match to an ITS, 18S or 28S sequence, and exactly where they differ.';
  $('bases').placeholder = 'Paste raw bases or FASTA, up to 100 sequences. Whole ITS, ITS1 or ITS2 alone, 18S or 28S, either strand. Primers can stay on.';
  for (const x of document.querySelectorAll('[data-loci]')) x.hidden = false;
}).catch(() => {});
let usual = ''; // the region a result opens with
function piecesOf(r) {
  const alone = r.pieces.map(seen).map(filtered), how = `${view} ${hideErrors} ${hideOthers} ${onlySpecimens}`;
  const its = alone.filter(isITS); // the only two regions that specimens tie together
  if (r.placed && its.length > 1 && r.both?.how !== how) r.both = { how, piece: join(its) };
  const pieces = r.placed && its.length > 1 ? [r.both.piece, ...alone] : alone;
  const first = r.both ? pieces[0] : pieces.reduce((a, b) => b.total > a.total ? b : a), p = pieces.find(x => x.region === region) || first;
  usual = first.region;
  region = p.region;
  const widest = Math.max(1, ...p.hits.map(h => h.edits), Math.floor(searched * p.bases.length)), upTo = Math.min(cut ?? widest, widest);
  return { pieces, p, widest, upTo, inside: p.hits.filter(h => h.edits <= upTo) };
}

const moreOf = (n, one) => n > page ? `<div class="wrap" style="padding-top:16px"><button type="button" class="b" data-more>Show ${Math.min(PAGE, n - page)} more of ${one ? many(n, one) : F(n)}</button></div>` : '';

/**
 * A list in the order chosen for its classic table. What a column has nothing for comes last, whichever way it is sorted, and equal
 * values stay closest first. A column has a title, what its header says about it (`tip`), and `by`, the value to sort on. `up` means
 * that its first click puts the least, or A, first.
 */
function sorted(list, columns, which) {
  const { by, down } = sorts[which], column = columns.find(c => c.title === by);
  if (!column?.by) return list;
  const known = [], blank = [];
  for (const x of list) { const v = column.by(x); (v === null || v === undefined || v === '' ? blank : known).push([v, x]); }
  known.sort(([a], [b]) => (typeof a === 'string' ? a.localeCompare(b, 'en', { numeric: true, sensitivity: 'base' }) : a - b) * (down ? -1 : 1));
  return [...known, ...blank].map(x => x[1]);
}
/** A new column starts the way it is mostly wanted, and the same one again turns around. */
function sortBy(which, title, down) {
  const now = sorts[which];
  sorts = { ...sorts, [which]: { by: title, down: down ?? (now.by === title ? !now.down : !COLUMNS[which].find(c => c.title === title).up) } };
  page = PAGE;
}
/** On a phone the headers are hidden, so the same choices and explanations stand above the list. */
const sortTools = (columns, which) => {
  const { by, down } = sorts[which];
  return `<div class="wrap sorting"><label>Sort by <select class="b" data-sorting="${which}">${columns.filter(c => c.by).map(c => `<option${c.title === by ? ' selected' : ''}>${c.title}</option>`).join('')}</select></label>
<button type="button" class="b" data-turn="${which}">${down ? 'Most or Z first' : 'Least or A first'}</button>
<details><summary>What the columns mean</summary><dl>${columns.map(c => `<dt>${c.title}</dt><dd>${c.tip}</dd>`).join('')}</dl></details></div>`;
};

/** The classic view: one plain line for each match, none left out. A line's button opens the same details, or the lines that are merged in it (`under`). */
function plainTable(columns, lines, which) {
  const { by, down } = sorts[which], titles = columns.map(c => [c.title, c.number ? 'n' : '']);
  const head = c => {
    const on = c.title === by;
    return `<th scope="col" class="${c.number ? 'n' : ''}"${on ? ` aria-sort="${down ? 'descending' : 'ascending'}"` : ''}>${c.by ? `<button type="button" data-sort="${c.title}" data-which-table="${which}" data-tip="${E(c.tip)} Select to sort." aria-description="${E(c.tip)}">${c.title}<i aria-hidden="true">${on ? (down ? '▼' : '▲') : ''}</i></button>` : `<span tabindex="0" data-tip="${E(c.tip)}" aria-description="${E(c.tip)}">${c.title}</span>`}</th>`;
  };
  return `${sortTools(columns, which)}<div class="wrap classic${lines.some(x => x.strong !== undefined) ? ' weighed' : ''}"><table class="stack"><thead><tr>${columns.map(head).join('')}</tr></thead><tbody>${lines.map(function row({ key, cells, held, strong, under, kid }) {
    rows.set(key, held);
    const isOpen = open.has(key);
    const look = [strong && 'strong', under && 'group', kid && 'under'].filter(Boolean).join(' ');
    return `<tr${look ? ` class="${look}"` : ''}>${cells.map((c, i) => `<td class="${titles[i][1] || ''}" data-l="${titles[i][0]}">${i ? c : `<button type="button" class="lk" data-row="${E(key)}" aria-expanded="${isOpen}">${c}</button>`}</td>`).join('')}</tr>${!isOpen ? '' : under ? `${under.lines().map(x => row({ ...x, kid: true })).join('')}${under.more ? `<tr class="inside"><td colspan="${titles.length}">${under.more}</td></tr>` : ''}` : `<tr class="inside"><td colspan="${titles.length}">${held.inside(open.get(key), key)}</td></tr>`}`;
  }).join('')}</tbody></table></div>`;
}

const MUSHROOM = [['M9.4 13h5.2l.8 5.7c.2 1.3-.8 2.5-2.1 2.5h-2.6c-1.3 0-2.3-1.2-2.1-2.5z', 'stem'], ['M12 3C6.4 3 2.4 6.9 2.4 11c0 1.1.9 2 2 2h15.2c1.1 0 2-.9 2-2C21.6 6.9 17.6 3 12 3z', 'cap']];
const isRead = x => /^MM\d+$/.test(x.record);
/**
 * How much stands behind a sequence that specimens have: a mushroom with the number of specimens. It is filled in, and the line
 * shaded, if one of them has a record the modern view would show: validated and not flagged as a stray, or a GenBank type.
 * `all` has every record of each specimen in the results: "+2" says that these specimens have two more than one each.
 */
function weight(records, what, all) {
  if (!records.length) return { strong: false, chip: '' };
  const kinds = tally([...linked(records).values()].map(own => {
    const why = own.filter(isRead).map(x => whyNot(x.flags, x.marks & VALIDATED));
    return why.includes('') ? 'good' : why.length < own.length ? 'type' : why.includes('unvalidated') ? 'plain' : 'stray';
  })), { good = 0, type = 0, stray = 0, plain = 0 } = Object.fromEntries(kinds), n = good + type + stray + plain;
  const more = [...linked(records).keys()].reduce((sum, key) => sum + (all.get(key)?.length || 1) - 1, 0);
  const says = { good: 'validated', type: n === 1 ? 'a GenBank type' : 'GenBank types', plain: 'not validated', stray: 'flagged as non-target or from the wrong specimen' };
  const text = [n === 1 ? `1 specimen has ${what}. It is ${says[kinds[0][0]]}.` : `${F(n)} specimens have ${what}: ${Object.keys(says).map(k => [k, { good, type, plain, stray }[k]]).filter(x => x[1]).map(([k, c]) => `${F(c)} ${says[k]}`).join(', ')}.`,
    more && `${n === 1 ? 'It has' : 'They have'} ${many(more, 'more linked record')} in these results.`].filter(Boolean).join(' ');
  return { strong: good + type > 0, chip: `<span class="chip" tabindex="0" role="img" aria-label="${text}" data-tip="${text}"><svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true">${MUSHROOM.map(([d, part]) => `<path class="${part}" d="${d}"/>`).join('')}</svg>${F(n)}${more ? `<small>+${F(more)}</small>` : ''}</span>` };
}

/** The classic view of a region's matches, with those that are merged as one line above the rest. */
const unvalidated = records => [...linked(records.filter(isRead)).values()].filter(own => !own.some(x => x.marks & VALIDATED)).length;
/** The names on some specimens, flagged ones too, with how many specimens carry each. */
const namesOn = records => addUp([...linked(records).values()].flatMap(own => [...new Set(own.map(x => x.name).filter(Boolean))].map(name => [name, 1])));
const flagsOn = records => tally(records.flatMap(x => x.flags.split(',')).map(x => x.trim()).filter(Boolean));
const COLUMNS = {
  datamine: [
    { title: 'Sequence', tip: 'DataMine’s ID for one exact sequence. Select an ID in the list for its samples, specimens and bases.' },
    { title: 'Specimens', by: h => linked(h.records).size, tip: 'How many specimens have exactly this sequence. Linked records count once: several reads of one observation, or one collection on both iNaturalist and Mushroom Observer. A number such as +2 is how many more records those specimens have in these results. A filled mushroom on a green line means at least one is validated or a GenBank type.' },
    { title: 'Specimen names', up: true, by: h => namesOn(h.records)[0]?.[0], tip: 'The names on those specimens, most common first, with the number of specimens. They are labels on specimens, not an identification of your sequence.' },
    { title: 'Identity, %', number: true, by: h => alike(h), tip: 'Adjusted identity, worked out as MycoBLAST does: the share of the bases compared that are the same as yours. A longer or shorter run of one base, or of a repeated pair such as ATAT, is not counted, because sequencing often gets those wrong. A gap counts once, however long it is. Unclear bases, such as N or R, are not counted when they could match. MycoBLAST can show another number for the same record, because it compares the whole read and not only ITS1 and ITS2.' },
    { title: 'Differences', number: true, up: true, by: h => h.edits, tip: 'How many differences from yours count for the identity. A sequence with 0 is not always identical: open it to see what is not counted.' },
    { title: 'Bases compared', number: true, by: h => h.span, tip: 'How many places the identity is worked out over. Repeats that differ in length are left out, and a gap is one place. It is lower for sequences that are cut short, so their identity rests on less.' },
    { title: 'Samples', number: true, by: h => Math.max(...(h.parts || [{ h }]).map(x => x.h.samples || 0)), tip: 'How many public samples have exactly this sequence. On a line with an ITS1 and an ITS2, each has its own number, and sorting uses the larger.' },
    { title: 'Not validated', number: true, by: h => unvalidated(h.records), tip: 'How many of the MycoMap specimens are not validated on MycoMap.' },
    { title: 'Flagged', by: h => flagsOn(h.records).reduce((n, x) => n + x[1], 0) || null, tip: 'Flags on the specimen records in MycoMap, with how many have each: low is low quality, non-target is another organism, and wrong is the wrong specimen. Sorted by the number of flags.' },
  ],
  blast: [
    { title: 'Match', up: true, by: m => m.label, tip: 'The record that matched, by its number in that database.' },
    { title: 'Name', up: true, by: m => m.name, tip: 'The name the record carries there. It is not an identification of your sequence.' },
    { title: 'Adjusted, %', number: true, by: m => m.adjusted, tip: 'MycoMap’s adjusted identity: the share of the bases that match, leaving out differences that are likely read errors.' },
    { title: 'BLAST, %', number: true, by: m => m.identity, tip: 'The identity BLAST gives, with every difference in the part that lined up counted.' },
    { title: 'Bases lined up', number: true, by: m => m.to - m.from + 1, tip: 'How many of your bases BLAST lined up with the match. A high identity over few bases says less.' },
    { title: 'Found in', up: true, by: m => m.place, tip: 'Where the specimen or sample was collected, if the record says.' },
    { title: 'Collected', by: m => m.when, tip: 'The year and month it was collected, if the record says.' },
    { title: 'Validated', only: 'mycomap', by: m => ({ validated: 2, 'not assessed': 1, rejected: 0 })[m.validation], tip: 'Whether the sequence is validated on MycoMap, not assessed yet (No), or rejected.' },
    { title: 'Species hypothesis', only: 'unite', up: true, by: m => m.group, tip: 'The UNITE species hypothesis that the record belongs to: a group of similar sequences with its own code.' },
    { title: 'Flagged', up: true, by: m => m.flags, tip: 'Flags on the record in MycoMap, such as low for low quality.' },
  ],
};
const blastColumns = db => COLUMNS.blast.filter(c => !c.only || c.only === db);

function datamineTable(group, rest, p) {
  const all = linked(p.hits.flatMap(h => h.records));
  const about = (records, what) => {
    const names = namesOn(records), flags = flagsOn(records);
    return { ...weight(records, what, all), names: some(names.map(([n, c]) => `${styled(n)}${c > 1 ? ` (${F(c)})` : ''}`), 3, 'name'),
      unvalidated: unvalidated(records) || '–', flags: flags.map(([f, c]) => `${E(f === 'contaminant' ? 'non-target' : f)}${c > 1 ? ` (${F(c)})` : ''}`).join(', ') };
  };
  const one = h => {
    const parts = h.parts || [{ h, p }], tagged = p.region === 'both', x = about(h.records, parts.length > 1 ? 'both of these exact sequences' : 'this exact sequence');
    parts.forEach(y => along(y.h, y.p));
    return { key: `classic:${h.key || `${p.region}:${h.id}`}`, strong: x.strong, held: { inside: (detail, key) => (h.parts ? panelsOf(h) : dataminePanel(h, p, detail, key)) },
      cells: [inLines(parts.map(y => short(y.h.id) + (tagged ? regionTag(y.p) : '') + errorTag(y.h))), x.chip, x.names, pct(alike(h)), h.edits, h.span, inLines(parts.map(y => (y.h.samples ? F(y.h.samples) : '–'))), x.unvalidated, x.flags] };
  };
  const lines = rest.map(one);
  if (group.length) {
    const x = about([...new Map(group.flatMap(h => h.records).map(r => [r.record, r])).values()], 'a sequence merged here');
    lines.unshift({ key: `classic:${p.region}:merged`, strong: x.strong, under: { lines: () => sorted(group, COLUMNS.datamine, 'datamine').slice(0, page).map(one), more: moreMerged(group, p) },
      cells: [mergedName(group, p), x.chip, x.names, range(group.map(alike), pct), range(group.map(h => h.edits)), range(group.map(h => h.span)), mergedSamples(addedUp(group, p)), x.unvalidated, x.flags] });
  }
  const far = p.total > p.hits.length && !['Differences', 'Identity, %'].includes(sorts.datamine.by);
  return `${far ? `<div class="wrap left"><span>Sorted among the closest ${F(p.hits.length)} of ${F(p.total)} matches. Farther ones are not in this list, even if they would sort higher.</span></div>` : ''}${plainTable(COLUMNS.datamine, lines, 'datamine')}`;
}

const liveNote = one => (one.live ? ` ${(saved ? LIVE_THEN : LIVE)[one.live]}` : '');
function datamine(one, r) {
  const length = one.bases.length, { pieces, p, widest, upTo, inside } = piecesOf(r), limit = searched, classic = view === 'classic';
  const withoutOthers = r.othersLeftOut && isITS(p);
  const checked = p.checked || addedUp(inside, p, true)?.checked, bins = Array.from({ length: widest + 1 }, () => 0);
  const taking = [...bins];
  const best = []; // how alike the closest match with each number of differences is
  p.hits.forEach(h => { bins[h.edits]++; best[h.edits] = Math.max(best[h.edits] || 0, alike(h)); });
  const { group, rest } = merged(inside), listed = (classic ? sorted(rest, COLUMNS.datamine, 'datamine') : rest).slice(0, page);
  group.forEach(h => taking[h.edits]++);
  const section = (title, note, list) => list.length ? `<div class="wrap sec"><h3>${title}</h3> <span class="soft">${note}</span></div>${list.map(h => rowOf(h, p, length)).join('')}` : '';
  const exact = listed.filter(h => h.same), fits = listed.filter(h => !h.edits && !h.same), apart = rest.filter(h => h.edits).length;
  // Past the list, the server says what is merged.
  const whole = group.length ? wholeOf(one, r, p) : null;
  if (whole?.counts) taking.forEach((_, i) => { taking[i] = whole.counts[i] || 0; });
  const taken = merge.on ? inside.filter(h => alike(h) >= merge.at) : [], line = whole?.counts ? whole.counts.length - 1 : whole === undefined ? -2 : Math.max(-1, ...taken.map(h => h.edits));
  const bars = widest > 1 && !classic ? chart.draw({ bases: one.bases, region: p.region, difference: limit, hideErrors: hideErrors || r.errorsLeftOut, hideOthers: r.othersLeftOut, bins, best, merged: group.length && whole !== undefined && !whole?.error ? taking : null, upTo, length: p.bases.length, line, at: merge.at, isSaved: !!saved, isWhole: !!whole?.counts, reach: reachOf(p.hits.map(h => h.edits), p.total, widest, !!saved), cutShort: p.total > p.hits.length && [p.hits.length, p.total], leftOut: !!p.lost?.length }) : '';
  const foot = `${moreOf(rest.length)}
<div class="wrap fine"><span>${p.region === 'both' ? 'A line with two sequences is what the same specimens have, and is compared over both. A read from a public sample holds only one region, so samples are counted for each sequence, and one that no listed specimen ties to the other region has a line of its own. ' : ''}${checked ? `Samples are the ${F(checked.samples)} public samples with ${named(p).replace('and', 'or')} reads, from ${F(checked.studies)} studies searched so far. ` : ''}${`Every sequence read twice or more in them is searched${r.errorsLeftOut || withoutOthers ? `, except ${[r.errorsLeftOut && 'likely one-base machine errors', withoutOthers && 'what is likely a plant, an animal or other life that isn’t a fungus'].filter(Boolean).join(' and ')}. Any that a specimen has are listed anyway` : ''}.`}${isITS(p) ? ' So is what MycoMap’s curators set aside, unless it was read only once. It counts as no specimen.' : ''} None is left out as a possible chimera or contaminant. “One sample” means that all its reads are from the same sample. A sequence’s own page shows its checks. ${isITS(p) ? `Specimens counts MycoMap specimens and GenBank types.${liveNote(one)}` : `Primers for ${LOCI.of(p.region)} also pick up animals, plants and protists, so each sequence says whether its closest named reference is a fungus. MycoMap’s specimens are sequenced for ITS, so none are here, and different species often share the same ${LOCI.region(p.region)}.`}${p.hits.some(h => h.likelyError) ? ' “Likely error” means a sequence one base away has at least 200 times as many reads over all samples. Some are real close relatives.' : ''}</span>
${p.total > p.hits.length ? `<span>Only the closest ${F(p.hits.length)} of ${F(p.total)} are listed.</span>` : ''}</div>`;
  return `<div class="wrap tools">${VIEWS()}${r.placed || r.pieces.length > 1 ? `<div class="sw" role="group" aria-label="Region">${pieces.map(x => `<button type="button" data-region="${x.region}" aria-pressed="${x === p}">${x.region === 'both' ? 'ITS1 + ITS2' : LOCI.region(x.region)} <span class="soft">${F(x.total)}</span></button>`).join('')}</div>` : ''}
${r.errorsLeftOut ? saved ? '' : `<button type="button" class="b" data-errors ${one.adding ? 'disabled' : ''}>${one.adding === 'errors' ? 'Searching likely errors…' : 'Search likely errors too'}</button>` : p.hiddenErrors || p.hits.some(h => h.likelyError) ? `<button type="button" class="b" data-errors aria-pressed="${hideErrors}">${hideErrors ? 'Show' : 'Hide'} likely errors</button>` : ''}
${withoutOthers ? saved ? '' : `<button type="button" class="b" data-others ${one.adding ? 'disabled' : ''}>${one.adding === 'others' ? 'Searching plants and animals…' : 'Search plants and animals too'}</button>` : p.hiddenOthers || p.hits.some(isOther) ? `<button type="button" class="b" data-others aria-pressed="${hideOthers}">${hideOthers ? 'Show' : 'Hide'} likely non-fungi</button>` : ''}
${isITS(p) && (onlySpecimens || p.hits.some(h => h.records.some(x => /^MM\d+$/.test(x.record)))) ? `<button type="button" class="b" data-specimens aria-pressed="${onlySpecimens}">Only MycoMap specimens</button>` : ''}
${p.total ? `${classic ? '' : '<span class="key"><i></i>Differs, counted</span><span class="key"><i class="ig"></i>Differs, not counted</span>'}<button type="button" class="lk" id="copy">Copy this list as a table</button>` : ''}${shownBy && !link && maySearch ? `<button type="button" class="lk" data-share title="This saves your sequence and its name.">Get a link to these results</button><span class="soft" id="share-note"></span>` : ''}</div>
${shownBy && link ? `<div class="wrap">${linkTools()}</div>` : ''}
${!p.total && !shownBy ? '' : `<div class="wrap tools slimmer">${p.total ? mergeTools(inside) : ''}</div>`}
${classic ? '' : leftOutPart(p)}
${withoutOthers && p.hits.some(h => h.same && isOther(h)) ? `<div class="wrap left"><span><b>Your sequence is likely not from a fungus.</b> Its close relatives among plants, animals and other life were not searched.</span></div>` : ''}
${p.withoutSpecimens ? `<div class="wrap left"><span>${many(p.withoutSpecimens, 'sequence')} that no MycoMap specimen has ${p.withoutSpecimens === 1 ? 'is' : 'are'} hidden from this list.${bars ? ' The chart still counts them.' : ''}</span></div>` : ''}
${p.hiddenOthers ? `<div class="wrap left"><span>${many(p.hiddenOthers, 'sequence')} of plants, animals or other life hidden from this list, by the named references they are closest to. That is a prediction.${bars ? ' The chart still counts them.' : ''}</span></div>` : ''}
${p.hiddenErrors ? `<div class="wrap left"><span>${many(p.hiddenErrors, 'likely one-base machine error')} hidden from this list. The counts of samples and studies above ${p.region === 'both' ? 'leave them out too' : 'still include them'}.</span></div>` : ''}
${classic && p.total ? `${group.length ? mergedNote(group, p, addedUp(group, p)) : ''}${datamineTable(group, listed, p)}${moreOf(rest.length)}<div class="wrap fine"><span>${group.length ? 'Open the merged line to see each of its matches. ' : ''}Every match, with records that are not validated or are flagged.${group.length ? ' However the list is sorted, the merged line stays on top.' : ''} ${p.region === 'both' ? 'A line with two sequences is what the same specimens have, and is compared over both. A read from a public sample holds only one region, so samples are counted for each sequence. ' : ''}A mushroom shows how many specimen records have exactly what the line lists${group.length ? ', or any of it on the merged line' : ''}. It is filled in, and the line is green, if at least one is validated or a GenBank type.${liveNote(one)}</span></div>` : p.total ? group.length ? `${mergedPart(group, p, length, r.regions, checked, whole)}
<div class="wrap sec other"><h3>Other close matches</h3> <span class="soft">${apart ? `${p.region === 'both' ? many(apart, 'match', 'matches') : many(apart, 'sequence')} below ${merge.at}%, up to ${many(upTo, 'difference')}` : `None listed below ${merge.at}%${whole ? `, because the list holds only the closest ${F(p.hits.length)}` : ''}`}</span></div>
${bars}${listed.length ? `${listHead(length, r.regions, HEADS)}${listed.map(h => rowOf(h, p, length)).join('')}` : ''}${foot}` : `${bars}
${listHead(length, r.regions, HEADS)}
${section(`Identical to your ${r.placed ? named(p) : 'sequence'}`, '', exact)}
${section('No difference counted', p.region === 'both' ? `${many(rest.length - apart - rest.filter(h => h.same).length, 'match', 'matches')} not the same as yours base for base, or of one region only` : `${many(rest.length - apart - rest.filter(h => h.same).length, 'sequence')} not the same as yours base for base`, fits)}
${section('Close matches', `${p.region === 'both' ? many(apart, 'match', 'matches') : many(apart, 'sequence')}, up to ${many(upTo, 'difference')}`, listed.filter(h => h.edits))}
${foot}`
    : p.lost?.length ? `<div class="wrap idle"><p><b>No ${named(p).replace('and', 'or')} match from a public sample or a validated specimen.</b> Everything this close was left out.</p></div>`
    : `<div class="wrap idle"><p><b>No ${named(p).replace('and', 'or')} match ${limit ? `within ${limit * 100}%` : 'is identical'}.</b> ${limit >= .05 ? 'Nothing here is that close.' : maySearch ? 'Try allowing more difference.' : ''} That does not mean the fungus is new: a search covers public samples of the Americas, Oceania and Antarctica, and samples from people elsewhere, and only sequences read at least twice in them.${r.errorsLeftOut ? ' Likely one-base machine errors were left out.' : ''}${withoutOthers ? ' So was what is likely a plant, an animal or other life that isn’t a fungus.' : ''}</p></div>`}${genbankPart(one, p)}${asidePart(one, p)}`;
}

/** The samples that hold any match up to so many differences, each counted once, as the server added them up. */
const foundWithin = (p, edits) => p.within.findLast(x => x.differences <= edits) || { samples: 0, studies: 0, materials: [] };

function summary(one, r) {
  const { p, inside, upTo } = piecesOf(r), same = inside.filter(h => h.same).length, fits = inside.filter(h => !h.edits && !h.same).length, more = inside.length - same - fits;
  const both = p.region === 'both', sum = both ? addedUp(inside, p, true) : foundWithin(p, upTo), found = sum?.error ? undefined : sum, checked = both ? found?.checked : p.checked, records = inside.flatMap(h => h.records);
  const labels = bySpecimen(records.filter(x => x.name), 'name'), n = specimens(records);
  const mine = r.placed ? named(p) : 'sequence', within = upTo ? `Up to ${many(upTo, 'difference')}` : 'No difference counted';
  return {
    text: [same ? `Your ${mine} ${both ? 'are' : 'is'} in the collection, base for base${both ? ', on the same specimen' : ''}.` : `No ${both ? 'specimen in the collection has both your' : 'sequence in the collection is identical to your'} ${mine}.`,
      fits && `${F(fits)} ${same ? 'more ' : ''}${fits === 1 ? 'shows' : 'show'} no difference that counts.`,
      more && `${F(more)} ${more === 1 ? 'has' : 'have'} ${upTo === 1 ? '1 difference' : `${upTo} differences or fewer`}.`].filter(Boolean).join(' '),
    facts: [
      !found ? [sum ? 'The public samples could not be counted' : 'Counting the public samples…', sum ? `${E(sum.error)} <button type="button" class="lk" data-recount>Try again</button>` : ''] : found.samples ? [`Found in ${F(found.samples)} of ${F(checked.samples)} public samples`, `${within}, from ${many(found.studies, 'study', 'studies')}`] : ['Not found in the public samples searched so far', `None of ${F(checked.samples)} samples has a match counted here`],
      ...(found?.materials.length ? [['Sampled from', some(found.materials.map(([k, c]) => `${E(k)} (${F(c)})`), 4, 'kind')]] : []),
      n ? [`${many(n, 'specimen')}`, `Specimen names: ${some(labels.map(([x, c]) => `${styled(x)} (${F(c)})`), 2, 'name') || 'none given'}`] : isITS(p) ? ['No specimen this close', 'Most fungi have no specimen here yet'] : ['No specimens to compare', `MycoMap’s specimens are sequenced for ITS, not ${LOCI.of(p.region)}`],
    ],
    box: [inside.length ? !found ? sum ? 'Not counted' : 'Counting samples…' : found.samples ? `In ${many(found.samples, 'public sample')}` : n || !inside.some(onlyAside) ? `${many(n, 'specimen')}` : 'Set aside on MycoMap' : 'No close match', same ? 'Identical match' : inside.length ? `Nearest is ${pct(100 * (1 - inside[0].edits / inside[0].span))}%` : ''],
    count: inside.length,
  };
}

// ---------------------------------------------------------------- the MycoBLAST tabs

const HIGH = 99.5; // percent, adjusted: MycoBLAST's own guide for a high-fidelity match
const nameOf = db => DATABASES.find(x => x[0] === db)[1];
const OTHER = { A: 'T', C: 'G', G: 'C', T: 'A', U: 'A', R: 'Y', Y: 'R', K: 'M', M: 'K', B: 'V', V: 'B', D: 'H', H: 'D' };
/** The sequence as the map shows it, so that matches line up with its regions: turned around if it was pasted backwards. */
const forward = one => one.result.reversed ? [...one.bases.toUpperCase()].reverse().map(c => OTHER[c] || c).join('') : one.bases;
const pause = ms => new Promise(done => setTimeout(done, ms));

/** Searches one database for one sequence, and draws again when there is something new to show. */
async function blast(one, db) {
  const set = state => {
    (one.blast ||= {})[db] = state;
    if (results[shown] === one) redraw();
  };
  set({ status: 'running', since: Date.now() });
  try {
    for (let wait = 1500; ; wait = Math.min(wait * 1.3, 8000)) {
      const answer = await ask('mycoblast', { database: db, bases: forward(one) });
      if (answer.status === 'done') { answer.result.matches.forEach(m => { m.db = db; }); set({ status: 'done', ...groupsOf(answer.result) }); return; }
      if (answer.status === 'failed') { set({ status: 'failed', code: answer.code, message: answer.message }); return; }
      await pause(wait);
      if (!results.includes(one)) return; // another search has taken its place
    }
  } catch (e) { set({ status: e.code === 'not_set_up' ? 'off' : 'failed', message: e.message }); }
}

const identityOf = m => m.adjusted ?? m.identity;
/** Closest first: by adjusted identity, then BLAST's own, then by how much of the pasted sequence is lined up. */
const closer = (a, b) => identityOf(b) - identityOf(a) || b.identity - a.identity || (b.to - b.from) - (a.to - a.from);
/** Whether a name says which species it is: not "Cortinarius sp.", a family or "uncultured fungus". */
const specific = name => /\s/.test(name) && !/\ssp\.?$/.test(name) && !/^uncultured/i.test(name);
/** One entry for each name, closest first; among equals, the ones with more validated matches, a species name, then more matches. */
function groupsOf({ matches, address, complete }) {
  for (const m of matches) {
    let at = m.from;
    m.marks = []; m.ops = '';
    [...m.query].forEach((a, i) => {
      const b = m.match[i], counted = m.score ? m.score[i] === ' ' : /[ACGTU-]/.test(a) && /[ACGTU-]/.test(b);
      m.ops += a === b ? '=' : !counted ? '~' : a === '-' ? '-' : b === '-' ? '+' : 'X';
      if (a !== b) m.marks.push([a === '-' ? at - 1 : at, counted ? 0 : 1]);
      if (a !== '-') at++;
    });
  }
  return { matches, modern: listOf(matches), address, complete };
}

/** Matches gathered by name, closest name first. */
function byName(matches) {
  const names = new Map();
  for (const m of matches) {
    const key = (m.name || '').toLowerCase();
    names.set(key, [...(names.get(key) || []), m]);
  }
  return [...names.values()].map(rows => {
    rows.sort(closer);
    return { name: rows[0].name || '', rows, best: identityOf(rows[0]), validated: rows.filter(m => m.validation === 'validated').length };
  }).sort((a, b) => b.best - a.best || b.validated - a.validated || specific(b.name) - specific(a.name) || !a.name - !b.name || b.rows.length - a.rows.length);
}

/** What the modern view keeps of a database's matches. The rule is for MycoMap's own records, and is the same as on mycomap.org. A match whose record could not be read stays. */
function listOf(all) {
  const out = { unvalidated: 0, nontarget: 0, wrong: 0 };
  const matches = all.filter(m => {
    const why = m.db === 'mycomap' ? whyNot(m.flags, !m.validation || m.validation === 'validated') : '';
    if (why) out[why]++;
    return !why;
  });
  return { groups: byName(matches), out, count: unitsOf(matches).length };
}

const barOf = (m, height) => ({ from: m.from, to: m.to, marks: m.marks, close: identityOf(m) >= HIGH, height });
const VALIDATION = { validated: ['Yes', 'validated', 'v'], rejected: ['Rejected', '', ''], 'not assessed': ['–', 'validated'] };

function blastPanel(m, length) {
  const from = observationLink(m.observation), covered = m.to - m.from + 1;
  return `<div class="panel"><div class="wrap"><h3>${E(m.label)}</h3><p class="ref">${[m.title !== m.label && E(m.title), m.flags && `Flagged on MycoMap: ${E(m.flags)}`].filter(Boolean).join('<br>')}</p>
<div class="links">${m.url ? `<a class="b" href="${E(m.url)}" target="_blank" rel="noopener">Open ${E(m.group || m.label)}</a>` : ''}${from}</div>
${lineUp(m.query, m.match, m.ops, m.from, m.match_from, m.match_from > m.match_to)}<div class="legend"><span><i></i>Changed base</span><span><i class="g"></i>Extra or missing base</span><span><i class="u"></i>Not counted in the adjusted identity</span>${covered < length ? `<span>Lined up over ${F(covered)} of your ${F(length)} bases</span>` : ''}</div></div></div>`;
}

/** A sequence of MycoMap's own. The modern view names it by its observation, never by its MM number. */
const isOwn = m => /^MM\d+$/.test(m.label || '');
/** The matches as the modern view lists them. In the MycoMap tab the sequences of one observation make one line, the closest first. Elsewhere each match has its own. */
function unitsOf(rows) {
  const units = new Map();
  rows.forEach((m, i) => { const key = m.db === 'mycomap' && m.observation || i; units.set(key, [...(units.get(key) || []), m]); });
  return [...units.values()];
}
function unitPanel(unit, length) {
  const part = (m, i) => {
    const covered = m.to - m.from + 1;
    return `<section>${unit.length > 1 ? `<h3>Sequence ${i + 1} of ${unit.length}</h3><p class="ref">${m.adjusted === null ? '' : `${pct(m.adjusted)}% adjusted, `}${pct(m.identity)}% BLAST</p>` : ''}${m.flags ? `<p class="ref">Flagged on MycoMap: ${E(m.flags)}</p>` : ''}
${m.url ? `<div class="links"><a class="b" href="${E(m.url)}" target="_blank" rel="noopener">Open the sequence on MycoMap</a></div>` : ''}${lineUp(m.query, m.match, m.ops, m.from, m.match_from, m.match_from > m.match_to)}${covered < length ? `<p class="soft">Lined up over ${F(covered)} of your ${F(length)} bases</p>` : ''}</section>`;
  };
  return `<div class="panel"><div class="wrap units">${unit.map(part).join('')}<div class="legend"><span><i></i>Changed base</span><span><i class="g"></i>Extra or missing base</span><span><i class="u"></i>Not counted in the adjusted identity</span></div></div></div>`;
}

function blastRow(unit, key, length, kid) {
  const [m] = unit, own = isOwn(m), number = own && (observationLink(m.observation) || 'No observation number'), name = styled(m.name || ''), type = m.type ? '<span class="tag">Type</span>' : '';
  const judged = unit.find(x => x.validation === 'validated') || m;
  return line(key, {
    kind: kid ? own ? 'kid numbered' : 'kid' : '', name: own ? E(kid ? numberOf(m.observation) || 'this sequence' : m.name || 'this match') : kid ? E(m.label) : name + type,
    ...(own && { title: `<span class="t cut">${kid ? number : name + type}</span>` }),
    note: [!kid && (own ? number : E(m.label)), m.group && E(m.group), kid && m.type && 'Type', unit.some(x => x.flags) && 'Flagged', m.by && E(m.by), unit.length > 1 && many(unit.length, 'sequence')].filter(Boolean).join(' · ') || '&nbsp;',
    bar: bar([barOf(m, 16)], length), identity: [m.adjusted === null ? '–' : pct(m.adjusted), pct(m.identity)], squares: [[squareOf(...placeParts(m.place)), 1]], where: [m.place || 'No place recorded'],
    first: [E((m.when || '').slice(0, 7)) || '–', 'collected'], second: VALIDATION[judged.validation] || ['–', 'validated'], held: { inside: () => (own ? unitPanel(unit, length) : blastPanel(m, length)) },
  });
}

/** `matches` are pairs of a match and its place in the answer, which its line keeps however the table is sorted. */
const blastTable = (matches, db, length) => plainTable(blastColumns(db), matches.map(([m, i]) => ({
  key: `classic:${db}:${i}`, held: { inside: () => blastPanel(m, length) }, cells: [E(m.label), styled(m.name || '') + (m.type ? '<span class="tag">Type</span>' : ''), m.adjusted === null ? '–' : pct(m.adjusted), pct(m.identity),
    `${F(m.to - m.from + 1)} of ${F(length)}`, E(m.place || ''), E((m.when || '').slice(0, 7)), ...(db === 'mycomap' ? [{ validated: 'Yes', rejected: 'Rejected', 'not assessed': 'No' }[m.validation] || ''] : db === 'unite' ? [E(m.group || '')] : []), E(m.flags || '')],
})), 'blast');

function blastGroup(g, key, length) {
  const units = unitsOf(g.rows), firsts = units.map(u => u[0]), [best] = g.rows;
  if (units.length === 1) return blastRow(units[0], key, length, false);
  const where = tally(firsts.map(m => m.place).filter(Boolean)), years = firsts.map(m => (m.when || '').slice(0, 4)).filter(Boolean).sort();
  const judged = g.rows.some(m => m.validation), validated = units.filter(u => u.some(m => m.validation === 'validated')).length;
  return line(key, {
    name: styled(g.name) + (g.rows.some(m => m.type) ? '<span class="tag">Type</span>' : ''), note: best.db === 'mycomap' ? many(units.length, 'observation') : many(units.length, 'match', 'matches'),
    bar: bar([barOf(best, 16)], length), identity: [best.adjusted === null ? '–' : pct(best.adjusted), pct(best.identity)], squares: firsts.map(m => [squareOf(...placeParts(m.place)), 1]),
    where: where.length ? [`${where[0][0].replace(/, (US|CA)$/, '')} ${F(where[0][1])}`, where.length > 1 && `and ${many(where.length - 1, 'more place')}`].filter(Boolean) : ['No place recorded'],
    first: [years.length ? years[0] === years.at(-1) ? years[0] : `${years[0]}–${years.at(-1)}` : '–', 'collected'], second: [judged ? F(validated) : '–', 'validated', validated ? 'v' : ''],
    held: { inside: () => units.map((u, i) => blastRow(u, `${key}:${i}`, length, true)).join('') },
  });
}

function mycoblast(db, one, r) {
  const name = nameOf(db), state = one.blast?.[db], length = one.bases.length;
  const idle = (text, buttons = '') => `<div class="wrap idle"><p>${text}</p><div class="links">${buttons}</div></div>`;
  if (!state) return idle(`<b>${name} has not been searched for this sequence.</b> ${ABOUT_DATABASE[db]}`, `<button type="button" class="go" data-blast="${db}">Search ${name}</button>`);
  if (state.status === 'running') return idle(`<b>Searching ${name}…</b> ${db === 'genbank' ? 'NCBI usually takes a few minutes.' : db === 'mycomap' ? 'This usually takes a few seconds.' : 'This usually takes under a minute.'} You can look at the other tabs while it runs.`);
  if (state.status === 'failed') return idle(`<b>${name} was not searched.</b> ${E(state.message)}`,
    `${state.code === 'not_linked' ? '<a class="b" href="https://mycomap.org/profile?tab=settings" target="_blank" rel="noopener">Open your MycoMap.org profile</a>' : ''}<button type="button" class="b" data-blast="${db}">Try again</button>`);
  if (state.status === 'off') return idle(`<b>MycoBLAST is not switched on here yet.</b> ${ABOUT_DATABASE[db]} Until then, copy your sequence and paste it in on mycomap.org.`,
    '<button type="button" class="b" id="bases-out">Copy the sequence</button><a class="b" href="https://mycomap.org/mycoblast" target="_blank" rel="noopener">Open MycoBLAST</a>');
  if (!state.matches.length) return idle(`<b>No match in ${name}.</b> ${ABOUT_DATABASE[db]}`);
  const list = state.modern, about = `<div class="wrap fine"><span>${ABOUT_DATABASE[db]} Up to 100 matches are listed, under the names they carry there. Adjusted identity is MycoMap’s: it leaves out differences that are likely read errors.</span>
${state.complete ? '' : '<span>Some names, places or adjusted identities could not be read this time.</span>'}</div>`;
  const link = `<a class="lk" href="${E(state.address)}" target="_blank" rel="noopener">See this search on mycomap.org</a>`;
  if (view === 'classic') {
    const tools = `<div class="wrap tools">${VIEWS()}${link}</div>`, status = theirs.status(state, db, name);
    framed = [state, db];
    if (status === 'waiting') return `${tools}${idle(`<b>Opening the table from MycoMap.org…</b> This usually takes a few seconds.`)}`;
    if (status === 'shown') return `${tools}<div class="wrap fine"><span>${ABOUT_DATABASE[db]} This is MycoMap.org’s own table.</span></div>`;
    return `${tools}${blastTable(sorted(state.matches.map((m, i) => ({ ...m, i })), blastColumns(db), 'blast').slice(0, page).map(m => [m, m.i]), db, length)}${moreOf(state.matches.length, 'match')}${about}`;
  }
  const listed = list.groups.slice(0, page).map((g, i) => [g, `${db}:${i}`]);
  const section = (title, list) => list.length ? `<div class="wrap sec"><h3>${title}</h3></div>${list.map(([g, key]) => blastGroup(g, key, length)).join('')}` : '';
  const tools = `<div class="wrap tools">${VIEWS()}<span class="key"><i></i>Differs, counted</span><span class="key"><i class="ig"></i>Differs, not counted</span>${link}</div>${leftOut('match', 'matches', list.out)}`;
  if (!list.count) return `${tools}${idle(`<b>No validated match in ${name}.</b> Everything it found was left out.`)}`;
  return `${tools}
${listHead(length, r.regions, ['Name', 'Adjusted, %', 'BLAST, %', 'Collected', 'Validated'])}
${section(`${HIGH}% or closer`, listed.filter(([g]) => g.best >= HIGH))}
${section(`Under ${HIGH}%`, listed.filter(([g]) => g.best < HIGH))}
${moreOf(list.groups.length, 'name')}
${about}`;
}

/** What a database's box says before and after it is searched. */
function blastBox(state, db) {
  if (!state) return [null, 'Not searched', 'Select to search'];
  if (state.status !== 'done') return [null, ...{ running: ['Searching…', ''], failed: ['Not searched', 'Select to see why'], off: ['Not switched on yet', ''] }[state.status]];
  const { groups: [top], count } = state.modern;
  if (view === 'classic' && state.matches.length) {
    const [first] = byName(state.matches);
    return [F(theirs.matches(state, db) ?? state.matches.length), styled(first.name), `Closest is ${pct(first.best)}%`];
  }
  return top ? [F(count), styled(top.name), `Closest is ${pct(top.best)}%`] : state.matches.length ? ['0', 'No validated match', `${F(state.matches.length)} left out`] : ['0', 'No match', ''];
}

// ---------------------------------------------------------------- the page

/** MycoMap.org's own tables, in theirs.js, and the search and database whose table the page being drawn wants. */
const theirs = shownBy || cited || reader ? { show() {} } : theirTables({ after: $('out'), redraw: () => redraw() });
let framed = null;
/** The Tree tab, in tree.js. `isShown` tells whether a sequence is on the page, or with `listed` at least still among the pasted ones. */
const tree = shownBy || cited || reader ? { before() {}, start() {}, after() {}, act() {} } : treeTab({ ask, E, F, many, styled, short, bases: one => forward(one), redraw: () => redraw(), isShown: (one, listed) => (listed ? results.includes(one) : results[shown] === one) });

function draw() {
  const one = results[shown], r = one?.result;
  if (!one) return;
  rows = new Map();
  const down = $('out').querySelector('.all')?.scrollTop || 0;
  tree.before($('out'));
  tree.start(one, tab === 'tree');
  framed = null;
  const tall = $('out').querySelector('.sum')?.offsetHeight;
  write(one, r);
  const adding = tall && $('out').querySelector('.sum:has(.adding)');
  if (adding) adding.style.minHeight = `${tall}px`; // so that the page doesn't shrink and grow again while the totals are added up
  followLink();
  theirs.show(...(framed || []));
  tree.after($('out'));
  if (down) $('out').querySelector('.all').scrollTop = down;
  if (!shownBy) return;
  // How far to look stands beside the merging here. It is the same box all along, and keeps the keyboard.
  $('out').querySelector('.slimmer')?.prepend(limitBox.parentElement);
  if (limitUsed && limitBox.isConnected) { limitBox.focus({ preventScroll: true }); limitUsed = false; }
  tellSize(true);
}
let limitUsed = false;
/** What the DataMine box says of a result, as plain text for the site that shows this page. */
function tellShown({ count, box }) {
  const [answer, note] = box.map(html => new DOMParser().parseFromString(html || '', 'text/html').body.textContent.trim());
  tell({ type: 'shown', matches: count, answer, note });
}
function write(one, r) {
  const picker = results.length > 1 ? `<label>Result for <select class="b" id="which">${results.map((s, i) =>
    `<option value="${i}"${i === shown ? ' selected' : ''}>${E(s.name)}${s.result ? s.result.error ? ' (not searched)' : `: ${many(Math.max(0, ...s.result.pieces.map(p => seen(p).total)), 'match', 'matches')}` : ''}</option>`).join('')}</select></label>` : '';
  // The site has a dark band here, with the databases as tabs along its foot. Inside MycoBLAST, mycomap.org draws the band around these results.
  const top = text => `${batch()}<div class="wrap" id="one"><div class="${shownBy ? '' : 'band'}"><div class="top"><div>${shownBy ? '' : `<h2>${E(one.name)}</h2>`}${text}${fromNote()}${shownBy ? '' : picker}</div>${shownBy ? picker : ''}`;
  if (!r) { $('out').innerHTML = `${top('<p>Searching…</p>')}</div></div></div>`; return; }
  if (r.error && r.code !== 'sign_in') tell({ type: 'failed', message: r.error });
  if (r.error) { $('out').innerHTML = `${top('')}</div><p class="warn">${E(r.error)}</p></div></div>`; return; }
  // Without an ITS region DataMine has nothing to compare, and MycoBLAST still does.
  const none = !r.pieces.length, s = none ? { text: '', facts: [], count: 0, box: [loci ? 'No region found' : 'No ITS region', ''] } : summary(one, r);
  const box = (key, name, count, answer, note) => `<button type="button" class="db" data-tab="${key}" aria-pressed="${tab === key}"><span class="h"><span>${name}</span><span>${count ?? ''}</span></span><span class="a cut">${answer}</span><span class="soft cut">${note || '&nbsp;'}</span></button>`;
  const group = (label, boxes) => `<div role="group" aria-label="${label}"><span>${label}</span><div>${boxes}</div></div>`;
  tellShown(s);
  const facts = none ? '' : `<div class="evidence">${s.facts.map(([head, note]) => `<div><b>${head}</b><span class="soft">${note}</span></div>`).join('')}</div>`;
  const pasted = none ? `<p class="warn">${loci ? 'No region of ITS, 18S or 28S that DataMine compares was found in this sequence, or it is shorter than 40 bases,' : 'No ITS1 or ITS2 of 40 bases or more was found in this sequence,'} so DataMine can’t compare it. MycoBLAST still can.</p>` : r.placed ? '' : `<p class="${r.status === 'joined' ? 'warn' : 'soft'}">${r.status === 'joined' ? 'This looks like two ITS copies joined together.' : 'No clear boundary of a region was found, which is normal for a trimmed read.'} All ${many(one.bases.length, 'base')} were compared with ${loci ? 'every region' : 'both regions'}, on both strands.</p>`;
  const tabs = () => `<div class="dbs">${group('DataMine', box('datamine', none || isITS(piecesOf(r).p) ? 'All fungal sequences' : 'All sequences', F(s.count), s.box[0], s.box[1]))}
${group('Built by Dikarya', box('tree', 'Tree', ...tree.box(one)))}
${group('MycoBLAST', DATABASES.map(([key, name]) => box(key, name, ...blastBox(one.blast?.[key], key))).join(''))}</div>`;
  const across = $('out').querySelector('.dbs')?.scrollLeft || 0;
  $('out').innerHTML = `${shownBy ? `${top('')}</div>${pasted}${facts}` : `${top(`<p>${s.text}</p>`)}${facts}</div>${pasted}${linkTools()}${cited || reader ? '' : tabs()}`}</div></div>
<section aria-label="Matches">${tab === 'tree' ? `${stored ? '<div class="wrap left"><span>The tree is not part of the kept results. It is built from today’s data.</span></div>' : ''}${tree.panel(one)}` : tab !== 'datamine' ? mycoblast(tab, one, r) : none ? '' : datamine(one, r)}</section>`;
  if (!shownBy && !cited && !reader) keepInSight($('out').querySelector('.dbs'), across);
}

/** The row of tabs swipes on a narrow screen: it stays where it was, unless the chosen tab would then be cut off. */
function keepInSight(row, across) {
  const on = row.querySelector('[aria-pressed=true]').getBoundingClientRect(), all = row.getBoundingClientRect();
  const from = on.left - all.left, to = on.right - all.left; // before any scrolling, because the row was just drawn
  row.scrollLeft = from - 16 < across ? from - 16 : to + 16 > across + all.width ? to + 16 - all.width : across;
}

/** One region of one pasted sequence in a line: its closest match, how far its matches reach, and the closest name on a specimen. */
function inShort(p) {
  const found = foundWithin(p, Infinity), named = p.hits.find(h => bySpecimen(h.records.filter(x => x.name), 'name').length);
  return { region: p.region, total: p.total, hidden: !p.total && !!p.lost?.length, closest: p.hits[0], samples: found.samples, studies: found.studies, named, name: named && bySpecimen(named.records.filter(x => x.name), 'name')[0][0] };
}
const likeness = h => pct(100 * (1 - h.edits / h.span));
/** A pasted sequence's regions in short, as the chosen view shows them. */
const shorts = x => (x.result?.pieces || []).map(seen).map(p => p.short ||= inShort(p));
/** Why a region shows no match, so that a list emptied by the modern view isn't read as nothing found. */
const nothing = p => p.hidden ? `Only ${LOCI.region(p.region)} matches the modern view leaves out` : `No ${LOCI.region(p.region)} match within ${searched * 100}%`;
/** Every pasted sequence in one table, when there are several. Each shows the region with the closest match. */
function batch() {
  if (results.length < 2) return '';
  const waiting = results.filter(x => !x.result).length;
  const lines = results.map((x, i) => {
    const r = x.result, all = shorts(x), [best] = [...all].sort((a, b) => !a.closest - !b.closest || (a.closest && b.closest ? a.closest.edits / a.closest.span - b.closest.edits / b.closest.span : 0) || b.total - a.total);
    const cells = !r ? '<td colspan="6" class="soft">Waiting…</td>' : r.error ? `<td colspan="6">${E(r.error)}</td>` : !best ? `<td colspan="6">${loci ? 'No region found' : 'No ITS region found'}</td>` : !best.closest ? `<td colspan="6">${r.placed || best.hidden ? nothing(best) : `No match within ${searched * 100}%`}</td>`
      : `<td data-l="Region">${LOCI.region(best.region)}</td><td class="n" data-l="Closest, %">${likeness(best.closest)}</td><td class="n" data-l="Matches">${F(best.total)}</td><td class="n" data-l="Samples">${F(best.samples)}</td><td class="n" data-l="Studies">${F(best.studies)}</td><td data-l="Closest specimen name">${best.named ? `${styled(best.name)} <span class="soft">${likeness(best.named)}%</span>` : 'None'}</td>`;
    return `<tr data-which="${i}"${i === shown ? ' class="on"' : ''}><td><button type="button" class="lk" data-pasted="${i}" aria-pressed="${i === shown}">${E(x.name)}</button></td>${cells}</tr>`;
  });
  return `<div class="wrap batch"><h2>${many(results.length, 'sequence')}</h2><div class="all" tabindex="0" role="region" aria-label="All pasted sequences"><table class="stack"><thead><tr><th>Yours</th><th>Region</th><th class="n">Closest, %</th><th class="n">Matches</th><th class="n">Samples</th><th class="n">Studies</th><th>Closest specimen name</th></tr></thead><tbody>${lines.join('')}</tbody></table></div>
<div class="links"><button type="button" class="b" data-file="table"${waiting ? ' disabled' : ''}>Download this table (CSV)</button><button type="button" class="b" data-file="matches"${waiting ? ' disabled' : ''}>Download every match (CSV)</button><span class="soft" style="align-self:center">${waiting ? 'The files are ready when all are searched.' : 'The table shows the region with the closest match. The files hold every region. Select a sequence for its details.'}${view === 'modern' ? ' MycoMap records that are not validated, are non-targets or come from the wrong specimen are left out of both.' : ''}</span></div></div>`;
}
/** One cell of a CSV file. A leading = + @ or - could run as a formula in a spreadsheet, so it gets an apostrophe. */
const cell = v => { let t = String(v ?? ''); if (/^[=+@-]/.test(t)) t = `'${t}`; return /[",\n]/.test(t) ? `"${t.replaceAll('"', '""')}"` : t; };
function save(kind) {
  const of = {
    table: x => !x.result.pieces?.length ? [{ Note: x.result.error || (loci ? 'No region found' : 'No ITS region found') }] : shorts(x).map(p => ({ Region: p.region, Matches: p.total, 'Closest sequence ID': p.closest?.id, 'Closest, %': p.closest && likeness(p.closest), Differences: p.closest?.edits,
      Samples: p.samples, Studies: p.studies, 'Closest specimen name': p.name, 'That specimen, %': p.named && likeness(p.named), Note: p.closest ? '' : nothing(p) })),
    matches: x => (x.result.pieces || []).map(seen).flatMap(p => p.hits.map(h => ({ Region: p.region, 'Sequence ID': h.id, 'Identity, %': likeness(h), Differences: h.edits, 'Bases compared': h.span, Samples: h.samples, Studies: h.studies, 'Likely machine error': yesNo(h.likelyError), ...(h.group ? { 'Likely group': h.group } : isITS(p) ? {} : { 'Likely fungal': h.fungal || '' }),
      Specimens: specimens(h.records), 'Specimen names': bySpecimen(h.records.filter(r => r.name), 'name').map(([n, c]) => `${n} (${c})`).join('; '), Records: h.records.map(r => r.record).join(' '), 'Set aside on MycoMap': asideIds(h), Bases: h.bases }))),
  }[kind];
  const lines = results.flatMap(x => of(x).map(row => ({ 'Your sequence': x.name, 'Your bases': x.bases.length, ...row }))), columns = [...new Set(lines.flatMap(Object.keys))];
  const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(new Blob([[columns, ...lines.map(l => columns.map(c => l[c]))].map(l => l.map(cell).join()).join('\n')], { type: 'text/csv' })), download: `datamine-search-${kind}-${view}.csv` });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

const asideIds = h => (h.aside?.records || []).map(r => r.id).join(' ');
const yesNo = v => v === true ? 'yes' : v === false ? 'no' : '';
const table = () => {
  const r = results[shown]?.result;
  if (!r?.pieces?.length) return [];
  const { inside: found } = piecesOf(r), { group } = merged(found), inside = view === 'classic' ? sorted(found, COLUMNS.datamine, 'datamine') : found;
  const about = h => ({ 'Specimen names': bySpecimen(h.records, 'name').map(([n, c]) => `${n || 'no name'} (${c})`).join('; '), Records: h.records.map(x => x.record).join(' ') });
  const each = (h, name, of) => Object.fromEntries(['ITS1', 'ITS2'].map(x => [`${x} ${name}`, h.parts.find(y => y.p.region === x)]).map(([k, x]) => [k, x ? of(x.h) : '']));
  if (region === 'both') return inside.map(h => ({ ...each(h, 'sequence ID', x => x.id), ...(group.length ? { Merged: yesNo(group.includes(h)) } : {}), 'Identity, %': likeness(h), Differences: h.edits, 'Bases compared': h.span,
    ...each(h, 'samples', x => x.samples), ...each(h, 'studies', x => x.studies), ...each(h, 'likely machine error', x => yesNo(x.likelyError)), ...(h.parts.some(y => y.h.group) ? each(h, 'likely group', x => x.group) : {}), ...about(h), ...each(h, 'set aside on MycoMap', asideIds), ...each(h, 'bases', x => x.bases) }));
  return inside.map(h => ({ 'Sequence ID': h.id, ...(group.length ? { Merged: yesNo(group.includes(h)) } : {}), 'Identity, %': likeness(h), Differences: h.edits, 'Bases compared': h.span, Region: region, Samples: h.samples, Studies: h.studies, 'Likely machine error': yesNo(h.likelyError), ...(h.group ? { 'Likely group': h.group } : {}),
    'Specimen names': bySpecimen(h.records, 'name').map(([n, c]) => `${n || 'no name'} (${c})`).join('; '), Records: h.records.map(x => x.record).join(' '), 'Set aside on MycoMap': asideIds(h), Bases: h.bases }));
};
async function copy(button, text, done) {
  try { await navigator.clipboard.writeText(text); button.textContent = done; } catch { button.textContent = 'Copying was blocked by the browser'; }
}
/** Draws again and puts the keyboard back where it was, or where `selector` says. */
function redraw(selector) {
  const on = $('out').contains(document.activeElement) ? document.activeElement : null, [name] = on ? on.getAttributeNames().filter(x => x.startsWith('data-')) : [];
  const back = selector || (name ? `[${name}="${CSS.escape(on.getAttribute(name))}"]` : on?.id && `#${on.id}`);
  // The merged result above the chart changes height, also later, when its totals arrive. The bar that was chosen stays where it is on the screen.
  const top = on?.closest('.bins') && on.getBoundingClientRect().top;
  draw();
  const now = back && $('out').querySelector(back);
  now?.focus({ preventScroll: true });
  if (now && typeof top === 'number') scrollBy({ top: now.getBoundingClientRect().top - top, behavior: 'instant' });
}

$('out').addEventListener('click', e => {
  // A click anywhere on a line opens it, apart from its links and from text that was just selected.
  const b = e.target.closest('button'), row = b ? b.dataset.row : e.target.closest('a') || String(getSelection()) ? undefined : e.target.closest('.r')?.querySelector('[data-row]')?.dataset.row;
  const pasted = b ? b.dataset.pasted : e.target.closest('[data-which]')?.dataset.which;
  if (pasted !== undefined) { choose(Number(pasted)); redraw(`[data-pasted="${pasted}"]`); $('one').scrollIntoView(); }
  if (row !== undefined) { if (!open.delete(row)) open.set(row, ''); redraw(`[data-row="${CSS.escape(row)}"]`); }
  if (!b) return;
  const { detail, of, tab: next, region: spacer, mergeTo, at, blast: again, view: look } = b.dataset;
  if (detail) { open.set(of, detail); redraw(`[data-of="${CSS.escape(of)}"][data-detail="${detail}"]`); }
  if (next) {
    const one = results[shown];
    if (tab !== next) page = PAGE;
    tab = next;
    if (!['datamine', 'tree'].includes(next) && !one.blast?.[next]) blast(one, next); // a database is searched when its tab is chosen, and only then
    redraw(`[data-tab="${next}"]`);
  }
  if (look) {
    view = look; cut = null; page = PAGE; open = new Map();
    redraw(`[data-view="${view}"]`);
  }
  if ('lost' in b.dataset) { showLost = !showLost; redraw('[data-lost]'); }
  if ('share' in b.dataset) makeLink(b);
  if ('copyLink' in b.dataset) copyLink(b);
  if ('copyVersion' in b.dataset) copy(b, citationOf(link.versions.find(v => v.number === link.version)), 'Copied');
  if ('keep' in b.dataset) keepResultsOf(link);
  if ('searchAgain' in b.dataset) { const left = asLeft(); $('bases').value = left.text; limitBox.value = String(searched); search({ ...left, link: { ...left.link, version: null, toKeep: true } }); }
  if ('cite' in b.dataset) cite(results[shown]);
  if ('copyCite' in b.dataset) { $('citation').select(); copy(b, $('citation').value, 'Copied'); }
  if ('anew' in b.dataset) { try { sessionStorage.setItem('datamine-search', `>Cited sequence\n${saved.sequence}`); } catch { /* storage is blocked, so the box is empty there */ } location.assign('/search'); }
  if (b.dataset.sort) { sortBy(b.dataset.whichTable, b.dataset.sort); redraw(`[data-sort="${b.dataset.sort}"]`); }
  if (b.dataset.turn) { const which = b.dataset.turn; sortBy(which, sorts[which].by); redraw(`[data-turn="${which}"]`); }
  if ('errors' in b.dataset && results[shown].result.errorsLeftOut) withMore(results[shown], 'errors');
  else if ('errors' in b.dataset) { hideErrors = !hideErrors; page = PAGE; redraw('[data-errors]'); }
  if ('others' in b.dataset && results[shown].result.othersLeftOut) withMore(results[shown], 'others');
  else if ('others' in b.dataset) { hideOthers = !hideOthers; page = PAGE; redraw('[data-others]'); }
  if ('specimens' in b.dataset) { onlySpecimens = !onlySpecimens; page = PAGE; redraw('[data-specimens]'); }
  if ('genbank' in b.dataset) toggleGenBank(results[shown]);
  if ('aside' in b.dataset) searchAside(results[shown]);
  if (again) { blast(results[shown], again); redraw(`[data-tab="${again}"]`); }
  if (spacer) { region = spacer; cut = null; page = PAGE; redraw(`[data-region="${spacer}"]`); }
  if (mergeTo) {
    // The list is not cut short any more, as a link from before could still do.
    merge = { on: true, at: Number(at) }; cut = null; page = PAGE;
    b.focus({ preventScroll: true }); // Safari doesn't focus a button that is clicked, and redraw keeps the one in focus in its place
    redraw();
  }
  if (b.dataset.samples) { listedSamples.delete(b.dataset.samples.split(':').slice(-2).join(':')); redraw(`[data-of="${CSS.escape(b.dataset.samples)}"][data-detail="samples"]`); }
  tree.act(results[shown], b);
  if (b.dataset.file) save(b.dataset.file);
  if ('more' in b.dataset) { page += PAGE; draw(); }
  if ('recount' in b.dataset) { for (const known of [sums, wholes]) for (const [what, sum] of known) if (sum?.error) known.delete(what); finds.retry(); chart.retry(); redraw(); }
  if ('finds' in b.dataset) {
    const one = results[shown], { p, inside } = piecesOf(one.result), { group } = merged(inside), { ids, records, name } = allMerged(group, p, wholeOf(one, one.result, p));
    finds.openMap(`Where the ${name.replace(' merged', '')} ${merge.at}% or closer to your ${named(p)} were found`, ids, records);
  }
  if (b.id === 'copy') { const all = table(); copy(b, [Object.keys(all[0]), ...all.map(Object.values)].map(x => x.join('\t')).join('\n'), `Copied ${many(all.length, 'row')}`); }
  if (b.id === 'bases-out') copy(b, results[shown].bases, 'Copied');
});
// What a mushroom or a column stands for, beside it while the mouse or the keyboard is on it. Outside the table, which would cut it off.
const tip = Object.assign(document.createElement('div'), { className: 'tip', hidden: true });
document.body.append(tip);
let inSight = null;
const hideTip = () => { tip.hidden = true; inSight?.disconnect(); };
for (const kind of ['mouseover', 'focusin']) $('out').addEventListener(kind, e => {
  const on = e.target.closest('[data-tip]');
  if (!on) return hideTip();
  tip.hidden = false;
  tip.textContent = on.dataset.tip;
  placeTip(on, innerHeight);
  if (!shownBy) return;
  // Inside another site this page is as high as all it holds. Only an observer knows what of it is in the reader's window, and just after
  // a scroll its first answer can be out of date. So it watches the explanation itself until that is hidden or has moved above.
  inSight?.disconnect();
  inSight = new IntersectionObserver(([seen], observer) => {
    if (seen.intersectionRatio > .99) return;
    observer.disconnect();
    if (!tip.hidden) placeTip(on, 0);
  }, { threshold: .99 });
  inSight.observe(tip);
});
/** Under what it explains, or above it when that would end below `bottom`. */
function placeTip(on, bottom) {
  const at = on.getBoundingClientRect(), below = at.bottom + 6 + tip.offsetHeight < bottom;
  tip.style.left = `${Math.max(8, Math.min(at.left, innerWidth - tip.offsetWidth - 8))}px`;
  tip.style.top = `${below ? at.bottom + 6 : at.top - 6 - tip.offsetHeight}px`;
}
$('out').addEventListener('mouseleave', hideTip);
$('out').addEventListener('focusout', hideTip);
addEventListener('scroll', hideTip, { passive: true });
addEventListener('keydown', e => { if (e.key === 'Escape') hideTip(); });
$('out').addEventListener('change', e => {
  if (e.target.dataset.wish) tree.act(results[shown], e.target);
  if (e.target.dataset.sorting) { const which = e.target.dataset.sorting; sortBy(which, e.target.value); redraw(`[data-sorting="${which}"]`); }
  if (e.target.id === 'version' && e.target.value) openVersion(Number(e.target.value));
  if (e.target.id === 'which') { choose(Number(e.target.value)); draw(); }
  if (e.target.id === 'merge-on') { merge = { ...merge, on: e.target.checked }; page = PAGE; redraw(); }
  if (e.target.id === 'merge-at') {
    const at = e.target.value === '' ? MERGE_AT : Math.min(100, Math.max(50, Number(e.target.value)));
    merge = { on: true, at }; page = PAGE;
    setTimeout(redraw, 200); // leaving the box by a click on something else fires this first, and that click has to find its target
  }
});
// Copied by hand, a link is used as well.
$('out').addEventListener('copy', e => { if (e.target.id === 'link') linkUsed(); });
$('form').addEventListener('submit', e => { e.preventDefault(); search(); });
limitBox.addEventListener('change', () => { limitUsed = true; if (saved && shownBy) { answerFrom(null); keepResults = true; } if (results.length) search(null, true); });
EXAMPLES.forEach(x => {
  const b = Object.assign(document.createElement('button'), { type: 'button', className: 'lk', textContent: x.label });
  b.onclick = () => { $('bases').value = x.fasta; tab = 'datamine'; lookAtBox(); search(); };
  $('try').append(b);
});

// ---------------------------------------------------------------- starting

// What the home page or a sequence page handed over.
let handed = null;
if (!shownBy && !cited) try { handed = sessionStorage.getItem('datamine-search'); sessionStorage.removeItem('datamine-search'); } catch { /* storage is blocked, so nothing was handed over */ }
let before = null;
if (!shownBy && !cited) try { before = handed ? null : JSON.parse(sessionStorage.getItem(KEPT)); } catch { /* nothing readable was kept */ }
/** Starts with what was kept or saved, if there is any. */
function begin(before, kept) {
  if (handed || before) $('bases').value = handed || before.text;
  if (before) { if (before.scroll !== undefined) history.scrollRestoration = 'manual'; limitBox.value = before.limit; }
  lookAtBox();
  if (handed || before) search(before, false, kept);
}
if (shownBy) {
  addEventListener('message', e => {
    if (e.origin !== shownBy || e.source !== parent) return;
    if (e.data?.type === 'show') show(e.data);
    if (e.data?.type !== 'search') return;
    const { name, bases, view: wished, save, difference } = e.data;
    if (typeof bases !== 'string') return;
    clear(wished);
    answerFrom(null);
    keepResults = save === true;
    setLimit(difference);
    put(name, bases);
    search(null, true);
  });
  /** What the last sequence found must not be told as this one's. */
  const clear = wished => { view = wished === 'classic' ? 'classic' : 'modern'; job++; results = []; link = null; $('out').innerHTML = ''; };
  const put = (name, bases) => { $('bases').value = `>${String(name || 'Your sequence').replace(/\s+/g, ' ').trim()}\n${bases.replace(/[\s>]+/g, '')}`; };
  const setLimit = difference => { const known = [...limitBox.options].find(o => Number(o.value) === difference); if (known) limitBox.value = known.value; };
  /** Draws a saved result: `result` is its ID, or the file itself. */
  const show = async ({ result, name, view: wished, search: may }) => {
    clear(wished);
    const mine = job;
    say('Opening the saved result…');
    try {
      const file = typeof result === 'object' ? result : await askServer(`saved-results/${encodeURIComponent(result)}`);
      if (mine !== job) return;
      const opened = savedResult(file);
      answerFrom(opened, may === true);
      setLimit(opened.difference);
      put(name, opened.sequence);
      search(null, true);
    } catch (e) { if (mine === job) { say(e.message); tell({ type: 'failed', message: e.message }); } }
  };
  if (parent === window) $('state').innerHTML = 'MycoMap shows this page inside MycoBLAST. <a href="/search">Search on DataMine</a>';
  tell({ type: 'ready', margins: false });
}
const wanted = location.pathname.match(/^\/search\/([^/]+)/)?.[1];
if (shownBy) { /* it waits to be sent a sequence */ } else if (cited) {
  // Only the result, without the box to search from.
  document.title = document.title.replace('Search', 'Cited result');
  document.querySelector('h1').textContent = 'Cited search result';
  for (const part of [$('lede'), $('form'), $('try'), document.querySelector('.kept')]) part.hidden = true;
  const note = document.body.appendChild(Object.assign(document.createElement('p'), { className: 'lede', textContent: 'Opening the result…' }));
  $('lede').after(note);
  askServer(`saved-results/${cited}`).then(file => {
    const opened = savedResult(file), base = { ...PLAIN, limit: opened.difference };
    answerFrom(opened, false);
    const before = readSaved({ id: cited, made: opened.made, edition: opened.edition, current_edition: opened.edition, sequences: `>Cited sequence\n${opened.sequence}`, settings: { ...fromWords(location.search, base), limit: opened.difference, tab: 'datamine' } });
    before.link = { id: cited, base, cited: true };
    note.remove();
    begin(before);
  }).catch(e => { note.textContent = e.message; });
} else if (wanted) {
  if (reader) {
    document.querySelector('h1').textContent = 'Search result';
    for (const part of [$('lede'), $('go').parentElement.querySelector('label'), $('go'), $('try'), document.querySelector('.kept')]) part.hidden = true;
    document.querySelector('label[for=bases]').textContent = 'The sequence that was searched';
    $('bases').readOnly = true;
  }
  // What this tab showed at this address, before a reload or on the way back from a match. Kept results open again as they were kept.
  const left = before?.link?.base && before.address === location.pathname + location.search ? before : null;
  if (left && !left.link.version) begin(left);
  else openLink(wanted, left).catch(e => { say(e.message); lookAtBox(); });
} else begin(before);
}
