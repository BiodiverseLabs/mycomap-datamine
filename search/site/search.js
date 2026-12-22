// The search page: the box and its map, the DataMine matches, and saved MycoBLAST results beside them.
{
const $ = id => document.getElementById(id), F = n => Number(n).toLocaleString('en-US');
const E = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const many = (n, one, more = `${one}s`) => `${F(n)} ${n === 1 ? one : more}`;
const VALIDATED = 1, TYPE = 2, FUNGARIUM = 4;
const LONGEST_LIST = 100, SHORTEST = 50, PAGE = 25, GENE_58S = 175;
const VOUCHERS = 0, STUDIES = 1;
const COLLECTIONS = [['ITS1', 1], ['ITS2', 2]].flatMap(([name, region]) =>
  [{ region, set: VOUCHERS, path: `data/${name}-sequences.json` }, { region, set: STUDIES, path: `data/${name}-study-sequences.json` }]);
const DATABASES = [['mycomap', 'MycoMap'], ['genbank', 'GenBank'], ['types', 'Types'], ['unite', 'UNITE'], ['trash', 'Trash']];
const ABOUT_DATABASE = {
  mycomap: 'Every sequence in MycoMap.', genbank: 'NCBI’s collection of published sequences.', types: 'Sequences from type specimens, in MycoMap and GenBank.',
  unite: 'The UNITE fungal ITS database and its species hypotheses.', trash: 'Sequences MycoMap’s curators have thrown out, to spot a shared problem.',
};

let names, places, samples, about, saved = null;
let job = 0, results = [], shown = 0, tab = 'datamine', region = '', cut = null, page = PAGE;
let open = new Map(); // row → which of its details is showing
let rows = new Map(); // row → what it holds, for the panel that opens under it

// ---------------------------------------------------------------- files

const json = path => fetch(path).then(r => { if (!r.ok) throw new Error(`${path} did not load`); return r.json(); });
const slices = new Map();
/** The rows of one sequence, from the slice file that holds it. */
async function sliceOf(kind, number) {
  const path = `data/${kind}-${Math.floor(number / about.slice)}.json`;
  if (!slices.has(path)) {
    slices.set(path, json(path).then(all => Map.groupBy(all, r => r[0])).catch(e => { slices.delete(path); throw e; }));
  }
  return (await slices.get(path)).get(number) || [];
}
const recordsOf = async (where, number) => (await sliceOf(where, number)).map(([, record, name, place, observation, marks, flags]) =>
  ({ record, name: names[name], place: places[place][0], square: places[place][1], observation, marks, flags: flags || '' }));
async function foundOf(where, number) {
  const [[, ...pairs] = []] = await sliceOf(`${where}-found`, number), out = [];
  for (let i = 0; i < pairs.length; i += 2) out.push({ sample: samples[pairs[i]], copies: pairs[i + 1] });
  return out;
}

const worker = new Worker('worker.js');
const lists = Promise.all(['names', 'places', 'samples', 'about'].map(x => json(`data/${x}.json`))).then(x => {
  [names, places, samples, about] = x;
  samples = samples.map(([id, study, title, place, square, material, habitat, host, when]) => ({ id, study, title, place, square, material, habitat, host, when }));
});
const say = text => { $('state').textContent = text; };
const fail = message => say(`${message}. Reload the page to try again.`);
lists.catch(e => fail(e.message));
worker.onerror = e => fail(e.message || 'The search engine did not start');
worker.onmessage = async ({ data }) => {
  if (data.type === 'failed') fail(data.message);
  if (data.type === 'placed' && data.job === mapJob) drawMap(data.map);
  if (data.type === 'ready') {
    await lists;
    $('go').disabled = false;
    say('');
    describe(data.sequences);
    lookAtBox();
    if ($('bases').value.trim()) search();
  }
  if (data.type === 'found' && data.job === job) {
    const one = results[data.i];
    try { one.result = await prepare(data.result, one.bases); } catch (e) { one.result = { error: e.message }; }
    if (data.job !== job) return;
    const done = results.filter(r => r.result).length;
    say(done < results.length ? `Searched ${done} of ${results.length}` : 'Done.');
    if (data.i === shown || results.length > 1) draw();
  }
};

let loaded = 0;
async function download(path) {
  const response = await fetch(path), parts = [];
  if (!response.ok) throw new Error(`${path} did not load`);
  for (const reader = response.body.getReader(); ;) {
    const { done, value } = await reader.read();
    if (done) return new Blob(parts).text();
    parts.push(value);
    say(`Loading the sequences: ${((loaded += value.length) / 1e6).toFixed(0)} MB`);
  }
}
Promise.all([download('data/flanks.csv'), ...COLLECTIONS.map(c => download(c.path))]).then(([flanks, ...files]) => {
  say('Preparing the search…');
  worker.postMessage({ type: 'start', flanks, parts: COLLECTIONS.map(({ region, set }, i) => ({ region, set, pieces: JSON.parse(files[i]) })) });
}).catch(e => fail(e.message));

/** One entry per sequence, whichever collections hold it, with its voucher records and the samples it was found in. */
async function prepare(result, pasted) {
  if (result.error) return result;
  for (const p of result.pieces) {
    const merged = new Map(), listed = p.hits.length;
    for (const h of p.hits) {
      const was = merged.get(h.id), at = { [h.set]: h.n };
      // The same bases can be whole in one collection and cut short in the other. The whole one says more.
      merged.set(h.id, was ? { ...(h.open < was.open ? h : was), at: { ...was.at, ...at } } : { ...h, at });
    }
    p.hits = [...merged.values()];
    p.total = p.total > listed ? p.total : p.hits.length;
    await Promise.all(p.hits.map(async h => {
      h.records = h.at[VOUCHERS] === undefined ? [] : await recordsOf(p.region, h.at[VOUCHERS]);
      h.found = h.at[STUDIES] === undefined ? [] : await foundOf(p.region, h.at[STUDIES]);
    }));
    p.hits.sort((a, b) => a.edits - b.edits || a.unsure - b.unsure || b.span - a.span || b.found.length - a.found.length || b.records.length - a.records.length);
    p.end = p.start + p.bases.length;
    for (const h of p.hits) h.same = h.bases === p.bases;
  }
  result.placed = result.pieces.length > 0 && result.pieces[0].bases.length < pasted.length + 1 && !['unplaced', 'conflict', 'joined'].includes(result.status);
  result.regions = result.placed ? regionsOf(result.pieces, pasted.length) : [];
  return result;
}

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

/** The genes and spacers along a sequence. A stretch whose place is not certain has no name. */
function regionsOf(pieces, length) {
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

const share = (n, of) => `${(100 * n / of).toFixed(2)}%`;
const strip = (regions, length, element = 'span') => regions.map((r, i) => {
  const size = r.to - r.from, wide = size / length;
  return `<${element} class="region" data-name="${r.name || 'none'}" ${element === 'button' ? `type="button" data-pick="${i}" aria-label="Highlight ${r.name || 'unplaced bases'}, bases ${r.from + 1} to ${r.to}"` : ''} title="${r.name || 'Not placed'}: bases ${r.from + 1} to ${r.to}" style="flex:${size} 1 0">${
    r.name && wide >= (element === 'button' ? .065 : .085) ? `<b${wide < .1 ? ' class="slim"' : ''}>${r.name}</b>${element === 'button' && wide >= .1 ? `<i style="font-style:normal"> ${size}</i>` : ''}` : ''}</${element}>`;
}).join('');

let mapJob = 0, mapped = null;
function lookAtBox() {
  const list = read($('bases').value);
  mapJob++;
  $('map').hidden = !list.length || !list[0].bases;
  if ($('map').hidden) return;
  mapped = { list, bases: list[0].bases };
  if ($('go').disabled) drawMap(null); else worker.postMessage({ type: 'place', job: mapJob, bases: mapped.bases });
}

function drawMap(map) {
  const { list, bases } = mapped, length = bases.length;
  if (map?.error) { $('map').innerHTML = `<div class="facts"><b>${many(length, 'base')}</b><span class="bad">${E(map.error)}</span></div>`; return; }
  const regions = map?.pieces.length ? regionsOf(map.pieces, length) : [];
  const unclear = [...bases].flatMap((c, i) => (/[ACGTU]/i.test(c) ? [] : [map?.reversed ? length - i : i + 1]));
  const spacers = regions.map(r => r.name).filter(n => n?.startsWith('ITS'));
  const step = [50, 100, 200, 500, 1000, 2000, 5000].find(s => length / s <= 8) || 10000, marks = [1];
  for (let at = step; at < length - step * .45; at += step) marks.push(at);
  marks.push(length);
  mapped.regions = regions; mapped.reversed = map?.reversed;
  $('map').innerHTML = `<div class="facts"><b>${many(length, 'base')}</b>
<span class="${unclear.length ? 'bad' : 'good'}">${unclear.length ? many(unclear.length, 'unclear base') : '✓ No unclear bases'}</span>
${!map ? '<span class="plain">Finding its regions…</span>' : regions.length ? `<span class="${map.reversed ? 'bad' : 'good'}">${map.reversed ? 'Reads backwards, turned around here' : '✓ Reads forward'}</span><span class="good">✓ ${spacers.join(' and ')} found</span>`
    : `<span class="plain">${map.status === 'joined' ? 'Looks like two ITS copies joined' : 'No ITS boundary found'}</span>`}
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
$('bases').addEventListener('input', () => { clearTimeout(wait); wait = setTimeout(lookAtBox, 150); });
$('map').addEventListener('click', e => {
  const pick = e.target.closest('[data-pick]');
  if (pick) highlight(mapped.regions[pick.dataset.pick]);
  if (e.target.closest('[data-clear]')) { $('bases').value = ''; lookAtBox(); $('bases').focus(); }
});

function search() {
  const list = read($('bases').value);
  const short = list.find(s => s.bases.length < SHORTEST);
  const problem = !list.length ? 'Paste a sequence first.' : list.length > LONGEST_LIST ? `Search up to ${LONGEST_LIST} sequences at a time.`
    : short ? `“${short.name}” has ${many(short.bases.length, 'base')}. The shortest search is ${SHORTEST}.` : '';
  if (problem) { say(problem); return; }
  results = list; job++; choose(0);
  say('Searching…');
  worker.postMessage({ type: 'find', job, sequences: list.map(s => s.bases), limit: Number($('limit').value) });
}

/** Shows one of the pasted sequences, and fetches its saved MycoBLAST results if it is one of the examples. */
function choose(i) {
  shown = i; region = ''; cut = null; page = PAGE; open = new Map(); saved = null;
  const one = results[i], example = EXAMPLES.find(x => read(x.fasta)[0].bases === one.bases && x.saved);
  if (!example) { if (one.result) draw(); return; }
  saved = 'loading';
  json(`data/mycoblast-${example.record}.json`).then(x => { if (results[shown] === one) { saved = x; draw(); } }).catch(() => { saved = null; draw(); });
}

// ---------------------------------------------------------------- pieces shared by every tab

const styled = n => { const m = /^(\S+)( sp\. .*| sp\.)$/.exec(n); return m ? `<i>${E(m[1])}</i>${E(m[2])}` : n ? `<i>${E(n)}</i>` : 'No name'; };
const short = id => `DM ${id.slice(0, 4)} ${id.slice(4, 8)} ${id.slice(8, 12)}`;
const tally = values => [...values.reduce((m, v) => m.set(v, (m.get(v) || 0) + 1), new Map())].sort((a, b) => b[1] - a[1]);
/** How many specimens carry each value of a field. */
const bySpecimen = (records, field) => tally([...new Set(records.map(r => `${r.observation || r.record}\t${r[field]}`))].map(x => x.slice(x.indexOf('\t') + 1)));
const specimens = records => new Set(records.map(r => r.observation || r.record)).size;
const some = (list, most, one) => `${list.slice(0, most).join(', ')}${list.length > most ? ` and ${many(list.length - most, `other ${one}`)}` : ''}`;

const SQUARES = `YT0,0 NT1,0 NU2,0 AK0,1 BC1,1 AB2,1 SK3,1 MB4,1 ON6,1 QC8,1 NL12,0 NB11,1 NS12,1 PE12,2 ME11,2 VT9,2 NH10,2 WA1,2 ID2,2 MT3,2 ND4,2 MN5,2 WI6,3 MI7,3 NY8,3 MA9,3 RI10,3
OR1,3 NV2,3 WY3,3 SD4,3 IA5,3 IL6,4 IN7,4 OH8,4 PA9,4 NJ10,4 CT11,3 CA1,4 UT2,4 CO3,4 NE4,4 MO5,4 KY6,5 WV7,5 VA8,5 MD9,5 DE10,5 DC11,5 AZ2,5 NM3,5 KS4,5 AR5,5 TN6,6 NC7,6 SC8,6 OK4,6 LA5,6 MS6,7
AL7,7 GA8,7 HI0,7 TX4,7 FL9,8 PR11,8`.split(/\s+/).map(x => /^(..)(\d+),(\d+)$/.exec(x)).map(([, code, x, y]) => [code, x * 10, y * 10, 9, 9])
  .concat([['Europe', 136, 0, 22, 28], ['Asia', 136, 31, 22, 28], ['Elsewhere', 136, 62, 22, 28]]);
/** The states and provinces a match comes from, as squares, with Europe, Asia and elsewhere at the right. */
function smallMap(squares, width) {
  const counts = new Map(tally(squares.filter(Boolean)));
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
  for (const { from, to, marks, valid, height } of lines) {
    const mid = y + height / 2, thin = Math.min(.5, height / 4);
    d.axis += `M0 ${mid - thin}H${length}V${mid + thin}H0Z`;
    d[valid ? 'valid' : 'plain'] += `M${from - 1} ${y}H${to}V${y + height}H${from - 1}Z`;
    for (const [at, ignored] of marks) d[ignored ? 'ignored' : 'counted'] += `M${at - .5} ${y}V${y + height}`;
    y += height + 1;
  }
  const close = lines[0].close, tall = Math.max(1, y - 1);
  return `<svg class="diff" viewBox="0 0 ${length} ${tall}" preserveAspectRatio="none" aria-hidden="true"${lines.length > 1 ? ` style="height:${Math.max(18, tall)}px"` : ''}>
<path d="${d.axis}" fill="var(--edge)"/><path d="${d.plain}" fill="var(--${close ? 'close' : 'far'})"/><path d="${d.valid}" fill="var(--${close ? 'close-valid' : 'rule'})"/>
${['ignored', 'counted'].map(k => `<path d="${d[k]}" stroke="var(--${k})" stroke-width="2" vector-effect="non-scaling-stroke"/>`).join('')}</svg>`;
}

/** One line of a list. Opening it shows `rows.get(key).panel(detail)` or the rows inside it. */
function line(key, { kind = '', name, note, bar, identity, squares = [], where = [], first, second, held }) {
  rows.set(key, held);
  const isOpen = open.has(key);
  return `<div class="row r ${kind}"><div class="name"><button type="button" class="open" data-row="${E(key)}" aria-expanded="${isOpen}">
<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--soft)" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>
<span><span class="t cut">${name}</span><span class="sub cut">${note}</span></span></button></div>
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
    const kind = { '=': '', '~': 'u', X: 'x', '+': 'g', '-': 'g' };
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
    h.query += op === '-' ? '-' : p.bases[q++];
    h.match += op === '+' ? '-' : h.bases[t++];
    if (op !== '=') h.marks.push([p.start + Math.max(1, q), op === '~' ? 1 : 0]);
  }
  h.from = p.start + h.q + 1; h.to = p.start + q;
  return h;
}

