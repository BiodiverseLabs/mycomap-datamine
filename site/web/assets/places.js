{
  const $ = (i) => document.getElementById(i),
    F = (v) => Number(v).toLocaleString('en-US'),
    E = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => '&#' + c.charCodeAt(0) + ';');
  const pl = (n, w, p) => `${F(n)} ${n === 1 ? w : p || w + 's'}`,
    pc = (v) => (v && v < 0.01 ? '<1%' : Math.round(100 * v) + '%');
  const NOUN = ['soil', 'root', 'leaf', 'wood and stem', 'litter', 'seed, fruit and flower', 'animal', 'water and sediment', 'air', 'unlabelled'];
  const BN = {
      'Boreal Forests/Taiga': 'Boreal forest',
      'Deserts & Xeric Shrublands': 'Desert and dry shrubland',
      'Flooded Grasslands & Savannas': 'Flooded grassland',
      'Mediterranean Forests, Woodlands & Scrub': 'Mediterranean woodland and scrub',
      'N/A': 'Rock and ice',
      'Temperate Broadleaf & Mixed Forests': 'Temperate broadleaf and mixed forest',
      'Temperate Conifer Forests': 'Temperate conifer forest',
      'Temperate Grasslands, Savannas & Shrublands': 'Temperate grassland and shrubland',
      'Tropical & Subtropical Coniferous Forests': 'Tropical conifer forest',
      'Tropical & Subtropical Dry Broadleaf Forests': 'Tropical dry forest',
      'Tropical & Subtropical Grasslands, Savannas & Shrublands': 'Tropical grassland and shrubland',
      'Tropical & Subtropical Moist Broadleaf Forests': 'Tropical moist forest',
    },
    bn = (b) => BN[b] || b;
  const BY_STATE = ['USA', 'Canada', 'Mexico'], // the other countries are one row each, with the name twice
    OTHERS = 'Other countries and territories';
  let D,
    country = 'USA',
    all = false;
  const mat = () => +$('mat').value;
  function biomes() {
    const m = mat(),
      w = NOUN[m],
      bio = {};
    D.land.forEach((v, b) => (bio[b] = { land: v, sm: 0, si: 0 }));
    for (const [, , b, v] of D.sites) {
      const n = v.find((q) => q[0] === m)?.[1];
      if (n && bio[b]) {
        bio[b].sm += n;
        bio[b].si++;
      }
    }
    const per = (v) => (1e5 * v.si) / v.land,
      L = Object.entries(bio)
        .map(([b, v]) => [D.biomes[b], v])
        .filter((b) => b[1].land > 5e4)
        .sort((a, b) => per(b[1]) - per(a[1])),
      mx = Math.max(...L.map((b) => per(b[1]))) || 1,
      dn = (x) => (!x ? '0' : x < 0.1 ? '<0.1' : x < 10 ? x.toFixed(1) : F(Math.round(x)));
    $('bs').textContent =
      `Sites with ${w} samples for every 100,000 km² of land, an area about the size of Kentucky. The highest density of mapped sites comes first. These are the biomes of the USA, Canada and Mexico. It does not say how evenly the sites are spread.`;
    $('bl').innerHTML = L.map(
      ([b, v]) =>
        `<div class="bi"><span>${E(bn(b))}<small>${(v.land / 1e6).toFixed(1)} million km²</small></span><div class="t" aria-hidden="true"><i class="w" style="width:${(100 * per(v)) / mx}%"></i></div><span>${dn(per(v))}<small>${pl(v.si, 'site')}, ${pl(v.sm, 'sample')}</small></span></div>`,
    ).join('');
  }
  /** Keeps the genus and its place in the address, beside what leads.js keeps there, so that the view can be shared and survives a reload. */
  function remember() {
    const usual = genus === 'Psathyrella' && place === 'Indiana';
    keepInAddress({ genus: usual ? '' : genus || 'any', place: usual ? '' : place || 'any' });
  }
  function states() {
    const m = mat(),
      q = $('find').value.trim().toLowerCase(),
      L = D.states.filter((s) => (q ? s[1].toLowerCase().includes(q) : country === OTHERS ? !BY_STATE.includes(s[0]) : s[0] === country));
    for (const b of $('cc').children) b.setAttribute('aria-pressed', !q && b.dataset.c === country);
    $('mh').textContent = D.mats[m];
    const V = all || q ? L : L.slice(0, 10);
    $('tb').innerHTML =
      V.map(
        (s) =>
          `<tr><td>${leadPlaces.has(s[1]) ? `<a href="#${E(new URLSearchParams({ state: s[1] }))}">${E(s[1])}</a>` : E(s[1])}</td><td class="r" data-l="Samples">${F(s[2])}</td><td class="r" data-l="${E(D.mats[m])}">${F(s[4][m])}</td><td class="r" data-l="Studies"><a href="/studies#${E(new URLSearchParams({ place: s[1] }))}" aria-label="${pl(s[3], 'study', 'studies')} in ${E(s[1])}">${F(s[3])}</a></td><td class="r" data-l="Sites with coordinates">${F(s[5])}</td></tr>`,
      ).join('') || '<tr><td colspan="5">No sampled place has that name.</td></tr>';
    $('more').hidden = q || L.length <= 10;
    $('more').textContent = all ? 'Show the top 10' : `Show all ${L.length}`;
  }
  let GEN,
    genus = 'Psathyrella',
    place = 'Indiana';
  const DNA = { places: [], genera: {} }, // the species that DNA adds; an edition made without them shows the specimens alone
    shards = {};
  const asked = new URLSearchParams(location.hash.slice(1)),
    given = (k, was) => (asked.get(k) === 'any' ? '' : asked.get(k) || (asked.get('genus') ? '' : was));
  [genus, place] = [given('genus', genus), given('place', place)];
  const SOURCE = ['MycoMap specimen', 'GenBank type', 'UNITE'],
    isCode = (n) => n.startsWith("sp. '"),
    called = (n) => (isCode(n) ? `<i>${E(genus)}</i> ${E(n)}` : `<i>${E(genus + ' ' + n)}</i>`),
    // Genera with the same first two letters share a file, which is fetched once.
    shard = (kind) => (shards[kind + genus.slice(0, 2)] ??= fetch(`/data/place-names/${kind}/${genus.slice(0, 2)}.json`).then((r) => (r.ok ? r.json() : r.status === 404 ? {} : Promise.reject())));
  const box = Object.assign(document.createElement('dialog'), { className: 'seqs' });
  box.setAttribute('aria-labelledby', 'seqs-t');
  box.addEventListener('click', (e) => (e.target === box || e.target.closest('.x')) && box.close());
  document.body.append(box);
  const show = (title, body) => {
    box.innerHTML = `<div><button type="button" class="x" aria-label="Close">×</button><h2 id="seqs-t">${title}</h2>${body}</div>`;
    box.showModal();
    box.scrollTop = 0;
  };
  const sequence = (id, region) => `<a href="/sequences/${id}?region=ITS${region}">${id.slice(0, 12)}</a>`;
  // A whole name in italics, except a provisional code.
  const named = (n) => {
    const [g, ...rest] = n.split(' ');
    return isCode(rest.join(' ')) ? `<i>${E(g)}</i> ${E(rest.join(' '))}` : `<i>${E(n)}</i>`;
  };
  const others = (names, more) => {
    const some = [...names.map(named), ...(more ? [`${F(more)} more`] : [])];
    return some.length > 1 ? `${some.slice(0, -1).join(', ')} or ${some.at(-1)}` : some[0];
  };
  function species() {
    if (!GEN || !D) return;
    remember();
    const of = genus,
      where = place;
    if (!genus || !(genus in DNA.genera)) return listed();
    shard('names')
      .then((f) => of === genus && where === place && listed(f[genus]))
      .catch(() => of === genus && where === place && listed({}, true));
  }
  function listed(dna = {}, failed) {
    const spec = GEN.genera[genus] || {},
      P = GEN.places.findIndex((p) => p[1] === place),
      Q = place ? DNA.places.findIndex((p) => p[1] === place) : -1,
      st = D.states.find((s) => s[1] === place),
      where = place || 'the Americas, Oceania and Antarctica',
      known = !place || P >= 0 || Q >= 0 || st,
      held = GEN.genera[genus] || genus in DNA.genera;
    $('gn').innerHTML =
      `<p>${st ? `DataMine has ${pl(st[2], 'outdoor sample')} cataloged from ${E(place)}, in ${pl(st[3], 'study', 'studies')}. ` : ''}Each sequence found in at least two samples takes the name of its closest match, if they are at least 99.2% alike: MycoMap’s specimens first, then GenBank’s type specimens, then UNITE.</p><p>These names are provisional. They are closest matches, not identifications, and will be replaced when DataMine has its own taxonomy. Some species share the same ITS, and some names in UNITE are wrong.</p>` +
      (genus in DNA.genera && known ? `<p><button type="button" class="pill" id="ge">Everything not named to species</button></p>` : '');
    if (!genus || !held || !known) {
      $('gr').innerHTML =
        `<h3>${!genus ? 'Pick a genus to start' : !held ? `No genus called ${E(genus)} here` : `No place called ${E(place)} here`}</h3><p>${!genus ? 'Try Psathyrella, Amanita or Inocybe.' : !held ? `Neither MycoMap’s specimens nor the DNA found in the Americas, Oceania and Antarctica so far has that genus name. Check the spelling, or pick from the suggestions.` : 'Pick a place from the suggestions, or clear the box for all of the Americas, Oceania and Antarctica.'}</p>`;
      return;
    }
    const all = new Map();
    for (const [n, a] of Object.entries(spec)) {
      const c = a.reduce((t, [p, c]) => t + (!place || p === P ? c : 0), 0);
      if (c) all.set(n, { n, c, s: 0 });
    }
    for (const [n, a] of place && Q < 0 ? [] : Object.entries(dna)) {
      const r = a.find((r) => r[0] === Q);
      if (r) all.set(n, { ...(all.get(n) || { n, c: 0 }), s: r[1], studies: r[2], source: r[3], asvs: r[4], ids: r[5], unsure: r[6], or: r[7], more: r[8] });
    }
    const L = [...all.values()].sort((a, b) => b.c - a.c || b.s - a.s || a.n.localeCompare(b.n)),
      added = L.filter((s) => !s.c),
      both = L.filter((s) => s.c && s.s).length,
      code = L.filter((s) => isCode(s.n)).length,
      tot = L.reduce((t, s) => t + s.c, 0),
      late = failed ? ' The names from DNA did not load. Reload the page to try again.' : '';
    if ($('ge')) $('ge').onclick = everythingElse;
    if (!L.length) {
      $('gr').innerHTML = `<h3>No species names of <i>${E(genus)}</i> matched in ${E(where)} so far</h3><p>It could still be there and not found yet.${late}</p>`;
      return;
    }
    $('gr').innerHTML =
      `<h3>${pl(L.length, 'species name')} of <i>${E(genus)}</i> matched in ${E(where)} so far</h3><p>${[
        tot ? `${F(L.length - added.length)} from ${pl(tot, 'sequenced specimen')}${both ? `, ${F(both)} of them also found as DNA in samples` : ''}.` : '',
        added.length ? `${F(added.length)} ${tot ? 'more ' : ''}only from DNA in samples, by closest match.` : '',
        code ? `${F(code)} ${code === 1 ? 'has a temporary code name' : 'have temporary code names'}.` : '',
      ].join(' ')}${late}</p>
<table class="names"><thead><tr><th>Species name</th><th class="r">Specimens</th><th class="r">DNA samples</th></tr></thead><tbody>${L.slice(0, GEN.all ? 1e4 : 24)
        .map(
          (s, i) =>
            `<tr><td>${called(s.n)}${!s.c && s.unsure === s.s ? `<small>or ${others(s.or, s.more)}</small>` : ''}${s.s && !s.c ? `<small>${s.source ? `Name from ${s.source === 1 ? 'a ' : ''}${SOURCE[s.source]}` : 'Name from a MycoMap specimen elsewhere'}</small>` : ''}</td><td class="r">${s.c ? F(s.c) : '–'}</td><td class="r">${s.s ? `<button type="button" class="link" data-i="${i}" aria-label="${pl(s.s, 'sample')} with ${E(genus + ' ' + s.n)}: show the sequences">${F(s.s)}</button>` : '–'}</td></tr>`,
        )
        .join('')}</tbody></table>${L.length > 24 ? `<p><button type="button" class="pill" id="gm">${GEN.all ? 'Show fewer' : `Show all ${F(L.length)}`}</button></p>` : ''}${asvs(L, where)}`;
    $('gr')
      .querySelectorAll('[data-i]')
      .forEach((b) => (b.onclick = () => found(L[b.dataset.i], where)));
    if ($('gv'))
      $('gv').onclick = () => {
        GEN.asvs = !GEN.asvs;
        species();
      };
    if ($('gm'))
      $('gm').onclick = () => {
        GEN.all = !GEN.all;
        species();
      };
  }
  /** The names that exact sequences have as their closest match, one line each, those in the most studies first. A sample or study counts once for a name. */
  function asvs(L, where) {
    const list = L.map((s, i) => [s, i])
        .filter(([s]) => s.asvs)
        .sort(([a], [b]) => b.studies - a.studies || b.s - a.s || a.n.localeCompare(b.n)),
      total = list.reduce((t, [s]) => t + s.asvs, 0);
    if (!total) return '';
    return `<h3 class="asvs">${pl(total, 'exact sequence')} of <i>${E(genus)}</i> in ${E(where)}</h3><p>Sequences that differ by one base count as two. Those with the same closest name, 99.2% alike or more, share a line. A sample or study with several of them counts once. Pick a number of sequences to see them.</p>
<table class="names"><thead><tr><th>Closest name</th><th class="r">Exact sequences</th><th class="r">Samples</th><th class="r">Studies${place ? ' here' : ''}</th></tr></thead><tbody>${list
      .slice(0, GEN.asvs ? 1e4 : 12)
      .map(([s, i]) => `<tr><td>${called(s.n)}</td><td class="r"><button type="button" class="link" data-i="${i}" aria-label="${pl(s.asvs, 'exact sequence')} closest to ${E(genus + ' ' + s.n)}: show them">${F(s.asvs)}</button></td><td class="r">${F(s.s)}</td><td class="r">${F(s.studies)}</td></tr>`)
      .join('')}</tbody></table>${list.length > 12 ? `<p><button type="button" class="pill" id="gv">${GEN.asvs ? 'Show fewer names' : `Show all ${F(list.length)} names`}</button></p>` : ''}`;
  }
  /** The sequences behind the DNA count of a name. */
  function found(s, where) {
    show(
      `${called(s.n)} as DNA in ${E(where)}`,
      `<p>In ${pl(s.s, 'sample')} from ${pl(s.studies, 'study', 'studies')}, by closest match at 99.2% or more. The name comes from ${s.source === 2 ? 'UNITE' : `a ${SOURCE[s.source]}`}.${s.unsure ? ` In ${s.unsure === s.s ? 'all of these samples' : `${F(s.unsure)} of these samples`}, the DNA is just as close to ${others(s.or, s.more)}. It counts as one name here.` : ''}</p>
<table class="names"><thead><tr><th>${s.ids.length < s.asvs ? `Exact sequences in the most studies, of ${F(s.asvs)}` : 'Exact sequence'}</th><th class="r">Alike</th><th class="r">${place ? 'Studies here' : 'Studies, anywhere'}</th></tr></thead><tbody>${s.ids.map(([id, region, n, samples, alike]) => `<tr><td>${sequence(id, region)}<small>ITS${region}, ${pl(samples, 'sample')}</small></td><td class="r">${alike.toFixed(1)}%</td><td class="r">${F(n)}</td></tr>`).join('')}</tbody></table>`,
    );
  }
  /** What stays out of the count: sequences whose closest match is named only to genus, or is less than 99.2% alike. */
  function everythingElse() {
    const of = genus,
      where = place || 'the Americas, Oceania and Antarctica',
      Q = place ? DNA.places.findIndex((p) => p[1] === place) : -1;
    shard('others')
      .then((f) => {
        const [, n, only, list] = f[of]?.find((r) => r[0] === Q) || [Q, 0, 0, []],
          title = `<i>${E(of)}</i> in ${E(where)}, not named to species`;
        if (!n || (place && Q < 0)) return show(title, '<p>No such sequences so far.</p>');
        show(
          title,
          `<p>${pl(n, 'sequence')} found in two or more studies ${n === 1 ? 'has' : 'have'} <i>${E(of)}</i> as the closest match and ${n === 1 ? 'is' : 'are'} not in the count of species names. ${only ? `${F(only)} match${only === 1 ? 'es' : ''} a specimen named only to genus. ` : ''}${n - only ? `${F(n - only)} ${n - only === 1 ? 'is' : 'are'} 95% to 99.2% like the closest name: ${n - only === 1 ? 'it may be a species' : 'they may be species'} without a name here, or variants of a named one.` : ''} One species can have many sequences, so this is not a number of species.</p>
<table class="names"><thead><tr><th>${list.length < n ? 'Those in the most studies' : 'Sequence'}</th><th>Closest name</th><th class="r">Studies${place ? ' here' : ''}</th></tr></thead><tbody>${list.map(([id, region, samples, studies, name, alike]) => `<tr><td>${sequence(id, region)}<small>ITS${region}, ${pl(samples, 'sample')}</small></td><td>${named(name)}<small>${alike.toFixed(1)}% alike</small></td><td class="r">${F(studies)}</td></tr>`).join('')}</tbody></table>`,
        );
      })
      .catch(() => show('This list did not load', '<p>Try again in a moment.</p>'));
  }
  Promise.all([
    fetch('/data/place-genera.json').then((r) => {
      if (!r.ok) throw 0;
      return r.json();
    }),
    fetch('/data/place-names/index.json')
      .then((r) => (r.ok ? r.json() : null))
      .catch(() => null),
  ])
    .then(([g, dna]) => {
      GEN = g;
      Object.assign(DNA, dna);
      const ks = [...new Set([...Object.keys(g.genera), ...Object.keys(DNA.genera)])].sort(),
        fold = (s) =>
          s
            .normalize('NFD')
            .replace(/[\u0300-\u036f]/g, '')
            .toLowerCase();
      const T = { US: 'State', MX: 'State', CA: 'Province', USA: 'State', Mexico: 'State', Canada: 'Province' },
        terr = ['Yukon', 'Nunavut', 'Northwest Territories'];
      const pls = () => {
        const m = new Map(g.places.map((p) => [p[1], T[p[0]] || 'Country']));
        for (const s of [...(D?.states || []), ...DNA.places]) if (!m.has(s[1])) m.set(s[1], T[s[0]] || 'Country');
        return [...m].map(([n, t]) => [n, terr.includes(n) ? 'Territory' : n === 'District of Columbia' ? 'District' : t]).sort((a, b) => a[0].localeCompare(b[0]));
      };
      complete(
        'genus',
        (q) =>
          ks
            .filter((k) => k.toLowerCase().startsWith(q))
            .slice(0, 20)
            .map((k) => [k, 'Genus']),
        (v) => {
          genus = v;
          g.all = false;
          species();
        },
      );
      complete(
        'place',
        (q) => pls().filter((p) => fold(p[0]).startsWith(fold(q))),
        (v) => {
          place = v;
          g.all = false;
          species();
        },
      );
      if (!$('genus').value) $('genus').value = genus;
      if (!$('place').value) $('place').value = place;
      for (const i of ['genus', 'place']) $(i).dispatchEvent(new Event('change'));
      species();
      if (asked.get('genus') && !asked.get('state')) $('species').scrollIntoView();
    })
    .catch(() => {
      $('gr').textContent = 'The species data did not load. Reload the page to try again.';
    });
  // Expected exact sequences against samples, for each part of the ITS and sample type: {ITS2: {soil: {r: {2: {n, st, y, last, once}, 5: ...}}}}. The keys
  // under r are the fewest reads in a sample that count, y holds the sequences at 0 to 30 thirtieths of n samples.
  const TAKEN = {
    soil: ['Soil', 'soil samples'],
    rhizosphere: ['Rhizosphere soil', 'rhizosphere samples'],
    root: ['Roots', 'root samples'],
    leaf: ['Leaves', 'leaf samples'],
    stem: ['Stems and bark', 'stem and bark samples'],
    litter: ['Litter', 'litter samples'],
    wood: ['Dead wood and wood', 'wood samples'],
    air: ['Air', 'air samples'],
    all: ['All outdoor samples', 'outdoor samples of every kind'],
  };
  fetch('/data/accumulation.json')
    .then((r) => r.json())
    .then((C) => {
      if (!C.ITS2?.soil) throw 0;
      const s = $('cv'),
        about = (v) => (v >= 1e6 ? `${(v / 1e6).toFixed(1).replace(/\.0$/, '')} million` : F(v >= 1e4 ? Math.round(v / 1e3) * 1e3 : Math.round(v / 100) * 100)),
        // The round step that gives at most 5 lines.
        step = (m) => [1, 2, 5, 10, 20].map((k) => k * 10 ** Math.floor(Math.log10(m / 5))).find((k) => m / k <= 5),
        marks = (m, d) => Array.from({ length: Math.floor(m / d + 1e-9) + 1 }, (_, i) => i * d);
      let on = null; // the thirtieth the reader points at
      $('cm').innerHTML = Object.entries(TAKEN)
        .filter(([k]) => C.ITS2[k])
        .map(([k, v]) => `<option value="${k}">${v[0]}</option>`)
        .join('');
      const curve = () => {
        const k = $('cm').value,
          g = $('cg').value,
          a = C[g][k].r[2],
          b = C[g][k].r[5],
          W = s.clientWidth,
          H = 340,
          l = 58,
          r = 16,
          t = 34,
          low = 44,
          dy = step(a.y[30] * 1.08),
          top = Math.ceil((a.y[30] * 1.08) / dy) * dy,
          X = (v) => l + ((W - l - r) * v) / a.n,
          Y = (v) => H - low - ((H - low - t) * v) / top,
          tx = (x, y, v, an = 'middle', c = '#e2d5c8') => `<text x="${x}" y="${y}" text-anchor="${an}" fill="${c}" font-size="14">${v}</text>`,
          short = (v) => (top >= 1e6 && v ? `${(v / 1e6).toFixed(dy < 1e6 ? 1 : 0)}M` : F(v)),
          line = (q, look) => `<path d="${q.y.map((v, i) => `${i ? 'L' : 'M'}${X((q.n * i) / 30).toFixed(1)} ${Y(v).toFixed(1)}`).join('')}" fill="none" ${look}/>`,
          x = X((a.n * on) / 30);
        $('ct').textContent =
          `Two DNA sequences one base apart count as two exact sequences. The ${F(a.n)} ${TAKEN[k][1]} from the Americas, Oceania and Antarctica with ${g} reads hold about ${about(a.y[30])} exact sequences read at least twice in a sample. The curve has not leveled off: the last 1,000 samples still added about ${about(a.last)}, and ${pc(a.once)} of them were in only one sample.`;
        $('cn').textContent =
          `Expected number of exact ${g} sequences when samples are added in random order, from ${F(a.st)} studies. Only reads that cover the whole ${g} are counted. Copies of the same data, controls, indoor and greenhouse samples and sequences that are likely one-base sequencing errors are left out. Other errors and chimeras remain, so some of the rise is not real: the stricter line, 5 or more reads in a sample, shows how much depends on rare sequences. Some are from plants and other organisms. Exact sequences are not species, because one species can have several.`;
        s.setAttribute('viewBox', `0 0 ${W} ${H}`);
        s.setAttribute(
          'aria-label',
          `Curve of exact sequences found against samples added. It reaches ${about(a.y[30])} at ${F(a.n)} ${TAKEN[k][1]}, or ${about(b.y[30])} with 5 or more reads, and is still rising.`,
        );
        s.innerHTML =
          marks(top, dy)
            .map((v) => `<path d="M${l} ${Y(v)}H${W - r}" stroke="#fff" stroke-opacity=".18"/>` + tx(l - 8, Y(v) + 5, short(v), 'end'))
            .join('') +
          marks(a.n, step(a.n))
            .filter((_, i) => W > 560 || i % 2 === 0)
            .map((v) => tx(X(v), H - low + 20, F(v), X(v) > W - 40 ? 'end' : 'middle'))
            .join('') +
          tx(W - r, H - 4, 'Samples added', 'end') +
          tx(0, 14, 'Exact sequences found', 'start') +
          line(b, 'stroke="#e2d5c8" stroke-width="2" stroke-dasharray="7 5"') +
          line(a, 'stroke="#96c43f" stroke-width="3"') +
          tx(X(a.n * 0.62), Y(a.y[19]) - 22, '2 or more reads in a sample', 'end', '#fff') +
          tx(X(a.n), Y(b.y[30]) - 14, '5 or more reads in a sample', 'end', '#fff') +
          (on === null
            ? ''
            : `<path d="M${x} ${t}V${H - low}" stroke="#fff" stroke-opacity=".5"/><circle cx="${x}" cy="${Y(a.y[on])}" r="5" fill="#96c43f" stroke="#4a3728" stroke-width="2"/>`);
        $('ch').textContent = on === null ? 'Point at the curve to read a value.' : `${F(Math.round((a.n * on) / 30))} samples: ${about(a.y[on])} exact sequences read at least twice`;
      };
      s.onpointermove = s.onpointerdown = (e) => {
        const r = s.getBoundingClientRect();
        on = Math.max(1, Math.min(30, Math.round((30 * (e.clientX - r.left - 58)) / (r.width - 74))));
        curve();
      };
      s.onpointerleave = () => {
        on = null;
        curve();
      };
      $('cm').onchange = $('cg').onchange = curve;
      new ResizeObserver(curve).observe(s);
    })
    .catch(() => $('curve').remove());
  fetch('/data/places.json')
    .then((r) => {
      if (!r.ok) throw 0;
      return r.json();
    })
    .then((d) => {
      D = d;
      $('mat').innerHTML = d.mats
        .slice(0, 9)
        .map((t, i) => `<option value="${i}">${E(t)}</option>`)
        .join('');
      $('cc').innerHTML = [...BY_STATE, ...(d.states.some((s) => !BY_STATE.includes(s[0])) ? [OTHERS] : [])].map((c) => `<button type="button" class="pill" data-c="${c}">${c}</button>`).join('');
      for (const b of $('cc').children)
        b.onclick = () => {
          country = b.dataset.c;
          all = false;
          $('find').value = '';
          states();
        };
      biomes();
      states();
      species();
      $('mat').onchange = () => {
        biomes();
        states();
      };
      $('find').addEventListener('input', states);
      document.addEventListener('leads', states);
      $('more').onclick = () => {
        all = !all;
        states();
      };
    })
    .catch((e) => {
      console.error(e);
      $('bs').textContent = $('gr').textContent = 'The sampling data did not load. Reload the page to try again.';
    });
}
