{
  const $ = (i) => document.getElementById(i),
    F = (v) => Number(v).toLocaleString('en-US'),
    E = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => '&#' + c.charCodeAt(0) + ';');
  const pl = (n, w, p) => `${F(n)} ${n === 1 ? w : p || w + 's'}`,
    list = (a) => (a.length < 2 ? a.join('') : a.slice(0, -1).join(', ') + ' and ' + a.at(-1)),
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
  const need = (k) => Math.ceil(Math.log(0.05) / Math.log(1 - 1 / k) - 1e-9),
    oneIn = (n) => Math.floor(1 / (1 - Math.pow(0.05, 1 / n)));
  let D,
    R,
    at = 0,
    country = 'USA',
    all = false;
  const mat = () => +$('mat').value,
    reg = () => +$('reg').value;
  const row = (c, m) => R[c]?.[m],
    num = (c, m) => row(c, m)?.[2][reg()] || [0, 0, 0];
  const side = () => D.side,
    hex = (x, y, k = 1) => {
      let d = '';
      for (let i = 0; i < 6; i++) d += (i ? 'L' : 'M') + (x + k * side() * Math.sin((i * Math.PI) / 3)).toFixed(1) + ' ' + (y + k * side() * Math.cos((i * Math.PI) / 3)).toFixed(1);
      return d + 'Z';
    };
  const name = (c) => list(D.cells[c][5]) || 'Offshore';
  function draw() {
    const m = mat(),
      w = NOUN[m],
      g = reg(),
      bio = {};
    let sm = 0,
      si = 0,
      dots = '';
    D.cells.forEach((c, i) => {
      for (const [b, v] of c[4]) (bio[b] ??= { land: 0, sm: 0, si: 0 }).land += v;
    });
    for (const [x, y, b, v] of D.sites) {
      const n = v.find((q) => q[0] === m)?.[1 + g];
      if (!n) continue;
      sm += n;
      si++;
      dots += `M${x} ${y}h0`;
      if (bio[b]) {
        bio[b].sm += n;
        bio[b].si++;
      }
    }
    $('dots').setAttribute('d', dots);
    $('h').textContent = `Each dot is a site: ${pl(sm, w + ' sample')} from ${pl(si, 'site')} in the USA, Canada and Mexico${g ? `, counting only samples that read ITS${g}` : ''}. `;
    const per = (v) => (1e5 * v.si) / v.land,
      L = Object.entries(bio)
        .map(([b, v]) => [D.biomes[b], v])
        .filter((b) => b[1].land > 5e4)
        .sort((a, b) => per(b[1]) - per(a[1])),
      mx = Math.max(...L.map((b) => per(b[1]))) || 1,
      dn = (x) => (!x ? '0' : x < 0.1 ? '<0.1' : x < 10 ? x.toFixed(1) : F(Math.round(x)));
    $('bs').textContent = `Sites with ${w} samples for every 100,000 km² of land, an area about the size of Kentucky. The most sampled biomes come first.`;
    $('bl').innerHTML = L.map(
      ([b, v]) =>
        `<div class="bi"><span>${E(bn(b))}<small>${(v.land / 1e6).toFixed(1)} million km²</small></span><div class="t" aria-hidden="true"><i class="w" style="width:${(100 * per(v)) / mx}%"></i></div><span>${dn(per(v))}<small>${pl(v.si, 'site')}, ${pl(v.sm, 'sample')}</small></span></div>`,
    ).join('');
    card();
    states();
  }
  function card() {
    const c = D.cells[at],
      m = mat(),
      w = NOUN[m],
      [n, s, p] = num(at, m),
      r = n ? row(at, m) : null,
      o = p ? oneIn(p) : 0;
    $('pick').setAttribute('d', hex(c[0], c[1]));
    const v = !n
      ? ['No samples', `DataMine has no ${w} samples from here${reg() ? ` that read ITS${reg()}` : ''}, so it cannot say that any ${w} fungus is absent.`]
      : o < 3
        ? ['Too few sites to say', `With ${pl(n, 'sample')} from ${pl(p, 'site')}, even a widespread ${w} fungus could be missed.`]
        : [
            `Enough to notice a widespread fungus`,
            `A ${w} fungus living at 1 of every ${F(o)} sites or more would probably have turned up at one of these ${F(p)}. Less widespread ones could easily be missed.`,
          ];
    const ms = D.mats
        .map((t, i) => [t, i, num(at, i)[0]])
        .sort((a, b) => b[2] - a[2])
        .filter((x) => x[2]),
      mx = ms[0]?.[2] || 1;
    let h = `<h2>${E(name(at))}</h2><p class="eco">${E([c[3], c[4][0] && bn(D.biomes[c[4][0][0]]).toLowerCase()].filter(Boolean).join(', '))}</p><p class="ver ${o < 3 ? 'n' : 'w'}"><b>${v[0]}</b>${v[1]}</p>`;
    if (n)
      h += `<div class="tri"><div><b>${F(n)}</b>${w} ${n === 1 ? 'sample' : 'samples'}</div><div><b>${F(s)}</b>${s === 1 ? 'study' : 'studies'}</div><div><b>${F(p)}</b>${p === 1 ? 'site' : 'sites'}</div></div>`;
    h += ms.length
      ? `<h3>Everything sampled here</h3>` +
        ms
          .map(
            ([t, i, q]) =>
              `<button type="button" class="mm" data-m="${i}" aria-pressed="${i === m}"${i === 9 ? ' disabled' : ''}><span>${E(t)}</span><i class="${i === 9 ? 'n' : 'w'}" style="width:${(100 * q) / mx}%"></i><span>${F(q)}</span></button>`,
          )
          .join('')
      : '<p class="small">DataMine has no outdoor samples of any kind from this hexagon.</p>';
    if (r) {
      const mo = r[3],
        q = Math.max(...mo);
      if (q)
        h += `<h3>When ${w} samples were collected${r[4] ? `, ${r[4][0] === r[4][1] ? r[4][0] : r[4].join(' to ')}` : ''}</h3><div class="mo" role="img" aria-label="Samples by month: ${mo.map((x, i) => 'JFMAMJJASOND'[i] + ' ' + x).join(', ')}">${mo.map((x, i) => `<div title="${pl(x, 'sample')}"><i style="height:${x ? Math.max(3, (40 * x) / q) : 0}px"></i>${'JFMAMJJASOND'[i]}</div>`).join('')}</div>`;
      h += `<h3>Largest ${w} studies here</h3><ul class="std">${r[5]
        .slice(0, 3)
        .map(([a, q]) => `<li><a href="https://www.ncbi.nlm.nih.gov/sra/?term=${encodeURIComponent(a)}">${E(D.titles[a] || a)}</a>, ${pl(q, 'sample')}</li>`)
        .join('')}</ul>`;
    }
    $('card').innerHTML = h;
    for (const b of $('card').querySelectorAll('.mm'))
      b.onclick = () => {
        $('mat').value = b.dataset.m;
        $('mat').dispatchEvent(new Event('input', { bubbles: true }));
        draw();
        $('card').querySelector('[aria-pressed=true]')?.focus();
      };
  }
  function states() {
    const m = mat(),
      q = $('find').value.trim().toLowerCase(),
      L = D.states.filter((s) => (q ? s[1].toLowerCase().includes(q) : s[0] === country));
    for (const b of $('cc').children) b.setAttribute('aria-pressed', !q && b.dataset.c === country);
    $('mh').textContent = D.mats[m];
    const V = all || q ? L : L.slice(0, 10);
    $('tb').innerHTML =
      V.map(
        (s) =>
          `<tr><td>${E(s[1])}</td><td class="r" data-l="Samples">${F(s[2])}</td><td class="r" data-l="${E(D.mats[m])}">${F(s[4][m])}</td><td class="r" data-l="Studies">${F(s[3])}</td><td class="r" data-l="Sites with coordinates">${F(s[5])}</td></tr>`,
      ).join('') || '<tr><td colspan="5">No sampled state or province has that name.</td></tr>';
    $('more').hidden = q || L.length <= 10;
    $('more').textContent = all ? 'Show the top 10' : `Show all ${L.length}`;
  }
  const move = (x, y) => {
    let b = -1,
      d = 1e9;
    D.cells.forEach((c, i) => {
      const q = (c[0] - x) ** 2 + (c[1] - y) ** 2;
      if (q < d) {
        d = q;
        b = i;
      }
    });
    return d < (side() * 1.6) ** 2 ? b : -1;
  };
  const point = (e) => {
    const s = $('map'),
      p = new DOMPoint(e.clientX, e.clientY).matrixTransform(s.getScreenCTM().inverse());
    return move(p.x, p.y);
  };
  // The same behaviour as MycoMap.org's species search box: 2 letters, a short pause, names that start with them, applied only when picked or on Enter.
  function complete(id, find, pick) {
    const i = $(id),
      l = $(id + '-l'),
      x = i.parentNode.querySelector('.x');
    let S = [],
      at = -1,
      t;
    const close = () => {
      l.hidden = true;
      i.setAttribute('aria-expanded', 'false');
      i.removeAttribute('aria-activedescendant');
    };
    const mark = () =>
      [...l.children].forEach((e, k) => {
        e.setAttribute('aria-selected', k === at);
        if (k === at) {
          i.setAttribute('aria-activedescendant', e.id);
          e.scrollIntoView({ block: 'nearest' });
        }
      });
    const open = () => {
      const q = i.value.trim().toLowerCase();
      S = q.length < 2 ? [] : find(q);
      at = -1;
      if (!S.length) return close();
      l.innerHTML = S.map((s, k) => `<li role="option" id="${id}-${k}" aria-selected="false"><span>${E(s[0])}</span><small>${s[1]}</small></li>`).join('');
      l.hidden = false;
      l.scrollTop = 0;
      i.setAttribute('aria-expanded', 'true');
    };
    const take = (v) => {
      i.value = v;
      x.hidden = !v;
      close();
      pick(v);
    };
    i.addEventListener('input', () => {
      x.hidden = !i.value;
      clearTimeout(t);
      i.dataset.typed = '1';
      at = -1;
      t = setTimeout(open, 250);
    });
    i.addEventListener('focus', () => {
      if (i.value.length > 1 && document.activeElement === i && l.hidden && i.dataset.typed === '1') open();
    });
    i.addEventListener('change', () => {
      const v = i.value.trim().toLowerCase(),
        m = v && find(v).find((s) => s[0].toLowerCase() === v);
      if (m) pick(m[0]);
    });
    i.addEventListener('blur', () => setTimeout(close, 150));
    i.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        clearTimeout(t);
        const q = i.value.trim();
        if (at >= 0) return take(S[at][0]);
        if (!q) return take('');
        const f = find(q.toLowerCase());
        take((f.find((s) => s[0].toLowerCase() === q.toLowerCase()) || (f.length === 1 && f[0]) || [q])[0]);
      } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        if (l.hidden) return open();
        at = e.key === 'ArrowDown' ? Math.min(at + 1, S.length - 1) : Math.max(at - 1, 0);
        mark();
      } else if (e.key === 'Escape') close();
    });
    l.addEventListener('mousedown', (e) => e.preventDefault());
    l.addEventListener('click', (e) => {
      const o = e.target.closest('li');
      if (o) take(S[[...l.children].indexOf(o)][0]);
    });
    l.addEventListener('pointermove', (e) => {
      const o = e.target.closest('li'),
        k = [...l.children].indexOf(o);
      if (o && k !== at && e.pointerType === 'mouse') {
        at = k;
        [...l.children].forEach((c, j) => c.setAttribute('aria-selected', j === at));
      }
    });
    x.onclick = () => {
      take('');
      i.focus();
    };
    return take;
  }
  let GEN,
    genus = 'Psathyrella',
    place = 'Indiana';
  function species() {
    if (!GEN || !D) return;
    const spec = GEN.genera[genus],
      P = GEN.places.findIndex((p) => p[1] === place),
      st = D.states.find((s) => s[1] === place),
      where = place || 'North America',
      known = !place || P >= 0 || st;
    $('gn').innerHTML =
      (st ? `DataMine's catalog has ${F(st[2])} outdoor samples from ${E(place)}, in ${pl(st[3], 'study', 'studies')}, whose sequences have not been named yet. ` : '') +
      `Once replicated sequences have names, this count will add species known only from DNA in soil, roots, leaves and wood, and show which source found each one.`;
    if (!genus || !spec || !known) {
      $('gr').innerHTML =
        `<h3>${!genus ? 'Pick a genus to start' : !spec ? `No genus called ${E(genus)} here` : `No place called ${E(place)} here`}</h3><p>${!genus ? 'Try Psathyrella, Amanita or Inocybe.' : !spec ? `MycoMap has no sequenced specimen from North America with that genus name. Check the spelling, or pick from the suggestions.` : 'Pick a state or province from the suggestions, or clear the box for all of North America.'}</p>`;
      return;
    }
    const L = Object.entries(spec)
      .map(([n, a]) => [n, a.reduce((t, [p, c]) => t + (!place || p === P ? c : 0), 0)])
      .filter((s) => s[1])
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    const code = L.filter((s) => s[0].startsWith("sp. '")).length,
      once = L.filter((s) => s[1] === 1).length,
      tot = L.reduce((t, s) => t + s[1], 0),
      none = L.length - code;
    if (!L.length) {
      $('gr').innerHTML =
        `<h3>No ${E(genus)} from ${E(where)} so far</h3><p>${P < 0 ? `MycoMap has no sequenced specimens from ${E(where)} yet, so this says nothing about whether the genus lives there.` : `MycoMap has ${pl(GEN.places[P][2], 'sequenced specimen')} from ${E(where)}, none of them ${E(genus)}. It could still be there and not collected yet.`}</p>`;
      return;
    }
    $('gr').innerHTML =
      `<h3>${F(L.length)} species of <i>${E(genus)}</i> found in ${E(where)} so far</h3><p>${none && code ? `${F(none)} with published names and ${F(code)} with MycoMap's temporary code names` : code ? "All with MycoMap's temporary code names" : 'All with published names'}, from ${pl(tot, 'sequenced specimen')}. ${once ? `${F(once)} ${once === 1 ? 'has' : 'have'} been found only once, a sign that more are still to be found.` : ''}</p><ul class="sp">${L.slice(
        0,
        GEN.all ? 1e4 : 24,
      )
        .map(([n, c]) => `<li><span>${n.startsWith("sp. '") ? `<i>${E(genus)}</i> ${E(n)}` : `<i>${E(genus + ' ' + n)}</i>`}</span><span>${F(c)}</span></li>`)
        .join('')}</ul>${L.length > 24 ? `<p><button type="button" class="pill" id="gm">${GEN.all ? 'Show fewer' : `Show all ${F(L.length)}`}</button></p>` : ''}`;
    if ($('gm'))
      $('gm').onclick = () => {
        GEN.all = !GEN.all;
        species();
      };
  }
  fetch('/data/place-genera.json')
    .then((r) => {
      if (!r.ok) throw 0;
      return r.json();
    })
    .then((g) => {
      GEN = g;
      const ks = Object.keys(g.genera),
        fold = (s) =>
          s
            .normalize('NFD')
            .replace(/[\u0300-\u036f]/g, '')
            .toLowerCase();
      const T = { US: 'State', MX: 'State', CA: 'Province', USA: 'State', Mexico: 'State', Canada: 'Province' },
        terr = ['Yukon', 'Nunavut', 'Northwest Territories'];
      const pls = () => {
        const m = new Map(g.places.map((p) => [p[1], T[p[0]]]));
        for (const s of D?.states || []) if (!m.has(s[1])) m.set(s[1], T[s[0]]);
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
    })
    .catch(() => {
      $('gr').textContent = 'The species data did not load. Reload the page to try again.';
    });
  fetch('/data/accumulation.json')
    .then((r) => r.json())
    .then((a) => {
      const f = (v) => F(Math.round(v / 100) * 100);
      $('ct').textContent =
        `We added up ${F(a.n)} soil samples from ${a.studies} studies across North America. They hold about ${f(a.S)} kinds of fungal sequence. The last samples each still added about ${a.nextnew} new kinds, and ${pc(a.once)} of all kinds turned up in only one sample.`;
      $('cn').textContent =
        `A standard estimate (Chao2) puts the total at ${f(a.chao2)} or more, so at most about half has been seen. Sequences at least 97% alike are counted as one kind, and only those with 5 or more reads in a sample. Up to 20,000 reads per run, ITS2 only. Undetected chimeras would make these numbers too high.`;
      const s = $('cv');
      s.setAttribute('aria-label', `Curve of kinds found against samples added, reaching ${F(a.S)} at ${a.n} samples and still rising.`);
      const cvd = () => {
        const W = s.clientWidth,
          l = 58,
          r = 16,
          t = 26,
          b = 40,
          H = 300,
          X = (v) => l + ((W - l - r) * v) / 500,
          Y = (v) => H - b - ((H - b - t) * v) / 25000,
          tx = (x, y, v, an = 'middle') => `<text x="${x}" y="${y}" text-anchor="${an}" fill="#e2d5c8" font-size="14">${v}</text>`;
        s.setAttribute('viewBox', `0 0 ${W} ${H}`);
        s.innerHTML =
          [0, 5e3, 1e4, 15e3, 2e4].map((v) => `<path d="M${l} ${Y(v)}H${W - r}" stroke="#fff" stroke-opacity=".18"/>` + tx(l - 8, Y(v) + 5, F(v), 'end')).join('') +
          [0, 100, 200, 300, 400].map((v) => tx(X(v), H - b + 20, v)).join('') +
          tx(W - r, H - 4, 'Soil samples added', 'end') +
          tx(0, 14, 'Kinds of fungal sequence found', 'start') +
          `<path d="M${X(0)} ${Y(0)}${a.curve.map((p) => `L${X(p[0]).toFixed(1)} ${Y(p[1]).toFixed(1)}`).join('')}" fill="none" stroke="#96c43f" stroke-width="3"/>` +
          a.curve
            .filter((p) => p[0] % 100 === 0 || p[0] === a.n)
            .map((p) => `<circle cx="${X(p[0])}" cy="${Y(p[1])}" r="5" fill="#96c43f" stroke="#4a3728" stroke-width="2"><title>${F(p[1])} kinds in ${p[0]} samples</title></circle>`)
            .join('');
      };
      const ro = new ResizeObserver(cvd);
      ro.observe(s);
    })
    .catch(() => $('curve').remove());
  fetch('/data/places.json')
    .then((r) => {
      if (!r.ok) throw 0;
      return r.json();
    })
    .then((d) => {
      D = d;
      R = {};
      for (const r of d.rows) (R[r[0]] ??= {})[r[1]] = r;
      $('mat').innerHTML = d.mats
        .slice(0, 9)
        .map((t, i) => `<option value="${i}">${E(t)}</option>`)
        .join('');
      const land = d.paths.join('');
      $('map').innerHTML = `<path id="land" d="${land}"/><path class="st" d="${land}"/><path id="dots"/><path id="pick"/>`;
      at = d.cells.reduce((b, c, i) => ((R[i]?.[0]?.[2][0][1] || 0) > (R[b]?.[0]?.[2][0][1] || 0) ? i : b), 0);
      $('cc').innerHTML = ['USA', 'Canada', 'Mexico'].map((c) => `<button type="button" class="pill" data-c="${c}">${c}</button>`).join('');
      for (const b of $('cc').children)
        b.onclick = () => {
          country = b.dataset.c;
          all = false;
          $('find').value = '';
          states();
        };
      const s = d.n.setting,
        l = d.n.loc;
      $('lp').textContent =
        `${F(d.n.mapped)} of ${F(d.n.samples)} samples are on the map. ${F(d.n.notstated)} of those do not say what was sampled, or name something without a map of its own, so they count toward no material. The rest are left off because:`;
      $('lo').innerHTML = [
        ['No coordinates given', l['none given']],
        ['Coordinates in another country, at sea, or only a state centre', (l['conflicts with the stated country'] || 0) + (l['state centre'] || 0) + (l['country centre'] || 0) + d.n.off],
        ['From people or lab animals', s['people and lab animals']],
        ['Grown in a greenhouse or lab', s['greenhouse or lab']],
        ['Indoors, food or waste', s['indoors, food and waste']],
        ['Control samples', s.control],
      ]
        .map(([a, b]) => `<div class="lo"><span>${a}</span><span>${F(b)}</span></div>`)
        .join('');
      draw();
      species();
      const S = $('map'),
        tip = $('tip');
      S.addEventListener('click', (e) => {
        const i = point(e);
        if (i >= 0) {
          at = i;
          card();
        }
      });
      S.addEventListener('pointermove', (e) => {
        if (e.pointerType !== 'mouse') return;
        const i = point(e);
        if (i < 0) {
          tip.style.display = 'none';
          return;
        }
        const [n, s] = num(i, mat()),
          b = S.parentNode.getBoundingClientRect(),
          x = e.clientX - b.left;
        tip.innerHTML = `<b>${E(name(i))}</b><br>${n ? `${pl(n, NOUN[mat()] + ' sample')}, ${pl(s, 'study', 'studies')}` : 'No samples'}`;
        tip.style.display = 'block';
        tip.style.left = Math.min(x + 14, b.width - 235) + 'px';
        tip.style.top = e.clientY - b.top + 16 + 'px';
      });
      S.addEventListener('pointerleave', () => (tip.style.display = 'none'));
      S.addEventListener('keydown', (e) => {
        const v = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
        if (!v) return;
        e.preventDefault();
        const c = D.cells[at],
          i = move(c[0] + v[0] * side() * 1.73 + (v[1] ? 0.1 : 0), c[1] + v[1] * side() * 1.5);
        if (i >= 0 && i !== at) {
          at = i;
          card();
        }
      });
      for (const i of ['mat', 'reg']) $(i).addEventListener('change', draw);
      $('find').addEventListener('input', states);
      $('more').onclick = () => {
        all = !all;
        states();
      };
    })
    .catch((e) => {
      console.error(e);
      $('card').textContent = 'The sampling data did not load. Reload the page to try again.';
    });
}
