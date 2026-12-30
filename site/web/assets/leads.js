// The lists at the top of the Places page: species whose DNA turned up in a state or province where MycoMap has no specimen of them.
// /data/leads.json holds:
//   places   [name, country, species with a specimen from there, DNA samples, studies, molds and other fungi that DNA adds but nobody lists]: the
//            states and provinces of places.json, in its order, then other countries whole, with the name twice and the two-letter code at the end
//   paths    the outline of each state and province. Those of the other countries are in countries.js
//   species  [name, source of the name (1 MycoMap, 2 a GenBank type, 3 UNITE), names that fit as well, [[place, specimens]], specimens elsewhere, GBIF's number]
//   leads    one line each, as in COLUMN below, the best evidence first
//            onlyNeon is 1 when every study with 5 or more reads is a NEON site. Files made before NEON was added do not have it
//   mats     what was sampled
//   test     the percentages of the evidence test, in the order of the page
//   asof     {specimens, gbif}: the dates of those records
// /data/lead-studies.json holds the studies behind each lead, in the same order: {studies: [[ID, title]], leads: [[study, samples, study, samples, ...]]}.
// All NEON sites are one study here, with the ID of one of NEON's products and the sites in the title.
{
  const COLUMN = ['species', 'place', 'samples', 'studies', 'reads', 'regions', 'km', 'closest', 'mats', 'from', 'to', 'allStudies', 'gbifSpecimens', 'gbifSeen', 'alike', 'shared', 'onlyNeon'];
  const $ = (i) => document.getElementById(i),
    F = (v) => Number(v).toLocaleString('en-US'),
    E = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => '&#' + c.charCodeAt(0) + ';'),
    pl = (n, w, p) => `${F(n)} ${n === 1 ? w : p || w + 's'}`,
    list = (a) => (a.length < 2 ? a.join('') : a.slice(0, -1).join(', ') + ' and ' + a.at(-1)),
    fold = (s) =>
      s
        .normalize('NFD')
        .replace(/[\u0300-\u036f]/g, '')
        .toLowerCase(),
    day = (d) => new Date(`${d}T00:00Z`).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
  // A name in italics, except a provisional code.
  const italic = (n) => {
    const m = n.match(/^(\S+) (sp\. '.*|cf\..*|aff\..*)$/);
    return m ? `<i>${E(m[1])}</i> ${E(m[2])}` : `<i>${E(n)}</i>`;
  };
  const SOURCE = ['', 'MycoMap specimens', 'a GenBank type', 'UNITE'],
    TEST = ['One sample', 'Two or more samples, never 5 reads in one', 'One sample with 5 or more reads', 'Two or more such samples, one study', 'Two or three studies', 'Four or more studies'],
    START = 'Indiana',
    FEW = 12,
    MOST = 400,
    STUDIES = 10;
  let D,
    view = 'place',
    place = 0,
    species = 0,
    genus = '',
    sort = 'evidence',
    all = false,
    shown = [],
    studies;
  const whole = (i) => i >= D.paths.length, // a country listed whole
    drawn = (i) => !whole(i) || D.places[i][0] in COUNTRIES,
    known = (s) => s.held.length > 0 || s.elsewhere > 0,
    specimens = (s) => s.held.reduce((t, x) => t + x[1], 0) + s.elsewhere,
    fits = (l) =>
      l.studies >= +$('evidence').value && ({ new: l.gbifSpecimens === 0 && !l.gbifSeen, seen: l.gbifSpecimens > 0 || l.gbifSeen > 0 }[$('gbif').value] ?? true);
  /** The studies of every lead, fetched when first asked for. */
  const allStudies = () =>
    (studies ??= fetch('/data/lead-studies.json')
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .catch((e) => {
        studies = null;
        throw e;
      }));
  const studiesOf = (S, l) => {
    const a = S.leads[l.row];
    return Array.from({ length: a.length / 2 }, (_, i) => [...S.studies[a[2 * i]], a[2 * i + 1]]);
  };

  // ---------------------------------------------------------------- one lead

  const closest = (l) => {
    const s = D.species[l.species];
    if (!known(s)) return '<span class="tag">No MycoMap specimen anywhere</span>';
    return l.km >= 0 && l.closest ? `Closest MycoMap specimen: ${E(l.closest)}, ${F(l.km < 100 ? l.km : Math.round(l.km / 10) * 10)} km away.` : `${pl(specimens(s), 'MycoMap specimen')} elsewhere.`;
  };
  const alsoFits = (s) => (s.ties.length ? ` Also fits ${list(s.ties.slice(0, 3).map(italic))}${s.ties.length > 3 ? ' and others' : ''}.` : '');
  const inGbif = (l) => {
    const p = D.places[l.place][0];
    if (l.gbifSpecimens === -1) return 'Temporary name, so GBIF has nothing to compare.';
    if (l.gbifSpecimens === -2) return 'GBIF does not list this name.';
    if (l.gbifSpecimens === -3) return `GBIF was not checked for ${E(p)}, which it does not list as a country.`;
    if (!l.gbifSpecimens && !l.gbifSeen) return `<span class="tag new">No GBIF record from ${E(p)} either</span>`;
    const code = D.places[l.place][6],
      q = new URLSearchParams({ taxon_key: D.species[l.species].gbif, ...(code ? { country: code } : { state_province: p }) });
    return `<a href="https://www.gbif.org/occurrence/search?${E(q)}">GBIF</a> has ${list([l.gbifSpecimens && pl(l.gbifSpecimens, 'specimen record'), l.gbifSeen && pl(l.gbifSeen, 'observation')].filter(Boolean))} from ${E(p)}.`;
  };
  const line = (l, key, value, title, more = '') =>
    `<li><div class="t"><button type="button" data-${key}="${value}">${title}</button><span class="n">${pl(l.studies, 'study', 'studies')}, ${pl(l.samples, 'sample')}</span></div><p>${closest(l)}${more} ${inGbif(l)}${l.onlyNeon ? ' <span class="tag">Rests on NEON sites alone</span>' : ''}</p><details data-lead="${shown.push(l) - 1}"><summary>The evidence</summary><div></div></details></li>`;
  function evidence(details) {
    const l = shown[details.dataset.lead],
      box = details.querySelector('div');
    if (box.firstChild) return;
    const years = l.from && l.to ? `, collected ${l.from === l.to ? l.from : `${l.from} to ${l.to}`}` : '';
    box.innerHTML = `<p>${pl(l.reads, 'read')} in ${pl(l.samples, 'sample')}, from ${l.regions === 2 ? 'both ITS1 and ITS2' : 'one ITS region'}. The closest sequence is ${l.alike === 100 ? 'the same as' : `${l.alike}% like`} a named record.${l.shared ? ' It fits this name alone in fewer than two studies.' : ''}${l.mats.length ? ` Found in ${E(list(l.mats.map((i) => D.mats[i])))}${years}.` : ''}</p><div class="su">Loading the studies.</div>`;
    const put = box.querySelector('.su');
    allStudies()
      .then((S) => {
        const L = studiesOf(S, l),
          rest = L.length - STUDIES;
        put.innerHTML = `<h4>${L.length === 1 ? 'The study' : `${F(L.length)} studies`}${L.length > l.studies ? `, ${F(l.studies)} of them with 5 or more reads in a sample` : ''}</h4><ul>${L.map(([id, title, n], k) => `<li${k < STUDIES ? '' : ' hidden'}><a href="/studies/${encodeURIComponent(id)}">${E(title || 'No title given')}</a><span>${E(id)}, ${pl(n, 'sample')}</span></li>`).join('')}</ul>${rest > 0 ? `<button type="button" class="pill" aria-expanded="false">Show ${F(rest)} more</button>` : ''}`;
        const b = put.querySelector('button');
        if (b)
          b.onclick = () => {
            const open = b.getAttribute('aria-expanded') !== 'true';
            put.querySelectorAll('li').forEach((e, k) => (e.hidden = !open && k >= STUDIES));
            b.setAttribute('aria-expanded', open);
            b.textContent = open ? `Show ${STUDIES}` : `Show ${F(rest)} more`;
          };
      })
      .catch(() => {
        box.innerHTML = '<p>The studies did not load. Close this and open it again to retry.</p>';
        details.addEventListener('toggle', () => box.replaceChildren(), { once: true });
      });
  }

  // ---------------------------------------------------------------- the lists as CSV files

  const CSV = {
    species: (l, s) => s.name,
    state_or_province: (l) => (whole(l.place) ? '' : D.places[l.place][0]),
    country: (l) => D.places[l.place][1],
    name_from: (l, s) => SOURCE[s.source].replace(/^a /, ''),
    also_fits: (l, s) => s.ties.join('; '),
    percent_alike: (l) => l.alike,
    fits_another_name_equally: (l) => (l.shared ? 'yes' : 'no'),
    studies_with_5_reads: (l) => l.studies,
    studies: (l) => l.allStudies,
    rests_on_neon_alone: (l) => (l.onlyNeon ? 'yes' : 'no'),
    samples: (l) => l.samples,
    reads: (l) => l.reads,
    its_regions: (l) => l.regions,
    gbif_specimens_there: (l) => (l.gbifSpecimens < 0 ? '' : l.gbifSpecimens),
    gbif_observations_there: (l) => (l.gbifSpecimens < 0 ? '' : l.gbifSeen),
    gbif_note: (l) => ({ '-1': 'temporary name', '-2': 'name not in GBIF', '-3': 'place not checked in GBIF' })[l.gbifSpecimens] || '',
    mycomap_specimens_elsewhere: (l, s) => specimens(s),
    km_to_closest_specimen: (l) => (l.km < 0 ? '' : l.km),
    closest_specimen_place: (l) => l.closest,
    found_in: (l) => l.mats.map((i) => D.mats[i]).join('; '),
    first_year: (l) => l.from || '',
    last_year: (l) => l.to || '',
    study_ids: (l, s, S) => S.map((x) => x[0]).join('; '),
    study_titles: (l, s, S) => S.map((x) => x[1]).join('; '),
  };
  /** One cell. A leading = + @ or - could run as a formula in a spreadsheet, so it gets an apostrophe. */
  const cell = (v) => {
    let t = String(v ?? '');
    if (/^[=+@-]/.test(t)) t = `'${t}`;
    return /[",\r\n]/.test(t) ? `"${t.replaceAll('"', '""')}"` : t;
  };
  async function save(L, name, button) {
    const was = button.textContent;
    try {
      button.textContent = 'Preparing the file';
      const S = await allStudies(),
        rows = L.map((l) => {
          const s = D.species[l.species],
            T = studiesOf(S, l);
          return Object.values(CSV).map((f) => f(l, s, T));
        }),
        // The mark at the start tells Excel that names like Québec are in UTF-8.
        text = '\ufeff' + [Object.keys(CSV), ...rows].map((r) => r.map(cell).join(',')).join('\r\n'),
        a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(new Blob([text], { type: 'text/csv' })), download: name });
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1e4);
      button.textContent = was;
    } catch {
      button.textContent = 'The file did not load. Try again';
      setTimeout(() => (button.textContent = was), 4000);
    }
  }
  const downloads = (n) =>
    n ? `<div class="dl"><button type="button" class="pill" id="these">Download this list (${pl(n, 'row')}, CSV)</button><button type="button" class="pill" id="every">Download every place (CSV)</button></div>` : '';
  function wireDownloads(L, name) {
    if (!L.length) return;
    const slug = (t) => fold(t).replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, ''),
      choice = `${{ 1: 'with-1-study', 2: 'with-2-studies', 4: 'with-4-studies' }[$('evidence').value]}${{ new: '-no-gbif', seen: '-in-gbif' }[$('gbif').value] || ''}`;
    $('these').onclick = (e) => save(L, `datamine-new-places-${slug(name)}-${choice}.csv`, e.target);
    $('every').onclick = (e) => save(D.leads.filter(fits), `datamine-new-places-all-${choice}.csv`, e.target);
  }

  // ---------------------------------------------------------------- the map and the lists

  const shade = (v, most) => {
    const t = Math.sqrt(v / most),
      from = [239, 229, 214],
      to = [63, 110, 15];
    return `rgb(${from.map((x, i) => Math.round(x + (to[i] - x) * t))})`;
  };
  const paint = (color, says, on = -1) =>
    $('map').querySelectorAll('[data-i]').forEach((e) => {
      const i = +e.dataset.i;
      e.style.fill = color(i);
      e.classList.toggle('on', i === on);
      e.firstChild.textContent = `${D.places[i][0]}: ${says(i)}`;
    });
  const rows = (L, f) =>
    `<ul class="ls">${L.slice(0, all ? MOST : FEW)
      .map(f)
      .join('')}</ul>${L.length > FEW ? `<p><button type="button" class="pill" id="leads-more">${all ? 'Show fewer' : `Show ${L.length > MOST ? `the first ${MOST}` : `all ${F(L.length)}`}`}</button></p>` : ''}`;
  const options = (O, now) => O.map(([v, t]) => `<option value="${E(v)}"${v === now ? ' selected' : ''}>${E(t)}</option>`).join('');
  const SORT = {
    evidence: ['Most studies', (L) => L],
    near: ['Closest known specimen', (L) => L.toSorted((a, b) => (a.km < 0 ? 1e9 : a.km) - (b.km < 0 ? 1e9 : b.km))],
    far: ['Farthest from a specimen', (L) => L.toSorted((a, b) => b.km - a.km)],
    none: ['Only those with no specimen', (L) => L.filter((l) => !known(D.species[l.species]))],
    name: ['Name', (L) => L.toSorted((a, b) => D.species[a.species].name.localeCompare(D.species[b.species].name))],
  };
  function drawPlace() {
    const count = D.places.map(() => 0);
    for (const l of D.leads) if (fits(l)) count[l.place]++;
    const most = Math.max(...count.filter((_, i) => drawn(i))) || 1,
      [name, , held, samples, from, others] = D.places[place],
      here = D.leads.filter((l) => l.place === place && fits(l)),
      elsewhere = here.filter((l) => known(D.species[l.species])).length,
      genusOf = (l) => D.species[l.species].name.split(' ')[0],
      genera = [...new Set(here.map(genusOf))].sort();
    if (!genera.includes(genus)) genus = '';
    const L = SORT[sort][1](here.filter((l) => !genus || genusOf(l) === genus));
    paint(
      (i) => (count[i] ? shade(count[i], most) : '#f3ede4'),
      (i) => pl(count[i], 'lead'),
      place,
    );
    $('key').innerHTML =
      `<span><i style="background:${shade(most * 0.02, most)}"></i>Few leads</span><span><i style="background:${shade(most, most)}"></i>Most leads, ${F(most)}</span><span>Places with more samples and fewer specimens get more leads.${drawn(place) ? '' : ` ${E(D.places[place][0])} is not on this map.`}</span>`;
    $('card').innerHTML =
      `<h2>New for ${E(name)}</h2><div class="tri"><div><b>${F(elsewhere)}</b>known from MycoMap specimens elsewhere</div><div><b>${F(here.length - elsewhere)}</b>with no placed MycoMap specimen</div><div><b>${F(held)}</b>species already have a specimen from here</div></div><p class="small">Out of ${pl(samples, 'DNA sample')} in ${pl(from, 'study', 'studies')}.${others ? ` DNA also adds ${pl(others, 'mold, yeast or other fungus', 'molds, yeasts and other fungi')}, not listed.` : ''}</p>
<div class="bar"><label for="leads-genus">Genus<select id="leads-genus">${options([['', 'All'], ...genera.map((g) => [g, g])], genus)}</select></label><label for="leads-sort">Show first<select id="leads-sort">${options(
        Object.entries(SORT).map(([k, v]) => [k, v[0]]),
        sort,
      )}</select></label></div>${downloads(L.length)}` +
      (L.length
        ? rows(L, (l) => {
            const s = D.species[l.species];
            return line(l, 'species', l.species, italic(s.name), `${s.source > 1 ? ` Name from ${SOURCE[s.source]}.` : ''}${alsoFits(s)}`);
          })
        : `<p>No leads here with this choice.${samples ? '' : ' DataMine has no samples from this place yet.'}</p>`);
    wireDownloads(L, genus ? `${name} ${genus}` : name);
    const choose = (id, set) =>
      ($(id).onchange = (e) => {
        set(e.target.value);
        all = false;
        draw();
        $(id).focus();
      });
    choose('leads-genus', (v) => (genus = v));
    choose('leads-sort', (v) => (sort = v));
  }
  function drawSpecies() {
    const s = D.species[species],
      L = D.leads.filter((l) => l.species === species && fits(l)),
      held = new Map(s.held),
      found = new Map(L.map((l) => [l.place, l])),
      total = specimens(s),
      where = s.held.slice(0, 4).map((x) => D.places[x[0]][0]);
    paint(
      (i) => (found.has(i) ? '#d9822b' : held.has(i) ? '#4f7a16' : '#efe5d6'),
      (i) => (found.has(i) ? `DNA in ${pl(found.get(i).studies, 'study', 'studies')}, no specimen` : held.has(i) ? pl(held.get(i), 'MycoMap specimen') : 'neither'),
    );
    $('key').innerHTML =
      '<span><i style="background:#d9822b"></i>DNA, no specimen</span><span><i style="background:#4f7a16"></i>MycoMap specimen</span><span><i style="background:#efe5d6"></i>Neither shown, which is not proof of absence</span>';
    $('card').innerHTML =
      `<h2>${italic(s.name)}</h2><p class="small">${total ? `${pl(total, 'MycoMap specimen')}${where.length ? `, from ${E(list(where))}${s.held.length > 4 ? ` and ${pl(s.held.length - 4, 'more place')}` : ''}` : ', from outside the Americas, Oceania and Antarctica'}.` : 'No MycoMap specimen with a place.'} Name from ${SOURCE[s.source]}.${alsoFits(s)}</p><h3>${L.length ? `DNA in ${pl(L.length, 'place')} without a specimen` : 'No new places with this choice of evidence'}</h3>${downloads(L.length)}` +
      rows(L, (l) => line(l, 'place', l.place, E(D.places[l.place][0])));
    wireDownloads(L, s.name);
  }
  function draw() {
    const byPlace = view === 'place';
    shown = [];
    $('by-place').setAttribute('aria-pressed', byPlace);
    $('by-species').setAttribute('aria-pressed', !byPlace);
    $('lead-place').closest('.ac').hidden = !byPlace;
    $('lead-species').closest('.ac').hidden = byPlace;
    byPlace ? drawPlace() : drawSpecies();
    if ($('leads-more'))
      $('leads-more').onclick = () => {
        all = !all;
        draw();
      };
    const at = D.places[place][0];
    keepInAddress({
      state: byPlace && at !== START ? at : '',
      species: byPlace ? '' : D.species[species].name,
      evidence: $('evidence').value === '2' ? '' : $('evidence').value,
      gbif: $('gbif').value,
    });
  }
  function go(to) {
    view = to;
    all = false;
    for (const [id, name] of [
      ['lead-place', D.places[place][0]],
      ['lead-species', D.species[species].name],
    ]) {
      $(id).value = name;
      $(id).parentNode.querySelector('.x').hidden = false;
    }
    draw();
    if ($('card').getBoundingClientRect().top < 0) $('top').scrollIntoView();
  }
  /** Sets the lists to what the address asks for. Unknown values are left alone. Says whether it named a place or a species. */
  function recall() {
    const q = new URLSearchParams(location.hash.slice(1)),
      p = D.places.findIndex((x) => x[0] === q.get('state')),
      s = D.species.findIndex((x) => x.name === q.get('species'));
    if (['1', '4'].includes(q.get('evidence'))) $('evidence').value = q.get('evidence');
    if (['new', 'seen'].includes(q.get('gbif'))) $('gbif').value = q.get('gbif');
    if (p >= 0) [view, place, genus] = ['place', p, ''];
    else if (s >= 0) [view, species] = ['species', s];
    return p >= 0 || s >= 0;
  }

  fetch('/data/leads.json')
    .then((r) => (r.ok ? r.json() : Promise.reject()))
    .then((d) => {
      D = {
        ...d,
        species: d.species.map(([name, source, ties, held, elsewhere, gbif]) => ({ name, source, ties, held, elsewhere, gbif })),
        leads: d.leads.map((l, row) => Object.assign(Object.fromEntries(COLUMN.map((c, i) => [c, l[i]])), { row })),
      };
      const good = D.leads.filter((l) => l.studies >= 2),
        placed = good.filter((l) => known(D.species[l.species])),
        times = new Map();
      for (const l of good) times.set(l.species, (times.get(l.species) || 0) + 1);
      $('lead').textContent =
        `${F(new Set(placed.map((l) => l.species)).size)} species names on MycoMap specimens also match DNA from soil, wood, roots and leaves in places where MycoMap has no specimen of them, ${F(placed.length)} new places in all. Each is a lead to go and check, not a confirmed record.`;
      $('asof').textContent = `MycoMap’s specimens are those of ${day(d.asof.specimens)}, and GBIF’s records those of ${day(d.asof.gbif)}. A specimen added since may already confirm a lead.`;
      $('test').innerHTML = TEST.map((t, i) => `<div class="ev"><span>${t}</span><i class="${i > 3 ? 'w' : 'b'}" style="width:${d.test[i]}%"></i><span>${d.test[i]}%</span></div>`).join('');
      for (const p of D.places) leadPlaces.add(p[0]);
      document.dispatchEvent(new Event('leads'));
      const shape = (p, i) => `<path d="${p}" data-i="${i}"><title></title></path>`,
        listed = new Map(D.places.map((p, i) => [p[0], i]).slice(D.paths.length)),
        lands = Object.entries(COUNTRIES);
      $('map').innerHTML =
        lands.map(([name, p]) => (listed.has(name) ? shape(p, listed.get(name)) : `<path class="land" d="${p}"><title>${E(name)}: no leads</title></path>`)).join('') + d.paths.map(shape).join('');
      // An island too small to see or to pick gets a dot, which zooming in shrinks.
      for (const e of $('map').querySelectorAll('[data-i]')) {
        const { x, y, width, height } = e.getBBox();
        if (Math.max(width, height) < 9 && whole(+e.dataset.i)) $('map').insertAdjacentHTML('beforeend', `<circle cx="${x + width / 2}" cy="${y + height / 2}" r="6" data-i="${e.dataset.i}"><title></title></circle>`);
      }
      zoomMap($('map'));
      // The dots are small on a phone, so a tap in the sea picks the closest one within a finger's width.
      const nearestDot = (e) =>
        [...$('map').querySelectorAll('circle')]
          .map((c) => {
            const r = c.getBoundingClientRect();
            return [Math.hypot(r.x + r.width / 2 - e.clientX, r.y + r.height / 2 - e.clientY), c];
          })
          .filter(([away]) => away < 22)
          .sort((x, y) => x[0] - y[0])[0]?.[1];
      $('map').onclick = (e) => {
        const p = e.target.closest('[data-i]') || nearestDot(e);
        if (!p) return;
        [place, genus] = [+p.dataset.i, ''];
        go('place');
      };
      $('card').addEventListener('click', (e) => {
        const b = e.target.closest('[data-species],[data-place]');
        if (!b) return;
        if (b.dataset.species) {
          species = +b.dataset.species;
          go('species');
        } else {
          [place, genus] = [+b.dataset.place, ''];
          go('place');
        }
      });
      $('card').addEventListener('toggle', (e) => e.target.open && e.target.dataset.lead && evidence(e.target), true);
      complete(
        'lead-place',
        (q) =>
          D.places
            .filter((p) => fold(p[0]).startsWith(fold(q)))
            .map((p) => [p[0], p[0] === p[1] ? 'Country or territory' : p[1]])
            .sort((a, b) => a[0].localeCompare(b[0])),
        (v) => {
          const i = D.places.findIndex((p) => p[0] === v);
          if (i < 0 || i === place) return; // leaving the box says it again, and a new list would swallow the click that did so
          [place, genus, all] = [i, '', false];
          draw();
        },
      );
      complete(
        'lead-species',
        (q) => {
          const some = [];
          for (let i = 0; i < D.species.length && some.length < 40; i++) if (fold(D.species[i].name).startsWith(fold(q))) some.push([D.species[i].name, pl(times.get(i) || 0, 'new place')]);
          return some;
        },
        (v) => {
          const i = D.species.findIndex((s) => s.name === v);
          if (i < 0 || i === species) return;
          [species, all] = [i, false];
          draw();
        },
      );
      place = Math.max(
        D.places.findIndex((p) => p[0] === START),
        0,
      );
      species = D.leads[0].species;
      recall();
      go(view);
      $('by-place').onclick = () => go('place');
      $('by-species').onclick = () => go('species');
      $('evidence').onchange = $('gbif').onchange = () => {
        all = false;
        draw();
      };
      // A link in the table of states asks for its place in the address.
      addEventListener('hashchange', () => {
        if (!recall()) return;
        go(view);
        $('top').scrollIntoView();
      });
    })
    .catch((e) => {
      console.error(e);
      $('lead').textContent = 'These lists did not load. Reload the page to try again.';
      for (const i of ['lead-choices', 'lead-lists', 'trust']) $(i).hidden = true;
    });
}