const pct = n => n.toFixed(2);
const source = x => {
  const [kind, id] = x.observation.split(':');
  return kind === 'inat' ? `<a href="https://www.inaturalist.org/observations/${encodeURIComponent(id)}">iNaturalist ${E(id)}</a>` : kind === 'mo' ? `<a href="https://mushroomobserver.org/${encodeURIComponent(id)}">Mushroom Observer ${E(id)}</a>` : kind === 'mp' ? `MyCoPortal ${E(id)}` : '';
};
const recordLink = x => /^MM\d+$/.test(x.record) ? `https://mycomap.org/sequences/${x.record.slice(2)}` : `https://www.ncbi.nlm.nih.gov/nuccore/${encodeURIComponent(x.record)}`;
const FEW = 50;

function dataminePanel(h, p, detail, key) {
  const now = detail || 'alignment', whole = h.span >= p.bases.length;
  const body = {
    alignment: () => `${lineUp(h.query, h.match, h.ops, h.from, h.t + 1)}<div class="legend"><span><i></i>Changed base</span><span><i class="g"></i>Extra or missing base</span>${h.unsure ? '<span><i class="u"></i>Unclear base that fits, not counted</span>' : ''}${whole ? '' : `<span>Compared over ${h.span} bases, because one of the two stops there</span>`}</div>`,
    samples: () => `<table class="stack"><thead><tr><th>Sampled</th><th>Place</th><th>Collected</th><th>Copies</th><th>Study</th></tr></thead><tbody>${h.found.slice(0, FEW).map(({ sample: s, copies }) =>
      `<tr><td>${E([s.material, s.habitat, s.host].filter(Boolean).join(', ') || 'Not stated')}</td><td>${E(s.place)}</td><td>${E(s.when)}</td><td>${many(copies, 'copy', 'copies')}</td><td>${E(s.title)} <a href="https://www.ncbi.nlm.nih.gov/sra/?term=${encodeURIComponent(s.study)}">${E(s.study)}</a></td></tr>`).join('')}</tbody></table>${h.found.length > FEW ? `<p class="soft">And ${F(h.found.length - FEW)} more samples.</p>` : ''}`,
    vouchers: () => `<table class="stack"><thead><tr><th>Sequence</th><th>Voucher’s own name</th><th>Place</th><th>Specimen</th><th>Notes</th></tr></thead><tbody>${h.records.slice(0, FEW).map(x =>
      `<tr><td><a href="${recordLink(x)}">${E(x.record)}</a></td><td>${styled(x.name)}</td><td>${E(x.place)}</td><td>${source(x)}</td><td>${[x.marks & TYPE && 'type', x.marks & VALIDATED && 'validated', x.marks & FUNGARIUM && 'in a fungarium', x.flags && `flagged: ${E(x.flags)}`].filter(Boolean).join(', ')}</td></tr>`).join('')}</tbody></table>${h.records.length > FEW ? `<p class="soft">And ${F(h.records.length - FEW)} more records.</p>` : ''}`,
    sequence: () => `<pre>&gt;${short(h.id).replaceAll(' ', '_')} ${p.region}\n${h.bases}</pre>`,
  };
  return `<div class="panel"><div class="wrap"><h3>${short(h.id)}</h3><p class="ref">Full ID ${h.id}</p>
${detailSwitch(key, [['alignment', 'Alignment'], h.found.length && ['samples', `Samples ${F(h.found.length)}`], h.records.length && ['vouchers', `Vouchers ${F(h.records.length)}`], ['sequence', 'Sequence']].filter(Boolean), now)}
${body[now]()}</div></div>`;
}

