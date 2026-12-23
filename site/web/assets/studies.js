// The Studies page: a map of where the catalog's samples come from, and every study in a table that can be filtered.
{
const $ = id => document.getElementById(id), F = n => Number(n).toLocaleString('en-US');
const E = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const json = path => fetch(path).then(r => { if (!r.ok) throw new Error(path); return r.json(); });
const STATUS = {
  ready: ['Ready for processing', '#6f9e2b', 'The labels name ITS or fungi, and the reads we opened show ITS. Most runs are judged by opened runs from the same study, not by their own reads.'],
  check: ['Needs run-level review', 'var(--brown)', 'Fungal ITS is likely in the study, but it is mixed with other markers, unlabelled, or not clear in the reads we opened.'],
  not: ['Likely another marker', '#b3a493', 'The labels mention fungi or ITS, but the opened reads did not show ITS. Often 18S, 16S or another gene.'],
  other: ['Likely not fungal', '#b3a493', 'ITS of plants, coral algae, parasites or oomycetes. Kept on record, not processed as fungi.'],
};

// ---------------------------------------------------------------- what the catalog holds

json('/data/facts.json').then(f => {
  const by = Object.fromEntries(f.status.map(s => [s[0], s])), ready = by.ready, most = Math.max(...f.status.map(s => s[3]));
  const [coordinates, dates, states] = f.coordinates_dates_states, [sampled, habitat, host] = f.terms;
  const day = new Date(`${f.date}T00:00Z`).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
  $('lede').textContent = `A catalog of public sequencing studies from the USA, Canada and Mexico that contain or are likely to contain fungal ITS. It covers the Sequence Read Archive's records up to ${day}. Apart from the pilot, their sequences have not been collected yet.`;
  $('big').innerHTML = ['studies', 'samples', 'runs ready for processing'].map((what, i) => `<li><b>${F(ready[i + 1])}</b>${what}</li>`).join('');
  $('cap').textContent = `Each dot is an area about 35 km across. ${100 - coordinates}% of ready runs have no coordinates and are not on the map. Hawaii is moved closer. An empty area means no mapped samples in this catalog, not an absence of fungi.`;
  $('check').innerHTML = '<b>In a random check of 400 runs marked ready in the first version of this catalog, 98% were ITS and 93% were clearly fungal.</b> That describes the catalog as a whole and does not guarantee any single run.';
  $('status').innerHTML = Object.entries(STATUS).filter(([k]) => by[k]).map(([k, [label, color, why]]) =>
    `<div class="row"><div><strong>${label}</strong><br><span>${F(by[k][3])} runs in ${F(by[k][1])} studies, ${by[k][4]} TB</span></div><div><div class="bar" style="width:${100 * by[k][3] / most}%;background:${color}"></div><span>${why}</span></div></div>`).join('');
  $('defs').innerHTML = `Bars compare the number of runs. One study can have runs under several statuses, so the study counts do not add up. <b>Study:</b> one submitted project. <b>Sample:</b> one physical sample, counted once. <b>Run:</b> one set of sequencing output; a sample can have several. <b>Region:</b> the part of ITS seen in the opened reads. <b>Released:</b> the year the first run became public, not the year of collection. <b>Sampled from, habitat and host:</b> our consistent terms for the submitters' descriptions. ${sampled}% of ready runs have a term for what was sampled, ${habitat}% for habitat and ${host}% for a host, which many samples such as soil do not have. Among ready runs, ${coordinates}% have coordinates, ${dates}% have a collection date and ${states}% have a state or province.`;
}).catch(() => { $('lede').textContent = 'The catalog figures did not load. Reload the page to try again.'; });

// ---------------------------------------------------------------- the map

const radius = n => Math.min(22, 2.2 + Math.sqrt(n) * .42);
Promise.all([json('/data/land.json'), json('/data/map.json')]).then(([land, dots]) => {
  const map = $('map');
  const view = zoomMap(map);
  map.innerHTML = `<path class="land" d="${land.paths.join('')}"/>` + dots.map(([x, y, n]) => `<circle cx="${x}" cy="${y}" r="${radius(n).toFixed(1)}"/>`).join('');
  $('key').innerHTML = 'Samples:' + [1, 100, 1000].map(n => { const r = radius(n) * .75; return `<span><svg viewBox="0 0 ${2 * r + 2} 26" width="${2 * r + 2}" height="26" aria-hidden="true"><circle cx="${r + 1}" cy="13" r="${r}"/></svg>${F(n)}</span>`; }).join('');
  const circles = map.querySelectorAll('circle');
  let on;
  map.addEventListener('click', e => {
    const at = new DOMPoint(e.clientX, e.clientY).matrixTransform(map.getScreenCTM().inverse());
    // The nearest dot within 30 units, less when zoomed in; a dot that was hit directly wins.
    let best = -1, nearest = 30 / view.zoom;
    dots.forEach(([x, y], i) => { const d = Math.max(0, Math.hypot(x - at.x, y - at.y) - (e.target === circles[i] ? 99 : 0)); if (d < nearest) { nearest = d; best = i; } });
    if (best < 0) return;
    on?.classList.remove('on'); on = circles[best]; on.classList.add('on');
    const [, , samples, studies, place] = dots[best];
    $('pick').textContent = `${place}: ${F(samples)} ${samples === 1 ? 'sample' : 'samples'} from ${F(studies)} ${studies === 1 ? 'study' : 'studies'} in this area.`;
    const b = Object.assign(document.createElement('button'), { type: 'button', textContent: `Studies in ${place}` });
    b.onclick = () => { $('p').value = place; $('s').value = 'ready'; filter(); $('studies').scrollIntoView(); };
    $('pick').append(b);
  });
}).catch(() => { $('pick').textContent = 'The map did not load. Reload the page to try again.'; });

// ---------------------------------------------------------------- the table

let studies = [], listed = [], shown = 100, sortBy = 'samples', direction = -1;
/** Each filter: the control, the field it looks at, and its name in the address. */
const FILTERS = [['p', s => [...s.places, ...s.countries], 'place'], ['l', s => s.platforms, 'platform'], ['mg', s => s.sampled, 'sampled'], ['hb', s => s.habitats, 'habitat'], ['hg', s => s.hosts, 'host'], ['rg', s => s.region ? s.region.split(', ') : [], 'region']];
const row = s => `<tr><td><a href="https://www.ncbi.nlm.nih.gov/sra/?term=${encodeURIComponent(s.id)}" title="Opens the NCBI record">${E(s.title || s.id)} <span aria-hidden="true">↗</span></a><br><small>${E([s.id, s.bioproject].filter(Boolean).join(' · '))}</small>${
  s.sampled.length || s.habitats.length ? `<br><small>${E([s.sampled, s.habitats].map(x => x.slice(0, 3).join(', ') + (x.length > 3 ? ` and ${x.length - 3} more` : '')).filter(Boolean).join(' · '))}</small>` : ''}</td><td>${
  s.places.length > 3 ? `${E(s.places.slice(0, 3).join(', '))}<details class="more"><summary>and ${s.places.length - 3} more</summary>${E(s.places.slice(3).join(', '))}</details>` : E(s.places.join(', '))}</td>
<td data-l="Region">${E(s.region || 'not read')}</td><td data-l="Platform">${E(s.platforms.join(', '))}</td><td class="r" data-l="Samples">${F(s.samples)}</td><td class="r" data-l="Runs">${F(s.runs)}</td><td class="r" data-l="Released">${s.released}</td></tr>`;

function draw() {
  $('t').tBodies[0].innerHTML = listed.slice(0, shown).map(row).join('');
  $('more').hidden = listed.length <= shown;
  $('n').textContent = `${F(listed.length)} studies, ${F(listed.reduce((n, s) => n + s.runs, 0))} runs${FILTERS.some(([id]) => $(id).value) ? ' in total. A study is listed if any of its samples match, and its counts cover all of them' : ''}${listed.length > shown ? `. Showing the first ${F(shown)}.` : ''}`;
}
function filter() {
  const words = $('q').value.toLowerCase().split(/\s+/).filter(Boolean), status = $('s').value;
  const key = s => Array.isArray(s[sortBy]) ? s[sortBy].join() : s[sortBy] || '';
  listed = studies.filter(s => (!status || s.status === status) && FILTERS.every(([id, of]) => !$(id).value || of(s).includes($(id).value)) && words.every(w => s.words.includes(w)))
    .sort((a, b) => { a = key(a); b = key(b); return a === '' || b === '' ? (a === '') - (b === '') : direction * (typeof a === 'number' ? a - b : a.localeCompare(b)); });
  shown = 100;
  draw();
  const address = new URLSearchParams([['q', $('q').value], ['status', status === 'ready' ? '' : status || 'any'], ...FILTERS.map(([id, , name]) => [name, $(id).value])].filter(x => x[1]));
  history.replaceState(null, '', address.size ? `#${address}` : location.pathname);
}
json('/data/studies.json').then(all => {
  studies = all;
  for (const s of studies) s.words = `${s.title} ${s.id} ${s.bioproject} ${s.center}`.toLowerCase();
  const from = new URLSearchParams(location.hash.slice(1));
  for (const [id, of, name] of FILTERS) {
    $(id).insertAdjacentHTML('beforeend', [...new Set(studies.flatMap(of))].sort((a, b) => a.localeCompare(b)).map(x => `<option>${E(x)}</option>`).join(''));
    if (from.get(name)) $(id).value = from.get(name);
  }
  if (from.get('q')) $('q').value = from.get('q');
  if (from.get('status')) $('s').value = from.get('status') === 'any' ? '' : from.get('status');
  filter();
}).catch(() => { $('n').textContent = 'The study list did not load. Reload the page to try again.'; });
$('f').addEventListener('input', filter);
$('f').addEventListener('submit', e => e.preventDefault());
$('more').onclick = () => { shown += 100; draw(); };
$('t').tHead.addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  direction = b.dataset.k === sortBy ? -direction : ['samples', 'runs', 'released'].includes(b.dataset.k) ? -1 : 1;
  sortBy = b.dataset.k;
  for (const th of $('t').tHead.rows[0].cells) th.removeAttribute('aria-sort');
  b.parentNode.setAttribute('aria-sort', direction > 0 ? 'ascending' : 'descending');
  filter();
});

/** One cell of a CSV file. A leading = + @ or - could run as a formula in a spreadsheet, so it gets an apostrophe. */
const cell = v => { let t = String(v ?? ''); if (/^[=+@-]/.test(t)) t = `'${t}`; return /[",\n]/.test(t) ? `"${t.replaceAll('"', '""')}"` : t; };
$('d1').onclick = () => {
  const columns = { Study: s => s.title, Accession: s => s.id, BioProject: s => s.bioproject, Center: s => s.center, Where: s => s.places.join('; '), 'ITS region': s => s.region, Platform: s => s.platforms.join('; '), 'Sampled from': s => s.sampled.join('; '), Habitat: s => s.habitats.join('; '), Host: s => s.hosts.join('; '), Samples: s => s.samples, Runs: s => s.runs, 'Percent with coordinates': s => s.coordinates, 'Percent with date': s => s.dated, Status: s => STATUS[s.status]?.[0], 'First released': s => s.released };
  const text = [Object.keys(columns), ...listed.map(s => Object.values(columns).map(of => of(s)))].map(r => r.map(cell).join()).join('\n');
  const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(new Blob([text], { type: 'text/csv' })), download: 'datamine-studies-selected.csv' });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
}
