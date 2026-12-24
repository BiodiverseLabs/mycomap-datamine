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
  let D,
    at = [0, 0],
    view,
    country = 'USA',
    all = false,
    picked = false; // whether the reader chose the spot, so that it belongs in the address
  const mat = () => +$('mat').value,
    reg = () => +$('reg').value,
    // What the counts of a material at a site are of. In an edition with 18S and 28S the first is of samples with any gene, and four more follow.
    READ = ['', 'ITS1', 'ITS2', 'ITS', '18S', '28S', 'other loci'],
    NAMED = ['', 'ITS1', 'ITS2', 'ITS', '18S', '28S', 'other'],
    held = (v, g) => v[g < 3 ? 1 + g : 5 + g]; // the studies, months and years are in between
  // The map's projection: Albers equal-area, 1 map unit = 9.95 km, Hawaii moved closer. places.json is drawn in the same projection.
  const rad = Math.PI / 180,
    N1 = (Math.sin(20 * rad) + Math.sin(60 * rad)) / 2,
    C1 = Math.cos(20 * rad) ** 2 + 2 * N1 * Math.sin(20 * rad),
    rho = (p) => Math.sqrt(Math.max(C1 - 2 * N1 * Math.sin(p * rad), 0)) / N1,
    KM = 6371 / 640;
  const raw = (lat, lon) => {
      let d = lon + 98;
      d += d < -180 ? 360 : d > 180 ? -360 : 0;
      const t = N1 * d * rad;
      return [530 + rho(lat) * Math.sin(t) * 640, 430 - (rho(45) - rho(lat) * Math.cos(t)) * 640];
    },
    HX = raw(20.5, -157);
  const inv = (x, y) => {
    const a = (x - 530) / 640,
      b = rho(45) - (430 - y) / 640;
    return [Math.asin((C1 - (N1 * Math.hypot(a, b)) ** 2) / (2 * N1)) / rad, Math.atan2(a, b) / N1 / rad - 98];
  };
  const isH = (lat, lon) => lat < 24 && lon < -154,
    xy = (lat, lon, h = isH(lat, lon)) => {
      const p = raw(lat, lon);
      return h ? [p[0] - HX[0] + 230, p[1] - HX[1] + 640] : p;
    };
  const toLL = (x, y) => {
    const h = inv(x + HX[0] - 230, y + HX[1] - 640);
    return h[0] > 17.5 && h[0] < 23.5 && h[1] > -161.5 && h[1] < -154 ? h : inv(x, y);
  };
  const dist = (a, b) => {
    const h = Math.sin(((b[0] - a[0]) * rad) / 2) ** 2 + Math.cos(a[0] * rad) * Math.cos(b[0] * rad) * Math.sin(((b[1] - a[1]) * rad) / 2) ** 2;
    return 12742 * Math.asin(Math.sqrt(h));
  };
  const circle = (c, km) => {
    const d = km / 6371,
      p = c[0] * rad,
      h = isH(...c);
    let s = '';
    for (let i = 0; i < 72; i++) {
      const b = i * 5 * rad,
        q = Math.asin(Math.sin(p) * Math.cos(d) + Math.cos(p) * Math.sin(d) * Math.cos(b)),
        l = c[1] + Math.atan2(Math.sin(b) * Math.sin(d) * Math.cos(p), Math.cos(d) - Math.sin(p) * Math.sin(q)) / rad;
      s +=
        (i ? 'L' : 'M') +
        xy(q / rad, l, h)
          .map((v) => v.toFixed(2))
          .join(' ');
    }
    return s + 'Z';
  };
  const km = () => +$('area').value,
    stateAt = (c) => {
      const [x, y] = xy(...c),
        p = new DOMPoint(x, y),
        i = [...$('states-g').children].findIndex((e) => e.isPointInFill(p));
      if (i >= 0) return i;
      let b = 0,
        d = 1e9;
      for (const s of D.sites) {
        const q = (s[0] - x) ** 2 + (s[1] - y) ** 2;
        if (q < d) {
          d = q;
          b = s[6];
        }
      }
      return b;
    };
  function draw() {
    const m = mat(),
      w = NOUN[m],
      g = reg(),
      bio = {};
    let sm = 0,
      si = 0,
      dots = '';
    D.land.forEach((v, b) => (bio[b] = { land: v, sm: 0, si: 0 }));
    for (const [x, y, b, v] of D.sites) {
      const own = v.find((q) => q[0] === m),
        n = own && held(own, g);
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
    $('h').textContent =
      `Each dot is a mapped site: ${pl(sm, w + ' sample')} from ${pl(si, 'site')} in the USA, Canada and Mexico${g ? `, counting only samples that read ${READ[g]}` : ''}. `;
    const per = (v) => (1e5 * v.si) / v.land,
      L = Object.entries(bio)
        .map(([b, v]) => [D.biomes[b], v])
        .filter((b) => b[1].land > 5e4)
        .sort((a, b) => per(b[1]) - per(a[1])),
      mx = Math.max(...L.map((b) => per(b[1]))) || 1,
      dn = (x) => (!x ? '0' : x < 0.1 ? '<0.1' : x < 10 ? x.toFixed(1) : F(Math.round(x)));
    $('bs').textContent =
      `Sites with ${w} samples for every 100,000 km² of land, an area about the size of Kentucky. The highest density of mapped sites comes first. It does not say how evenly the sites are spread.`;
    $('bl').innerHTML = L.map(
      ([b, v]) =>
        `<div class="bi"><span>${E(bn(b))}<small>${(v.land / 1e6).toFixed(1)} million km²</small></span><div class="t" aria-hidden="true"><i class="w" style="width:${(100 * per(v)) / mx}%"></i></div><span>${dn(per(v))}<small>${pl(v.si, 'site')}, ${pl(v.sm, 'sample')}</small></span></div>`,
    ).join('');
    card();
    states();
  }
  /** Keeps what the reader chose in the address, so that the view can be shared and survives a reload. */
  const AREAS = ['50', '100', '250', '0'];
  function remember() {
    if (!D) return;
    const R = $('area').value,
      a = [
        ['sampled', mat() ? D.mats[mat()] : ''],
        ['region', NAMED[reg()]],
        ['state', R === '0' ? D.names[stateAt(at)] : ''],
        ['within', R === '0' || R === '100' ? '' : R],
        ['at', R !== '0' && picked ? at.map((v) => +v.toFixed(3)).join(',') : ''],
        ...(genus === 'Psathyrella' && place === 'Indiana'
          ? []
          : [
              ['genus', genus || 'any'],
              ['place', place || 'any'],
            ]),
      ].filter((x) => x[1]),
      q = new URLSearchParams(a);
    if (a.length || location.hash.includes('=')) history.replaceState(null, '', a.length ? `#${q}` : location.pathname);
  }
  /** Sets the page to what an address asks for. Unknown values are left alone. */
  function recall() {
    const q = new URLSearchParams(location.hash.slice(1)),
      m = D.mats.indexOf(q.get('sampled')),
      [lat, lon] = (q.get('at') || '').split(',').map(Number);
    if (m >= 0 && m < 9) $('mat').value = m;
    const g = NAMED.indexOf(q.get('region'));
    if (g > 0 && $('reg').querySelector(`[value="${g}"]`)) $('reg').value = g;
    if (AREAS.includes(q.get('within'))) $('area').value = q.get('within');
    if (lat > 5 && lat < 85 && lon > -180 && lon < -50) {
      at = [lat, lon];
      picked = true;
    }
    if (D.names.includes(q.get('state'))) toState(q.get('state'));
  }
  /** Picks a whole state or province: its busiest site that lies inside the outline, or else any spot inside it. */
  function toState(name) {
    const st = D.names.indexOf(name),
      n = (s) => s[3].reduce((t, v) => t + v[1], 0),
      own = D.sites
        .filter((s) => s[6] === st)
        .sort((a, b) => n(b) - n(a))
        .find((s) => stateAt([s[4], s[5]]) === st);
    if (own) at = [own[4], own[5]];
    else {
      const e = $('states-g').children[st],
        b = e.getBBox();
      search: for (let i = 1; i < 20; i++)
        for (let j = 1; j < 20; j++) {
          // the middle of the outline first
          const u = 0.5 + ((i % 2 ? 1 : -1) * (i >> 1)) / 20,
            v = 0.5 + ((j % 2 ? 1 : -1) * (j >> 1)) / 20,
            x = b.x + u * b.width,
            y = b.y + v * b.height;
          if (e.isPointInFill(new DOMPoint(x, y))) {
            at = toLL(x, y);
            break search;
          }
        }
    }
    $('area').value = '0';
    picked = true;
  }
  const MON = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  function card() {
    const m = mat(),
      w = NOUN[m],
      g = reg(),
      R = km(),
      st = stateAt(at),
      [px, py] = xy(...at),
      e = $('states-g').children[st];
    const d = R ? circle(at, R) : e.getAttribute('d');
    for (const i of ['halo', 'pick']) $(i).setAttribute('d', d);
    $('spot').setAttribute('d', R ? `M${px} ${py}h0` : '');
    const S = D.sites.filter((s) => (R ? dist(at, [s[4], s[5]]) <= R : s[6] === st)),
      tot = D.mats.map(() => 0),
      by = {},
      mo = Array(12).fill(0),
      bi = {},
      sts = {};
    let n = 0,
      p = 0,
      top = 0,
      y0 = 9999,
      y1 = 0;
    for (const s of S)
      for (const q of s[3]) {
        tot[q[0]] += held(q, g);
        if (q[0] !== m || !held(q, g)) continue;
        n += held(q, g);
        p++;
        top = Math.max(top, held(q, g));
        sts[s[6]] = (sts[s[6]] || 0) + 1;
        if (s[2] >= 0) bi[s[2]] = (bi[s[2]] || 0) + 1;
        for (const k of q[4]) if (k[1 + g]) by[k[0]] = (by[k[0]] || 0) + k[1 + g];
        if (q[5]) q[5].forEach((v, i) => (mo[i] += v));
        if (q[6]) {
          y0 = Math.min(y0, q[6]);
          y1 = Math.max(y1, q[7]);
        }
      }
    const best = (o) => Object.entries(o).sort((a, b) => b[1] - a[1]),
      L = best(by),
      bs = best(bi),
      ss = best(sts),
      ms = D.mats
        .map((t, i) => [t, i, tot[i]])
        .sort((a, b) => b[2] - a[2])
        .filter((x) => x[2]),
      mx = ms[0]?.[2] || 1;
    const where = R ? `Within ${R} km of the picked spot` : D.names[st],
      sub = [
        R && (ss.length ? list(ss.slice(0, 3).map((x) => D.names[x[0]])) + (ss.length > 3 ? ' and others' : '') : `In or near ${D.names[st]}`),
        bs.length && `mostly ${bn(D.biomes[bs[0][0]]).replace(/^(?!Med)./, (c) => c.toLowerCase())}`,
      ]
        .filter(Boolean)
        .join(', ');
    let h = `<h2>${E(where)}</h2><p class="eco">${E(sub ? sub[0].toUpperCase() + sub.slice(1) : '')}</p>`;
    if (n) {
      const dated = mo.reduce((a, b) => a + b),
        three = mo.map((v, i) => v + mo[(i + 1) % 12] + mo[(i + 2) % 12]),
        k = three.indexOf(Math.max(...three)),
        notes = [];
      if (p > 1 && top / n >= 0.3) notes.push(`${pc(top / n)} of the samples come from one site.`);
      if (dated >= 20 && three[k] / dated >= 0.6)
        notes.push(
          `Of the ${F(dated)} ${w} samples with a month${g ? ', whichever region or gene they read' : ''}, ${three[k] === dated ? 'all' : pc(three[k] / dated)} were collected from ${MON[k]} to ${MON[(k + 2) % 12]}.`,
        );
      h += `<div class="tri"><div><b>${F(p)}</b>${p === 1 ? 'mapped site' : 'mapped sites'}</div><div><b>${F(n)}</b>${w} ${n === 1 ? 'sample' : 'samples'}</div><div><b>${F(L.length)}</b>${L.length === 1 ? 'study' : 'studies'}</div></div>`;
      h += `<p class="ver"><b>What these samples can tell us</b>They show where ${w} samples were taken, not which fungi are absent. ${notes.join(' ')}</p>`;
    } else
      h += `<p class="ver"><b>No ${w} samples mapped here</b>DataMine has no mapped ${w} samples from this area${g ? ` that read ${READ[g]}` : ''}, so it cannot say anything about which ${w} fungi live here.</p>`;
    h += ms.length
      ? `<h3>Everything sampled here</h3>` +
        ms
          .map(
            ([t, i, q]) =>
              `<button type="button" class="mm" data-m="${i}" aria-pressed="${i === m}"${i === 9 ? ' disabled' : ''}><span>${E(t)}</span><i class="${i === 9 ? 'n' : 'w'}" style="width:${(100 * q) / mx}%"></i><span>${F(q)}</span></button>`,
          )
          .join('')
      : '<p class="small">There are no mapped outdoor samples of any kind here.</p>';
    const q = Math.max(...mo);
    if (n && q)
      h += `<h3>When ${w} samples were collected${y1 ? `, ${y0 === y1 ? y0 : `${y0} to ${y1}`}` : ''}</h3><div class="mo" role="img" aria-label="Samples by month: ${mo.map((x, i) => MON[i] + ' ' + x).join(', ')}">${mo.map((x, i) => `<div title="${pl(x, 'sample')}"><i style="height:${x ? Math.max(3, (40 * x) / q) : 0}px"></i>${MON[i][0]}</div>`).join('')}</div><p class="small" style="margin:6px 0 0">Only samples whose submitter gave a month${g ? ', whichever region or gene they read' : ''}.</p>`;
    if (n && L.length)
      h += `<h3>Largest ${w} studies here</h3><ul class="std">${L.slice(0, 3)
        .map(([a, q]) => {
          const [id, t] = D.studies[a];
          return `<li><a href="/studies/${encodeURIComponent(id)}" title="${E(t)}">${E(t || id)}</a>${pl(q, 'sample')}</li>`;
        })
        .join('')}</ul><p class="small" style="margin:6px 0 0">Only a study's fungal ${D.loci ? '' : 'ITS '}samples are counted, even when its title names another marker.</p>`;
    $('card').innerHTML = h;
    // On a small screen the panel is below the map, so the answer is also given right under it.
    $('brief').innerHTML = `<b>${E(where)}:</b> ${n ? `${pl(n, w + ' sample')} from ${pl(p, 'site')}, ${pl(L.length, 'study', 'studies')}` : `no ${w} samples mapped`}. <a href="#card">See the details</a>`;
    remember();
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
          `<tr><td><a href="#${E(new URLSearchParams({ state: s[1] }))}" data-state="${E(s[1])}">${E(s[1])}</a></td><td class="r" data-l="Samples">${F(s[2])}</td><td class="r" data-l="${E(D.mats[m])}">${F(s[4][m])}</td><td class="r" data-l="Studies"><a href="/studies#${E(new URLSearchParams({ place: s[1] }))}" aria-label="${pl(s[3], 'study', 'studies')} in ${E(s[1])}">${F(s[3])}</a></td><td class="r" data-l="Sites with coordinates">${F(s[5])}</td></tr>`,
      ).join('') || '<tr><td colspan="5">No sampled state or province has that name.</td></tr>';
    $('more').hidden = q || L.length <= 10;
    $('more').textContent = all ? 'Show the top 10' : `Show all ${L.length}`;
  }
  const point = (e) => {
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform($('map').getScreenCTM().inverse());
    return [p.x, p.y];
  };
  const near = (x, y, r) => {
    let b = null,
      d = r * r;
    for (const s of D.sites) {
      const q = (s[0] - x) ** 2 + (s[1] - y) ** 2;
      if (q < d && s[3].some((v) => v[0] === mat() && held(v, reg()))) {
        d = q;
        b = s;
      }
    }
    return b;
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
  const asked = new URLSearchParams(location.hash.slice(1)),
    given = (k, was) => (asked.get(k) === 'any' ? '' : asked.get(k) || (asked.get('genus') ? '' : was));
  [genus, place] = [given('genus', genus), given('place', place)];
  function species() {
    if (!GEN || !D) return;
    remember();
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
      if (asked.get('genus') && !['at', 'state'].some((k) => asked.get(k))) $('species').scrollIntoView();
    })
    .catch(() => {
      $('gr').textContent = 'The species data did not load. Reload the page to try again.';
    });
  // Expected ASVs against samples, for each part of the ITS and sample type: {ITS2: {soil: {r: {2: {n, st, y, last, once}, 5: ...}}}}. The keys
  // under r are the fewest reads in a sample that count, y holds the ASVs at 0 to 30 thirtieths of n samples.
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
          `An ASV is one exact DNA sequence. The ${F(a.n)} ${TAKEN[k][1]} from North America with ${g} reads hold about ${about(a.y[30])} ASVs read at least twice in a sample. The curve has not leveled off: the last 1,000 samples still added about ${about(a.last)}, and ${pc(a.once)} of the ASVs were in only one sample.`;
        $('cn').textContent =
          `Expected number of ${g} ASVs when samples are added in random order, from ${F(a.st)} studies. Only reads that cover the whole ${g} are counted. Copies of the same data, controls, indoor and greenhouse samples and ASVs that are likely one-base sequencing errors are left out. Other errors and chimeras remain, so some of the rise is not real: the stricter line, 5 or more reads in a sample, shows how much depends on rare sequences. Some are from plants and other organisms. ASVs are not species, because one species can have several.`;
        s.setAttribute('viewBox', `0 0 ${W} ${H}`);
        s.setAttribute(
          'aria-label',
          `Curve of ASVs found against samples added. It reaches ${about(a.y[30])} at ${F(a.n)} ${TAKEN[k][1]}, or ${about(b.y[30])} with 5 or more reads, and is still rising.`,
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
          tx(0, 14, 'ASVs found', 'start') +
          line(b, 'stroke="#e2d5c8" stroke-width="2" stroke-dasharray="7 5"') +
          line(a, 'stroke="#96c43f" stroke-width="3"') +
          tx(X(a.n * 0.62), Y(a.y[19]) - 22, '2 or more reads in a sample', 'end', '#fff') +
          tx(X(a.n), Y(b.y[30]) - 14, '5 or more reads in a sample', 'end', '#fff') +
          (on === null
            ? ''
            : `<path d="M${x} ${t}V${H - low}" stroke="#fff" stroke-opacity=".5"/><circle cx="${x}" cy="${Y(a.y[on])}" r="5" fill="#96c43f" stroke="#4a3728" stroke-width="2"/>`);
        $('ch').textContent = on === null ? 'Point at the curve to read a value.' : `${F(Math.round((a.n * on) / 30))} samples: ${about(a.y[on])} ASVs read at least twice`;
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
      if (d.loci) {
        $('reg').innerHTML = [[0, 'Every locus'], [3, 'ITS, either region'], [1, 'ITS1'], [2, 'ITS2'], [4, 'SSU (18S)'], [5, 'LSU (28S)'], [6, 'Other loci']].map(([v, t]) => `<option value="${v}">${t}</option>`).join('');
        $('reg').parentNode.firstChild.textContent = 'Locus';
        $('right').innerHTML = "<b>The right locus</b>A study that read only 18S cannot show an ITS sequence, and one that read only ITS1 cannot show an ITS2 sequence. The map opens on samples with any locus, so pick the one that matches your question.";
      }
      const outline = d.paths.join('');
      $('map').innerHTML =
        `<g id="states-g">${d.paths.map((p) => `<path class="ld" d="${p}"/>`).join('')}</g><path class="st" d="${outline}"/><path id="dots"/><path id="halo"/><path id="pick"/><path id="spot"/>`;
      const start = d.sites.reduce(
        (b, s) => {
          const v = s[3].find((q) => q[0] === 0)?.[4].length || 0;
          return v > b[0] ? [v, s] : b;
        },
        [0, d.sites[0]],
      )[1];
      at = [start[4], start[5]];
      recall();
      $('brief').onclick = (e) => {
        if (!e.target.closest('a')) return;
        e.preventDefault(); // the address holds the view, not a place on the page
        $('card').scrollIntoView();
      };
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
        [
          'Coordinates in another country, at sea, or only a state centre',
          (l['conflicts with the stated country'] || 0) + (l['state centre'] || 0) + (l['country centre'] || 0) + d.n.off,
        ],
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
      view = zoomMap(S, { keys: false });
      const go = (x, y) => {
        at = toLL(x, y);
        picked = true;
        view.show(x, y);
        card();
      };
      S.addEventListener('click', (e) => {
        const r = S.getScreenCTM().a,
          [x, y] = point(e),
          s = near(x, y, 10 / r);
        go(...(s || [x, y]));
      });
      S.addEventListener('pointermove', (e) => {
        if (e.pointerType !== 'mouse') return;
        const r = S.getScreenCTM().a,
          [x, y] = point(e),
          s = near(x, y, 10 / r);
        if (!s) {
          tip.style.display = 'none';
          return;
        }
        const v = s[3].find((q) => q[0] === mat()),
          b = S.closest('figure').getBoundingClientRect(),
          n = held(v, reg()),
          k = v[4].filter((q) => q[1 + reg()]).length;
        tip.innerHTML = `<b>${E(d.names[s[6]])}</b><br>${pl(n, NOUN[mat()] + ' sample')}, ${pl(k, 'study', 'studies')}`;
        tip.style.display = 'block';
        tip.style.left = Math.min(e.clientX - b.left + 14, b.width - 235) + 'px';
        tip.style.top = e.clientY - b.top + 16 + 'px';
      });
      S.addEventListener('pointerleave', () => (tip.style.display = 'none'));
      $('area').addEventListener('change', card);
      S.addEventListener('keydown', (e) => {
        const v = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
        if (!v) return;
        e.preventDefault();
        const [x, y] = xy(...at),
          k = 16 / view.zoom,
          X = x + v[0] * k,
          Y = y + v[1] * k;
        if (X > 90 && X < 890 && Y > 10 && Y < 790) go(X, Y);
      });
      for (const i of ['mat', 'reg']) $(i).addEventListener('change', draw);
      $('find').addEventListener('input', states);
      $('tb').addEventListener('click', (e) => {
        const a = e.target.closest('[data-state]');
        if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
        e.preventDefault();
        toState(a.dataset.state);
        view.show(...xy(...at));
        card();
        $('map').closest('figure').scrollIntoView();
        $('map').focus({ preventScroll: true });
      });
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