function datamineRow(h, p, length) {
  along(h, p);
  const labels = bySpecimen(h.records.filter(r => r.name), 'name'), type = h.records.some(r => r.marks & TYPE), n = specimens(h.records);
  const spots = [...h.found.map(f => f.sample), ...h.records], where = tally(spots.map(x => x.place).filter(Boolean));
  const material = tally(h.found.map(f => f.sample.material).filter(Boolean)).map(x => x[0]);
  return line(`${p.region}:${h.id}`, {
    kind: h.same ? 'lead' : '', name: short(h.id) + (type ? '<span class="tag">Type</span>' : ''),
    note: labels.length ? `Voucher name: ${some(labels.map(x => styled(x[0])), 1, 'name')}` : n ? 'Voucher without a name' : 'No voucher',
    bar: bar([{ from: h.from, to: h.to, marks: h.marks, close: !h.edits, height: 16 }], length),
    identity: [pct(100 * (1 - h.edits / h.span)), h.edits], squares: spots.map(x => x.square),
    where: [...where.slice(0, h.same ? 3 : 1).map(([x, c]) => `${/^(US|CA)$/.test(x) ? `${x}, no state` : x.replace(/, (US|CA)$/, '')} ${F(c)}`), where.length > (h.same ? 3 : 1) ? `and ${many(where.length - (h.same ? 3 : 1), 'more place')}` : '', material.slice(0, 3).join(', ')].filter(Boolean),
    first: [h.found.length || '–', 'samples'], second: [n || '–', 'specimens', n ? 'v' : ''],
    held: { inside: (detail, key) => dataminePanel(h, p, detail, key) },
  });
}

