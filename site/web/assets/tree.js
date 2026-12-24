// The Tree tab of the search page: a tree of the pasted sequence with the matches DataMine picks for it. Dikarya builds it, and this
// draws it. search.js calls treeTab() once, with the helpers it shares.

/**
 * Reads a Newick tree into { name, length, support, children }. Labels can be in quotes. Dikarya writes branch support where an
 * inner branch would have its name: "92", or "92/97" with the bootstrap second.
 */
function readNewick(text) {
  const tokens = text.trim().match(/'(?:[^']|'')*'|[(),:;]|[^\s(),:;'][^(),:;]*/g) || [];
  let at = 0;
  const fail = () => { throw new Error('The tree could not be read.'); };
  const node = () => {
    const children = [];
    if (tokens[at] === '(') {
      do { at++; children.push(node()); } while (tokens[at] === ',');
      if (tokens[at++] !== ')') fail();
    }
    let label = '', length = 0;
    if (at < tokens.length && !/^[(),:;]$/.test(tokens[at])) label = tokens[at++];
    label = label[0] === "'" ? label.slice(1, -1).replaceAll("''", "'") : label.trim().replaceAll('_', ' ');
    if (tokens[at] === ':') { length = Number(tokens[at + 1]); at += 2; if (!Number.isFinite(length)) fail(); }
    if (!children.length && !label) fail();
    return { name: children.length ? '' : label, support: children.length ? label : '', length: Math.max(0, length), children };
  };
  const root = node();
  if (tokens[at] === ';') at++;
  if (at !== tokens.length) fail();
  return root;
}

/** Folds inner branches of no length into the branch before them: a tree builder has to split in twos where nothing tells them apart. */
function foldTree(n) {
  const children = n.children.map(foldTree).flatMap(c => (c.children.length && c.length < 1e-5 ? c.children.map(x => ({ ...x, length: x.length + c.length })) : [c]));
  return { ...n, children };
}

/** Where everything goes: one row for each tip, and distance from the root to the right. */
function layTree(root, { width, row }) {
  const tips = [], lines = [], supports = [];
  let deepest = 0;
  const measure = (n, depth) => { n.depth = depth; deepest = Math.max(deepest, depth); n.children.forEach(c => measure(c, depth + c.length)); };
  measure(root, 0);
  const scale = deepest ? width / deepest : 0, x = n => n.depth * scale;
  const place = n => {
    if (!n.children.length) { n.y = (tips.length + .5) * row; tips.push({ name: n.name, x: x(n), y: n.y }); return; }
    n.children.forEach(place);
    const ys = n.children.map(c => c.y), top = Math.min(...ys), bottom = Math.max(...ys);
    n.y = (top + bottom) / 2;
    lines.push([x(n), top, x(n), bottom], ...n.children.map(c => [x(n), c.y, x(c), c.y]));
    if (n.support) supports.push({ x: x(n), y: n.y, text: n.support, value: parseFloat(n.support) });
  };
  place(root);
  return { tips, lines, supports, scale, height: tips.length * row };
}

