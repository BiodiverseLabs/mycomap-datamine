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
    reg = () => +$('reg').value;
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
    $('h').textContent =
      `Each dot is a mapped site: ${pl(sm, w + ' sample')} from ${pl(si, 'site')} in the USA, Canada and Mexico${g ? `, counting only samples that read ITS${g}` : ''}. `;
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
        ['region', reg() ? `ITS${reg()}` : ''],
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
    if (/^ITS[12]$/.test(q.get('region'))) $('reg').value = q.get('region')[3];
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
        tot[q[0]] += q[1 + g];
        if (q[0] !== m || !q[1 + g]) continue;
        n += q[1 + g];
        p++;
        top = Math.max(top, q[1 + g]);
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
          `Of the ${F(dated)} ${w} samples with a month${g ? ', whichever region they read' : ''}, ${three[k] === dated ? 'all' : pc(three[k] / dated)} were collected from ${MON[k]} to ${MON[(k + 2) % 12]}.`,
        );
      h += `<div class="tri"><div><b>${F(p)}</b>${p === 1 ? 'mapped site' : 'mapped sites'}</div><div><b>${F(n)}</b>${w} ${n === 1 ? 'sample' : 'samples'}</div><div><b>${F(L.length)}</b>${L.length === 1 ? 'study' : 'studies'}</div></div>`;
      h += `<p class="ver"><b>What these samples can tell us</b>They show where ${w} samples were taken, not which fungi are absent. ${notes.join(' ')}</p>`;
    } else
      h += `<p class="ver"><b>No ${w} samples mapped here</b>DataMine has no mapped ${w} samples from this area${g ? ` that read ITS${g}` : ''}, so it cannot say anything about which ${w} fungi live here.</p>`;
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
      h += `<h3>When ${w} samples were collected${y1 ? `, ${y0 === y1 ? y0 : `${y0} to ${y1}`}` : ''}</h3><div class="mo" role="img" aria-label="Samples by month: ${mo.map((x, i) => MON[i] + ' ' + x).join(', ')}">${mo.map((x, i) => `<div title="${pl(x, 'sample')}"><i style="height:${x ? Math.max(3, (40 * x) / q) : 0}px"></i>${MON[i][0]}</div>`).join('')}</div><p class="small" style="margin:6px 0 0">Only samples whose submitter gave a month${g ? ', whichever region they read' : ''}.</p>`;
    if (n && L.length)
      h += `<h3>Largest ${w} studies here</h3><ul class="std">${L.slice(0, 3)
        .map(([a, q]) => {
          const [id, t] = D.studies[a];
          return `<li><a href="/studies/${encodeURIComponent(id)}" title="${E(t)}">${E(t || id)}</a>${pl(q, 'sample')}</li>`;
        })
        .join('')}</ul><p class="small" style="margin:6px 0 0">Only a study's fungal ITS samples are counted, even when its title names another marker.</p>`;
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
      if (q < d && s[3].some((v) => v[0] === mat() && v[1 + reg()])) {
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
      where = place || 'North America',
      known = !place || P >= 0 || Q >= 0 || st,
      held = GEN.genera[genus] || genus in DNA.genera;
    $('gn').innerHTML =
      `<p>${st ? `DataMine has ${pl(st[2], 'outdoor sample')} cataloged from ${E(place)}, in ${pl(st[3], 'study', 'studies')}. ` : ''}Each sequence found in at least two samples takes the name of its closest match, if they are at least 99.2% alike: MycoMap’s specimens first, then GenBank’s type specimens, then UNITE.</p><p>These are closest matches, not identifications. Some species share the same ITS, and some names in UNITE are wrong.</p>` +
      (genus in DNA.genera && known ? `<p><button type="button" class="pill" id="ge">Everything not named to species</button></p>` : '');
    if (!genus || !held || !known) {
      $('gr').innerHTML =
        `<h3>${!genus ? 'Pick a genus to start' : !held ? `No genus called ${E(genus)} here` : `No place called ${E(place)} here`}</h3><p>${!genus ? 'Try Psathyrella, Amanita or Inocybe.' : !held ? `Neither MycoMap’s specimens nor the DNA found in North America so far has that genus name. Check the spelling, or pick from the suggestions.` : 'Pick a state or province from the suggestions, or clear the box for all of North America.'}</p>`;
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
      $('gr').innerHTML = `<h3>No species of <i>${E(genus)}</i> named from ${E(where)} so far</h3><p>It could still be there and not found yet.${late}</p>`;
      return;
    }
    $('gr').innerHTML =
      `<h3>${F(L.length)} species of <i>${E(genus)}</i> found in ${E(where)} so far</h3><p>${[
        tot ? `${F(L.length - added.length)} from ${pl(tot, 'sequenced specimen')}${both ? `, ${F(both)} of them also found as DNA in samples` : ''}.` : '',
        added.length ? `${F(added.length)} ${tot ? 'more ' : ''}only from DNA in samples, by closest match.` : '',
        code ? `${F(code)} ${code === 1 ? 'has a temporary code name' : 'have temporary code names'}.` : '',
      ].join(' ')}${late}</p>
<table class="names"><thead><tr><th>Species</th><th class="r">Specimens</th><th class="r">DNA samples</th></tr></thead><tbody>${L.slice(0, GEN.all ? 1e4 : 24)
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
  /** The sequences behind the names, those in the most studies first. */
  function asvs(L, where) {
    const list = L.flatMap((s) => (s.ids || []).map((x) => [s, ...x])).sort((a, b) => b[3] - a[3] || b[4] - a[4]),
      total = L.reduce((t, s) => t + (s.asvs || 0), 0);
    if (!total) return '';
    return `<h3 class="asvs">${pl(total, 'ASV')} of <i>${E(genus)}</i> in ${E(where)}</h3><p>ASVs are exact DNA sequences. These have one of the names above as their closest match, 99.2% alike or more.${list.length < total ? ` Listed are the ones of each species in the most studies.` : ''}</p>
<table class="names"><thead><tr><th>ASV</th><th>Closest name</th><th class="r">${place ? 'Studies here' : 'Studies, anywhere'}</th></tr></thead><tbody>${list
      .slice(0, GEN.asvs ? 1e4 : 12)
      .map(([s, id, region, studies, samples, alike]) => `<tr><td>${sequence(id, region)}<small>ITS${region}, ${pl(samples, 'sample')}</small></td><td>${called(s.n)}<small>${alike.toFixed(1)}% alike</small></td><td class="r">${F(studies)}</td></tr>`)
      .join('')}</tbody></table>${list.length > 12 ? `<p><button type="button" class="pill" id="gv">${GEN.asvs ? 'Show fewer ASVs' : `Show ${list.length < total ? 'more' : 'all'} ASVs`}</button></p>` : ''}`;
  }
  /** The sequences behind the DNA count of a name. */
  function found(s, where) {
    show(
      `${called(s.n)} as DNA in ${E(where)}`,
      `<p>In ${pl(s.s, 'sample')} from ${pl(s.studies, 'study', 'studies')}, by closest match at 99.2% or more. The name comes from ${s.source === 2 ? 'UNITE' : `a ${SOURCE[s.source]}`}.${s.unsure ? ` In ${s.unsure === s.s ? 'all of these samples' : `${F(s.unsure)} of these samples`}, the DNA is just as close to ${others(s.or, s.more)}. It counts as one species here.` : ''}</p>
<table class="names"><thead><tr><th>${s.ids.length < s.asvs ? `ASVs in the most studies, of ${F(s.asvs)}` : 'ASV'}</th><th>Region</th><th class="r">${place ? 'Studies here' : 'Studies, anywhere'}</th></tr></thead><tbody>${s.ids.map(([id, region, n]) => `<tr><td>${sequence(id, region)}</td><td>ITS${region}</td><td class="r">${F(n)}</td></tr>`).join('')}</tbody></table>`,
    );
  }
  /** What stays out of the count: sequences whose closest match is named only to genus, or is less than 99.2% alike. */
  function everythingElse() {
    const of = genus,
      where = place || 'North America',
      Q = place ? DNA.places.findIndex((p) => p[1] === place) : -1;
    shard('others')
      .then((f) => {
        const [, n, only, list] = f[of]?.find((r) => r[0] === Q) || [Q, 0, 0, []],
          title = `<i>${E(of)}</i> in ${E(where)}, not named to species`;
        if (!n || (place && Q < 0)) return show(title, '<p>No such sequences so far.</p>');
        show(
          title,
          `<p>${pl(n, 'sequence')} found in two or more studies ${n === 1 ? 'has' : 'have'} <i>${E(of)}</i> as the closest match and ${n === 1 ? 'is' : 'are'} not in the species count. ${only ? `${F(only)} match${only === 1 ? 'es' : ''} a specimen named only to genus. ` : ''}${n - only ? `${F(n - only)} ${n - only === 1 ? 'is' : 'are'} 95% to 99.2% like the closest name: ${n - only === 1 ? 'it' : 'they'} may be species without a name here, or variants of a named one.` : ''} One species can have many sequences, so this is not a number of species.</p>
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
        const m = new Map(g.places.map((p) => [p[1], T[p[0]]]));
        for (const s of [...(D?.states || []), ...DNA.places]) if (!m.has(s[1])) m.set(s[1], T[s[0]]);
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
        `${F(d.n.mapped)} of ${F(d.n.samples)} samples are on the map. ${F(d.n.notstated)} of those do not say what was sampled, or name something without a map of its own, so they count toward no material. Runs that repeat another run's reads are not counted here, so the total is lower than the catalog's. The rest are left off because:`;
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
          n = v[1 + reg()],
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