function piecesOf(r) {
  const p = r.pieces.find(x => x.region === region) || r.pieces.reduce((a, b) => b.total > a.total ? b : a);
  region = p.region;
  const widest = Math.max(1, ...p.hits.map(h => h.edits), Math.floor(Number($('limit').value) * p.bases.length)), upTo = Math.min(cut ?? widest, widest);
  return { p, widest, upTo, inside: p.hits.filter(h => h.edits <= upTo) };
}

function datamine(one, r) {
  const length = one.bases.length, { p, widest, upTo, inside } = piecesOf(r), limit = Number($('limit').value);
  const bins = Array.from({ length: widest + 1 }, () => 0);
  p.hits.forEach(h => bins[h.edits]++);
  const tallest = Math.max(1, ...bins), listed = inside.slice(0, page);
  const section = (title, note, list) => list.length ? `<div class="wrap sec"><h3>${title}</h3> <span class="soft">${note}</span></div>${list.map(h => datamineRow(h, p, length)).join('')}` : '';
  const exact = listed.filter(h => h.same), fits = listed.filter(h => !h.edits && !h.same), apart = inside.filter(h => h.edits).length;
  return `<div class="wrap tools">${r.placed || r.pieces.length > 1 ? `<div class="sw" role="group" aria-label="Region">${r.pieces.map(x => `<button type="button" data-region="${x.region}" aria-pressed="${x === p}">${x.region} <span class="soft">${F(x.total)}</span></button>`).join('')}</div>` : ''}
${p.total ? `<span class="key"><i></i>Differs, counted</span><span class="key"><i class="ig"></i>Unclear base, not counted</span><button type="button" class="lk" id="copy">Copy this list as a table</button>` : ''}</div>
${p.total ? `${widest > 1 ? `<div class="wrap" style="padding-bottom:14px"><div class="bins" role="group" aria-label="Matches by bases apart">${bins.map((n, i) =>
    `<button type="button" data-cut="${i}" class="${i > upTo ? 'off' : i === upTo ? 'last' : ''}" aria-label="${many(n, 'sequence')} at ${many(i, 'base')} apart. Show up to here.">${n || ''}<i style="height:${n ? Math.max(2, 48 * n / tallest) : 0}px"></i><span>${i}</span></button>`).join('')}</div>
<span class="sub">Sequences by bases apart from yours. Choose a number to set your own cutoff.</span></div>` : ''}
${listHead(length, r.regions, ['Sequence', 'Identity, %', 'Bases apart', 'Samples', 'Vouchers'])}
${section(`Identical to your ${p.region}`, '', exact)}
${section('No difference counted', `${many(inside.length - apart - inside.filter(h => h.same).length, 'sequence')} with unclear bases, or longer or shorter than yours`, fits)}
${section('Close matches', `${many(apart, 'sequence')}, up to ${many(upTo, 'base')} apart`, listed.filter(h => h.edits))}
${inside.length > page ? `<div class="wrap" style="padding-top:16px"><button type="button" class="b" id="more">Show ${Math.min(PAGE, inside.length - page)} more of ${F(inside.length)}</button></div>` : ''}
<div class="wrap fine"><span>Samples are the ${F(about.samples)} public samples from ${F(about.studies)} studies in the first DataMine pilot. Only sequences found in two or more of them are searched, and they have not been checked for chimeras or contamination yet. Vouchers counts MycoMap specimens and GenBank types.</span>
${p.total > p.hits.length ? `<span>Only the closest ${F(p.hits.length)} of ${F(p.total)} are listed.</span>` : ''}</div>`
    : `<div class="wrap idle"><p><b>No ${p.region} match ${limit ? `within ${limit * 100}%` : 'is identical'}.</b> ${limit < .05 ? 'Try allowing more difference.' : 'Nothing here is that close.'} That does not mean the fungus is new: this prototype holds a small part of the public data.</p></div>`}`;
}