function treeTab({ ask, E, F, many, styled, short, redraw, isShown, bases }) {
  const ROW = 19, SURE = 80, NARROW = 700;
  let ready = null; // what the server says about trees, once it has
  const wish = { region: '', include: 'all', studies: 2, limit: 200, method: 'fast' };
  const INCLUDE = { all: ['specimens', 'types', 'samples'], specimens: ['specimens', 'types'], samples: ['samples'] };
  const scrolls = new Map(); // tree → where its box was scrolled to
  const looks = ask('tree').then(x => { ready = x; }, () => { ready = { ready: false }; }).then(() => redraw());
  const pause = ms => new Promise(done => setTimeout(done, ms));
  const keyOf = () => JSON.stringify(wish);
  const now = one => one.trees?.[keyOf()];

  /** Builds the tree that is asked for, unless it is there. It draws again only later, so it can be called while drawing. */
  async function build(one) {
    const key = keyOf(), { region, include, studies, limit, method } = wish;
    const body = { sequence: bases(one), include: INCLUDE[include], min_studies: studies, limit, method, ...(region ? { region } : {}) };
    const set = state => { (one.trees ||= {})[key] = state; };
    set({ status: 'running' });
    await looks;
    if (!ready.ready) { delete one.trees[key]; return; }
    try {
      let answer = await ask('tree', body);
      for (let wait = 1000; answer.status === 'running'; wait = Math.min(wait * 1.3, 8000)) {
        await pause(wait);
        if (!isShown(one, true)) { delete one.trees[key]; return; } // another search has taken its place
        answer = await ask(`tree/${answer.key}`);
      }
      if (answer.status === 'done') {
        // A label starts with the sequence's ID, which stays whatever a tree builder does with the rest.
        const about = new Map(answer.about.sequences.map(s => [s.label.split(' ')[0], s]));
        set({ ...answer, about: answer.about, root: foldTree(readNewick(answer.newick)), of: name => about.get(name.split(' ')[0]) });
      } else set(answer);
    } catch (e) { set({ status: 'failed', code: e.code, message: e.message }); }
    if (isShown(one)) redraw();
  }

  /** Called with every drawing: starts the tree when its time has come. */
  function start(one, chosen) {
    if (!one.result?.pieces?.some(p => LOCI.of(p.region) === 'ITS') || now(one) || ready && !ready.ready) return;
    if (chosen || ready?.every_search) build(one);
  }

  const regionOf = t => t.about.query.regions.map(r => r.region).join(' and ');
  /** Sequence, answer and note for the tab's box. */
  function box(one) {
    if (!one.result?.pieces?.some(p => LOCI.of(p.region) === 'ITS')) return [null, one.result?.pieces?.length ? 'ITS only so far' : 'No ITS region', ''];
    if (ready && !ready.ready) return [null, 'Not switched on yet', ''];
    const t = now(one);
    return !t ? [null, 'Not built', 'Select to build'] : t.status === 'running' ? [null, 'Building…', ''] : t.status === 'done' ? [F(t.about.sequences.length + 1), 'Ready', `${regionOf(t)} sequences`]
      : t.code === 'too_few' ? [null, 'Too few sequences', 'Select to see why'] : [null, 'Not built', 'Select to see why'];
  }

  const KINDS = { specimens: 'From specimens', samples: 'From public samples', both: 'From both' };
  const kindOf = s => { const own = s.kinds.some(k => k !== 'samples'), out = s.kinds.includes('samples'); return own && out ? 'both' : own ? 'specimens' : 'samples'; };
  /** A round mark for specimens, a square one for public samples, and one in the other for both. */
  const mark = (kind, x, y) => (kind === 'specimens' ? `<circle class="own" cx="${x}" cy="${y}" r="4.5"/>` : kind === 'samples' ? `<rect class="out" x="${x - 4}" y="${y - 4}" width="8" height="8"/>`
    : `<rect class="out" x="${x - 5.5}" y="${y - 5.5}" width="11" height="11"/><circle class="own" cx="${x}" cy="${y}" r="3.8"/>`);
  const sum = (s, field) => s.parts.reduce((n, p) => n + p[field], 0);
  const placeOf = ([state, country, n]) => `${[state, country].filter(Boolean).join(', ')} ${F(n)}`;
  function told(s) {
    const [first, ...more] = s.names, places = s.specimen_places.map(([p, n]) => `${p} ${F(n)}`);
    return [s.parts.map(p => `${short(p.id)} ${p.region}`).join(', '), many(s.differences, 'base') + ' from yours',
      s.record_count && `${many(s.specimens, 'specimen')}${first ? ` named ${first[0]}${more.length ? ` and ${many(more.length, 'other name')}` : ''}` : ' without a name'}${places.length ? ` (${places.slice(0, 3).join('; ')})` : ''}`,
      ...s.parts.filter(p => p.samples).map(p => `${many(p.samples, 'public sample')} of ${many(p.studies, 'study', 'studies')} (${p.places.slice(0, 3).map(placeOf).join('; ')})${p.materials.length ? `: ${p.materials.slice(0, 3).map(m => m[0]).join(', ')}` : ''}`),
      s.parts.some(p => p.negative_controls) && `Also in ${many(sum(s, 'negative_controls'), 'negative control')}`, s.parts.some(p => p.likely_error) && 'Likely a machine error'].filter(Boolean).join('. ') + '.';
  }

  function drawing(t, one) {
    const wide = innerWidth >= NARROW, width = wide ? Math.min(620, Math.round(innerWidth * .42)) : 210, left = 34, at = left + width + 12;
    const { tips, lines, supports, scale, height } = layTree(t.root, { width, row: ROW }), n = x => x.toFixed(1), top = 6;
    const rows = tips.map(tip => {
      const s = t.of(tip.name), mine = tip.name.split(' ')[0] === 'QUERY', y = tip.y + top, x = tip.x + left;
      const lead = `<line class="to" x1="${n(x + 8)}" y1="${n(y)}" x2="${at - 6}" y2="${n(y)}"/>`;
      if (mine) return `<g class="mine"><rect class="hl" x="${at - 6}" y="${n(y - ROW / 2)}" width="100%" height="${ROW}"/>${lead}<path d="M${n(x - 5)} ${n(y)}l5 -6l5 6l-5 6z"/><text x="${at}" y="${n(y + 4)}">${E(one.name)} <tspan class="dim">your sequence</tspan></text></g>`;
      if (!s) return `<g>${lead}<text x="${at}" y="${n(y + 4)}">${E(tip.name)}</text></g>`;
      const name = s.names[0]?.[0], samples = sum(s, 'samples'), studies = Math.max(...s.parts.map(p => p.studies));
      const label = `${name ? styled(name).replaceAll('<i>', '<tspan font-style="italic">').replaceAll('</i>', '</tspan>') : short(s.parts[0].id)}${s.kinds.includes('types') ? ' <tspan class="type">type</tspan>' : ''} <tspan class="dim">${[s.specimens && many(s.specimens, 'specimen'), samples && `${many(samples, 'sample')} in ${many(studies, 'study', 'studies')}`].filter(Boolean).join(', ')}</tspan>`;
      return `<a href="/sequences/${s.parts[0].id}" target="_blank" rel="noopener" data-tip="${E(told(s))}"><rect class="hit" x="${at - 6}" y="${n(y - ROW / 2)}" width="100%" height="${ROW}"/>${lead}${mark(kindOf(s), +n(x), +n(y))}<text x="${at}" y="${n(y + 4)}">${label}</text></a>`;
    });
    // A round length for the scale bar, about a fifth of the tree's width.
    const step = scale ? [.1, .05, .02, .01, .005, .002, .001, .0005].find(s => s * scale <= width / 4) || .0005 : 0;
    const bar = step ? `<g class="bar"><path d="M${left} ${height + 22}h${n(step * scale)}"/><text x="${left}" y="${height + 38}">${+(step * 100).toFixed(2)}% change</text></g>` : '';
    return `<div class="treebox" tabindex="0" role="region" aria-label="Tree of ${many(tips.length, 'sequence')}" data-tree="${t.key}"><svg width="${at + (wide ? 560 : 420)}" height="${height + 46}">
<path class="limbs" d="${lines.map(([a, b, c, d]) => `M${n(a + left)} ${n(b + top)}L${n(c + left)} ${n(d + top)}`).join('')}"/>
${rows.join('')}${supports.filter(s => s.value >= SURE).map(s => `<text class="sure" x="${n(s.x + left - 3)}" y="${n(s.y + top - 3)}">${E(s.text)}</text>`).join('')}${bar}</svg></div>`;
  }

  const pick = (name, label, list) => `<label>${label} <select class="b" data-wish="${name}" id="tree-${name}">${list.map(([v, text]) => `<option value="${v}"${String(wish[name]) === String(v) ? ' selected' : ''}>${text}</option>`).join('')}</select></label>`;
  function tools(one, t) {
    const regions = one.result.placed ? one.result.pieces.map(p => p.region).filter(x => LOCI.of(x) === 'ITS') : [], in_ = t?.status === 'done' ? regionOf(t) : wish.region;
    return `<div class="wrap tools treetools">${regions.length > 1 ? `<div class="sw" role="group" aria-label="Region">${regions.map(r => `<button type="button" data-tree-region="${r}" aria-pressed="${in_ === r}">${r}</button>`).join('')}</div>` : ''}
${pick('include', 'Show', [['all', 'Specimens and public samples'], ['specimens', 'Specimens only'], ['samples', 'Public samples only']])}
${wish.include === 'specimens' ? '' : pick('studies', 'Public sequences found in', [[1, '1 study or more'], [2, '2 studies or more'], [3, '3 studies or more'], [5, '5 studies or more']])}
${pick('limit', 'Up to', [[100, '100 sequences'], [200, '200 sequences'], [400, '400 sequences']])}
${pick('method', 'Run', [['fast', 'quick'], ['full', 'full, with bootstrap']])}</div>`;
  }

  function panel(one) {
    const idle = (text, more = '') => `<div class="wrap idle"><p>${text}</p><div class="links">${more}</div></div>`;
    if (!one.result?.pieces?.some(p => LOCI.of(p.region) === 'ITS')) return idle('<b>There is no tree for this sequence.</b> Trees compare ITS1 or ITS2 only so far.');
    if (ready && !ready.ready) return idle('<b>Trees are not switched on here yet.</b>');
    const t = now(one), again = '<button type="button" class="b" data-tree-again>Try again</button>';
    if (!t || t.status === 'running') return `${tools(one, t)}${idle(`<b>Building the tree…</b> ${wish.method === 'full' ? 'A full run can take several minutes.' : 'A quick run usually takes under a minute.'} You can look at the other tabs while it runs.`)}`;
    if (t.status !== 'done') return `${tools(one, t)}${idle(`<b>The tree was not built.</b> ${E(t.message)}`, t.code === 'too_few' ? '' : again)}`;
    const { about } = t, held = about.sequences.length, inTree = layTree(t.root, { width: 1, row: 1 }).tips.length;
    const more = about.left_out.over_limit;
    return `${tools(one, t)}<div class="wrap">
<div class="legend treekey">${Object.entries(KINDS).map(([k, text]) => `<span><svg width="14" height="14" aria-hidden="true">${mark(k, 7, 7)}</svg>${text}</span>`).join('')}<span><b class="num">${SURE}</b> and up: how well a branch is supported, out of 100</span></div>
<p class="soft">${many(held, 'sequence')} and yours, compared over ${regionOf(t)}.${more ? ` ${F(more)} more fit, so these were taken from every distance up to ${about.difference * 100}%, the ones in the most specimens and studies first.` : ''}${inTree < held + 1 ? ` Dikarya left out ${many(held + 1 - inTree, 'sequence')}.` : ''}</p>
${drawing(t, one)}
<div class="links"><button type="button" class="b" data-tree-file="nwk">Download the tree (Newick)</button><button type="button" class="b" data-tree-file="fasta">Download its sequences (FASTA)</button>${t.page ? `<a class="b" href="${E(t.page)}" target="_blank" rel="noopener">Open in Dikarya</a>` : ''}</div>
<p class="fine">Built by <a href="https://dikarya.us" target="_blank" rel="noopener">Dikarya</a> with MAFFT, trimAl and IQ-TREE, and rooted as Dikarya roots it. Support is SH-aLRT${t.method === 'full' ? ', then ultrafast bootstrap' : ''}. Branches of no length are folded together. A name is the label on the specimen. A tree of one short region shows what is close to what, and is not proof of a species.</p></div>`;
  }

  function save(one, kind) {
    const t = now(one), text = kind === 'nwk' ? `${t.newick}\n` : [`>QUERY\n${t.about.query.bases}`, ...t.about.sequences.map(s => `>${s.label}\n${s.bases}`)].join('\n') + '\n';
    const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(new Blob([text], { type: 'text/plain' })), download: `datamine-tree.${kind}` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  /** A button or a choice of this tab. */
  function act(one, el) {
    const { treeRegion, treeFile, wish: name } = el.dataset;
    if (treeRegion) wish.region = treeRegion;
    if (name) wish[name] = ['studies', 'limit'].includes(name) ? Number(el.value) : el.value;
    if ('treeAgain' in el.dataset) delete one.trees[keyOf()];
    if (treeFile) save(one, treeFile); else if (treeRegion || name || 'treeAgain' in el.dataset) redraw();
  }

  /** The page is drawn anew on every change, so the tree's place is kept from before and put back after. */
  function before(out) { const at = out.querySelector('.treebox'); if (at) scrolls.set(at.dataset.tree, [at.scrollLeft, at.scrollTop]); }
  function after(out) {
    const at = out.querySelector('.treebox');
    if (!at) return;
    const was = scrolls.get(at.dataset.tree), mine = at.querySelector('.mine text');
    [at.scrollLeft, at.scrollTop] = was || [0, mine ? Math.max(0, mine.getAttribute('y') - at.clientHeight / 2) : 0];
  }
  return { start, box, panel, act, before, after };
}
if (typeof module !== 'undefined') module.exports = { readNewick, foldTree, layTree };