function summary(one, r) {
  const { p, inside, upTo } = piecesOf(r), same = inside.filter(h => h.same).length, fits = inside.filter(h => !h.edits && !h.same).length, more = inside.length - same - fits;
  const found = [...new Set(inside.flatMap(h => h.found.map(f => f.sample)))], records = inside.flatMap(h => h.records);
  const labels = bySpecimen(records.filter(x => x.name), 'name'), n = specimens(records), kinds = tally(found.map(s => s.material).filter(Boolean));
  const within = upTo ? `Within ${many(upTo, 'base')}` : 'Identical';
  return {
    text: [same ? `Your ${p.region} is in the collection, base for base.` : `No sequence in the collection is identical to your ${p.region}.`,
      fits && `${F(fits)} ${same ? 'more ' : ''}${fits === 1 ? 'shows' : 'show'} no difference where both can be compared.`,
      more && `${F(more)} ${more === 1 ? 'differs' : 'differ'} by ${upTo === 1 ? '1 base' : `${upTo} bases or fewer`}.`].filter(Boolean).join(' '),
    facts: [
      found.length ? [`Found in ${F(found.length)} of ${F(about.samples)} public samples`, `${within}, from ${many(new Set(found.map(s => s.study)).size, 'study', 'studies')}`] : ['Not found in the pilot’s public samples', `None of ${F(about.samples)} samples has a match counted here`],
      ...(kinds.length ? [['Sampled from', some(kinds.map(([k, c]) => `${E(k)} (${c})`), 4, 'kind')]] : []),
      n ? [`${many(n, 'voucher specimen')}`, `Voucher names: ${some(labels.map(([x, c]) => `${styled(x)} (${F(c)})`), 2, 'name') || 'none given'}`] : ['No voucher this close', 'Most fungi have no voucher here yet'],
    ],
    box: [inside.length ? found.length ? `In ${many(found.length, 'public sample')}` : `${many(n, 'voucher specimen')}` : 'No close match', same ? 'Identical match' : inside.length ? `Nearest is ${pct(100 * (1 - inside[0].edits / inside[0].span))}%` : ''],
    count: inside.length,
  };
}

// ---------------------------------------------------------------- the MycoBLAST tabs

const opsOf = m => [...m.qseq].map((a, i) => { const b = m.hseq[i]; return a === b ? '=' : a === '-' ? '-' : b === '-' ? '+' : /[^ACGT]/i.test(a + b) ? '~' : 'X'; });
const validity = m => m.validation === 'validated' ? ['Yes', 'validated', 'v'] : m.validation === 'rejected' ? ['Rejected', '', ''] : ['–', 'validated'];
const barOf = m => ({ from: m.from, to: m.to, marks: m.marks, close: m.adjusted >= 99.5, valid: m.validation === 'validated' });

function blastPanel(m) {
  return `<div class="panel"><div class="wrap"><h3>${E(m.label)}</h3><p class="ref">${E(m.note)}</p><div class="links">${m.url ? `<a class="b" href="${E(m.url)}">Open the sequence</a>` : ''}${m.record ? `<a class="b" href="${E(m.record.url)}">${E(m.record.label)}</a>` : ''}</div>
${lineUp(m.qseq, m.hseq, opsOf(m).join(''), m.from, m.hitFrom, m.hitFrom > m.hitTo)}<div class="legend"><span><i></i>Changed base</span><span><i class="g"></i>Extra or missing base</span><span><i class="u"></i>Unclear base</span></div></div></div>`;
}

function blastGroup(g, key, length) {
  const best = g.rows.reduce((a, b) => b.adjusted > a.adjusted ? b : a), only = g.rows.length === 1;
  const lines = g.lead ? g.rows.map(m => ({ ...barOf(m), height: m.validation === 'validated' ? 5 : 2 })) : [{ ...barOf(best), valid: false, height: 16 }];
  return line(key, {
    kind: g.lead ? 'lead' : '', name: (g.species ? `<i>${E(g.name)}</i>` : E(g.name)) + (g.type ? '<span class="tag">Type</span>' : ''), note: E(g.note), bar: bar(lines, length),
    identity: [pct(best.adjusted), pct(best.raw)], squares: g.rows.map(m => m.tile), where: g.places,
    first: [E(g.years), 'collected'], second: [!g.judged ? '–' : g.rejected ? 'Rejected' : g.validated, 'validated', g.validated ? 'v' : ''],
    held: { inside: () => only ? blastPanel(g.rows[0]) : g.rows.map((m, i) => line(`${key}:${i}`, {
      kind: 'kid', name: E(m.label), note: E(m.note), bar: bar([{ ...barOf(m), height: 16 }], length), identity: [pct(m.adjusted), pct(m.raw)],
      where: [m.place || 'No place recorded', m.by].filter(Boolean), first: [E(m.when) || '–', 'collected'], second: validity(m), held: { inside: () => blastPanel(m) },
    })).join('') },
  });
}

function mycoblast(db, one, regions) {
  const name = DATABASES.find(x => x[0] === db)[1], d = saved?.dbs?.[db], length = one.bases.length;
  if (saved === 'loading') return '<div class="wrap idle"><p>Loading…</p></div>';
  if (!d) {
    return `<div class="wrap idle"><p><b>${E(name)} hasn’t been searched for this sequence.</b> ${ABOUT_DATABASE[db]} MycoBLAST runs on mycomap.org and needs you to sign in, so this prototype can’t start a search. On the finished site, this tab would run it for you.</p>
<div class="links">${saved?.job ? `<a class="b" href="https://mycomap.org/mycoblast/${E(saved.job)}">Open this job in MycoBLAST</a>` : '<button type="button" class="b" id="bases-out">Copy the sequence</button><a class="b" href="https://mycomap.org/mycoblast">Open MycoBLAST</a>'}</div></div>`;
  }
  const groups = (s, list, tag) => list.map((g, i) => blastGroup(g, `${db}:${s.id}:${tag}${i}`, length)).join('');
  return `<div class="wrap tools"><span style="font-size:14px;color:var(--ink)">MycoBLAST searched ${E(name)} for this sequence on ${E(d.searched)}. <a href="https://mycomap.org/mycoblast/${E(saved.job)}">Open job ${E(saved.job)}</a> for the full page.</span>
<span class="key"><i></i>Subtracts from identity</span><span class="key"><i class="ig"></i>Ignored</span></div>
${listHead(length, regions, ['Name', 'Adjusted, %', 'Raw', 'Collected', 'Validated'])}
${d.sections.map(s => `<div class="wrap sec"><h3>${s.id === 'close' ? 'High-fidelity matches' : 'Other matches'}</h3> <span class="soft">${many(s.size, 'match', 'matches')} ${s.id === 'close' ? 'at 99.5% or better' : `under 99.5%, the closest at ${pct(s.closest)}%`}</span></div>
${groups(s, s.groups, 'g')}${s.folded ? `<div class="wrap fold"><button type="button" class="open" data-row="${db}:${s.id}:fold" aria-expanded="${open.has(`${db}:${s.id}:fold`)}"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="var(--soft)" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg><span><b>${E(s.folded.label)}</b> <span class="soft">${E(s.folded.names)}</span></span></button></div>${open.has(`${db}:${s.id}:fold`) ? groups(s, s.folded.groups, 'f') : ''}` : ''}`).join('')}
<div class="wrap fine"><span>Raw identity is what BLAST reports. Adjusted identity counts a run of added or missing bases once and forgives likely read errors, so it can differ from the DataMine tab, which counts every base. Validated is the number of matches whose name a curator has confirmed.${d.hidden ? ` ${many(d.hidden, 'match', 'matches')} marked as from the wrong specimen ${d.hidden === 1 ? 'is' : 'are'} hidden.` : ''}</span></div>`;
}

// ---------------------------------------------------------------- the page

function draw() {
  const one = results[shown], r = one?.result;
  if (!one) return;
  rows = new Map();
  const picker = results.length > 1 ? `<label>Result for <select class="b" id="which">${results.map((s, i) =>
    `<option value="${i}"${i === shown ? ' selected' : ''}>${E(s.name)}${s.result ? s.result.error ? ' (not searched)' : `: ${many(Math.max(0, ...s.result.pieces.map(p => p.total)), 'match', 'matches')}` : ''}</option>`).join('')}</select></label>` : '';
  const top = text => `<div class="wrap"><div class="top"><div><h2>${E(one.name)}</h2>${text}</div>${picker}</div>`;
  if (!r) { $('out').innerHTML = `${top('<p>Searching…</p>')}</div>`; return; }
  if (r.error || !r.pieces.length) {
    $('out').innerHTML = `${top('')}<p class="warn">${r.error ? E(r.error) : 'No ITS1 or ITS2 of 40 bases or more was found in this sequence.'}</p></div>`;
    return;
  }
  const s = summary(one, r);
  const box = (key, name, count, answer, note, place = '') => `<button type="button" class="db ${place}" data-tab="${key}" aria-pressed="${tab === key}"><span class="h"><span>${name}</span><span>${count ?? ''}</span></span><span class="a cut">${answer}</span><span class="soft cut">${note || '&nbsp;'}</span></button>`;
  $('out').innerHTML = `${top(`<p>${s.text}</p>`)}
${r.placed ? '' : `<p class="${r.status === 'joined' ? 'warn' : 'soft'}">${r.status === 'joined' ? 'This looks like two ITS copies joined together.' : 'No clear ITS boundary was found, which is normal for a trimmed read.'} All ${many(one.bases.length, 'base')} were compared with both regions, on both strands.</p>`}
<div class="evidence">${s.facts.map(([head, note]) => `<div><b>${head}</b><span class="soft">${note}</span></div>`).join('')}</div>
<div class="dbs" role="group" aria-label="Database"><span>Counts every base</span><span>MycoBLAST</span>
${box('datamine', 'DataMine', F(s.count), s.box[0], s.box[1], 'first')}
${DATABASES.map(([key, name], i) => {
    const d = saved?.dbs?.[key];
    return d ? box(key, name, F(d.count), d.box.italic ? `<i>${E(d.box.answer)}</i>` : E(d.box.answer), E(d.box.note), i ? i === 4 ? 'last' : '' : 'second')
      : box(key, name, null, saved === 'loading' ? 'Loading' : 'Not searched yet', '', i ? i === 4 ? 'last' : '' : 'second');
  }).join('')}</div></div>
<section aria-label="Matches">${tab === 'datamine' ? datamine(one, r) : mycoblast(tab, one, r.regions)}</section>`;
}

const table = () => {
  const r = results[shown]?.result;
  if (!r?.pieces?.length) return [];
  return piecesOf(r).inside.map(h => ({ 'Sequence ID': h.id, 'Bases apart': h.edits, 'Bases compared': h.span, Region: region, Samples: h.found.length, Studies: new Set(h.found.map(f => f.sample.study)).size,
    'Voucher names': bySpecimen(h.records, 'name').map(([n, c]) => `${n || 'no name'} (${c})`).join('; '), Records: h.records.map(x => x.record).join(' '), Bases: h.bases }));
};
async function copy(button, text, done) {
  try { await navigator.clipboard.writeText(text); button.textContent = done; } catch { button.textContent = 'Copying was blocked by the browser'; }
}
/** Draws again and puts the keyboard back where it was. */
function redraw(selector) { draw(); $('out').querySelector(selector)?.focus({ preventScroll: true }); }

$('out').addEventListener('click', e => {
  const b = e.target.closest('button'), bars = e.target.closest('.diff');
  const row = b?.dataset.row ?? bars?.closest('.row').querySelector('[data-row]')?.dataset.row;
  if (row !== undefined) { if (!open.delete(row)) open.set(row, ''); redraw(`[data-row="${CSS.escape(row)}"]`); }
  if (!b) return;
  const { detail, of, tab: next, region: spacer, cut: upTo } = b.dataset;
  if (detail) { open.set(of, detail); redraw(`[data-of="${CSS.escape(of)}"][data-detail="${detail}"]`); }
  if (next) { tab = next; redraw(`[data-tab="${next}"]`); }
  if (spacer) { region = spacer; cut = null; page = PAGE; redraw(`[data-region="${spacer}"]`); }
  if (upTo) { cut = Number(upTo); page = PAGE; redraw(`[data-cut="${upTo}"]`); }
  if (b.id === 'more') { page += PAGE; draw(); }
  if (b.id === 'copy') { const all = table(); copy(b, [Object.keys(all[0]), ...all.map(Object.values)].map(x => x.join('\t')).join('\n'), `Copied ${many(all.length, 'row')}`); }
  if (b.id === 'bases-out') copy(b, results[shown].bases, 'Copied');
});
$('out').addEventListener('change', e => { if (e.target.id === 'which') { choose(Number(e.target.value)); draw(); } });
$('form').addEventListener('submit', e => { e.preventDefault(); search(); });
$('limit').addEventListener('change', () => { if (results.length && !$('go').disabled) search(); });
EXAMPLES.forEach(x => {
  const b = Object.assign(document.createElement('button'), { type: 'button', className: 'lk', textContent: x.label });
  b.onclick = () => { $('bases').value = x.fasta; tab = 'datamine'; lookAtBox(); if (!$('go').disabled) search(); };
  $('try').append(b);
});
if (EXAMPLES.length && !$('bases').value) $('bases').value = EXAMPLES[0].fasta;
lookAtBox();

function describe(counts) {
  const [v1, s1, v2, s2] = counts;
  $('about').innerHTML = [
    ['Public study samples', `${F(s1)} ITS1 and ${F(s2)} ITS2 sequences found in two or more of ${F(about.samples)} samples from ${F(about.studies)} studies: the first DataMine pilot. Sequences seen in only one sample are left out for now.`],
    ['MycoMap vouchers and types', `${F(about.records)} records hold ${F(v1)} ITS1 and ${F(v2)} ITS2 sequences. A record with only one of the two is searched the same way.`],
    ['It isn’t BLAST', 'Your sequence is cut into ITS1 and ITS2, looked up by short shared pieces, and lined up over the whole region. Every difference counts, so sequences one base apart stay separate. Between complete regions, no match inside your limit is skipped.'],
    ['When to use MycoBLAST', 'BLAST ranks the best-matching stretches of any gene, so it also finds distant relatives. The DataMine search only looks inside the limit you set.'],
    ['Names are the vouchers’ own', 'Each name, temporary code names included, is the label on that voucher. It is not an identification of your sequence. Reads suspected of being chimeras, or of sitting on the wrong specimen, are left out until they are reviewed.'],
  ].map(([a, b]) => `<li><strong>${a}</strong>${b}</li>`).join('');
}
addEventListener('claude:export', e => { const all = table(); if (all.length) e.detail.setRows('.head', all); });
const hot = window.claude?.hot;
hot?.snapshot(() => ({ bases: $('bases').value, limit: $('limit').value }));
hot?.ready?.(d => { if (d?.bases) { $('bases').value = d.bases; $('limit').value = d.limit; lookAtBox(); } });
}
