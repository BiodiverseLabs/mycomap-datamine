/* Genus autocomplete for DataMine pages. Behaves like MycoMap.org's species search box
   (SpeciesSearchAutocomplete and HeroSpeciesSearch in MycoMap.org-Codebase): suggestions from the
   second letter, typed text marked, rank badge, arrow keys, Enter, Escape, a clear button.
   MycoMap.org asks /api/taxonomy-autocomplete; mockup pages can't, so the caller supplies the list.

   genusBox(input, list, onPick, options) -> {set(name), clear(), update(list)}
     input    an <input> or <textarea>
     list     [[genus, count], ...]; the count is shown beside the genus (use null for none)
     onPick   called with the chosen genus, or with '' when it is cleared
     options  {unit: 'sequences', active: text => boolean, max: 8, clear: true, none: text => string, find: text => promise}
              active says whether the text can be a genus at all (default: letters only);
              none is what the list says when no genus fits, a text or made from what was typed;
              find asks for the rows instead of looking in the list: [[name, count, 'Species'], ...], or null to show none */
(() => {
  const css = `.gb{position:relative}.gb-list{position:absolute;z-index:20;left:0;right:0;top:calc(100% + 4px);max-height:330px;overflow:auto;background:#fff;border:1px solid #d4c4b0;border-radius:10px;box-shadow:0 12px 30px #4a37282e;padding:4px 0;margin:0;list-style:none}
.gb-list li{display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:44px;padding:8px 14px;font:15px/1.35 ui-sans-serif,system-ui,"Segoe UI",sans-serif;color:#4a3728;cursor:pointer}
.gb-list li[aria-selected=true]{background:#f0ebe4}.gb-list em{font-style:italic;font-weight:600}.gb-list mark{background:#dcedc0;color:inherit;border-radius:2px}
.gb-list small{flex:none;font-size:13px;color:#6b5c4c}.gb-list small b{font-weight:400;background:#f8f5f0;border-radius:4px;padding:2px 6px;margin-left:8px}.gb-list .gb-none{cursor:default;color:#6b5c4c}
.gb-x{position:absolute;right:6px;top:6px;width:32px;height:32px;border:0;border-radius:50%;background:none;color:#6b5c4c;font:20px/1 ui-sans-serif,system-ui,sans-serif;cursor:pointer}.gb-x:hover{background:#f0ebe4;color:#4a3728}.gb-x[hidden]{display:none}`;
  let n = 0;
  window.genusBox = (input, list, onPick, o = {}) => {
    if (!document.getElementById('gb-css')) {
      const s = document.createElement('style'); s.id = 'gb-css'; s.textContent = css; document.head.append(s);
    }
    const id = 'gb' + ++n, active = o.active || (t => /^\p{L}[\p{L}-]*$/u.test(t)), max = o.max || 8;
    const wrap = document.createElement('div'); wrap.className = 'gb'; input.replaceWith(wrap); wrap.append(input);
    const ul = document.createElement('ul'); ul.className = 'gb-list'; ul.id = id; ul.hidden = true;
    ul.setAttribute('role', 'listbox'); ul.setAttribute('aria-label', 'Genera'); wrap.append(ul);
    const x = document.createElement('button'); x.type = 'button'; x.className = 'gb-x'; x.textContent = '\u00d7';
    x.setAttribute('aria-label', 'Clear search'); x.hidden = true; if (o.clear !== false) { wrap.append(x); input.style.paddingRight = '44px'; }
    for (const [k, v] of Object.entries({role: 'combobox', 'aria-autocomplete': 'list', 'aria-expanded': 'false', 'aria-controls': id, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false'})) input.setAttribute(k, v);
    let rows = [], at = -1, picked = '', asked = 0;
    const show = open => { ul.hidden = !open; input.setAttribute('aria-expanded', open); if (!open) { at = -1; input.removeAttribute('aria-activedescendant'); } };
    const mark = i => {
      at = i; [...ul.children].forEach((li, k) => li.setAttribute('aria-selected', k === i));
      if (i >= 0) { input.setAttribute('aria-activedescendant', id + '-' + i); ul.children[i].scrollIntoView({block: 'nearest'}); }
      else input.removeAttribute('aria-activedescendant');
    };
    const find = q => {
      const t = q.toLowerCase(), pre = [], mid = [];
      for (const r of list) { const k = r[0].toLowerCase().indexOf(t); if (!k) pre.push(r); else if (k > 0) mid.push(r); }
      const by = (a, b) => (b[0].length === q.length) - (a[0].length === q.length) || (b[1] || 0) - (a[1] || 0) || a[0].localeCompare(b[0]);
      return [...pre.sort(by), ...mid.sort(by)].slice(0, max);
    };
    const draw = () => {
      const q = input.value.trim(); x.hidden = !input.value;
      if (q.length < 2 || !active(q)) { rows = []; return show(false); }
      if (!o.find) return fill(q, find(q));
      const mine = ++asked;
      setTimeout(() => { if (mine === asked) o.find(q).then(found => { if (mine === asked && input === document.activeElement && input.value.trim() === q) { if (found) fill(q, found); else show(false); } }); }, 150);
    };
    const fill = (q, found) => {
      rows = found; ul.textContent = '';
      rows.forEach(([g, c, rank], i) => {
        const li = document.createElement('li'); li.id = id + '-' + i; li.setAttribute('role', 'option'); li.setAttribute('aria-selected', 'false');
        const k = g.toLowerCase().indexOf(q.toLowerCase()), em = document.createElement('em'), m = document.createElement('mark');
        m.textContent = g.slice(k, k + q.length); if (k < 0) em.append(g); else em.append(g.slice(0, k), m, g.slice(k + q.length));
        const s = document.createElement('small'), b = document.createElement('b'); b.textContent = rank || 'Genus';
        if (c != null) s.append(Number(c).toLocaleString('en-US') + (o.unit ? ' ' + o.unit : '')); s.append(b); li.append(em, s);
        li.onmousedown = e => e.preventDefault(); li.onclick = () => pick(g); li.onmousemove = () => { if (at !== i) mark(i); }; ul.append(li);
      });
      if (!rows.length) { const li = document.createElement('li'); li.className = 'gb-none'; li.textContent = (typeof o.none === 'function' ? o.none(q) : o.none) || 'No genus with that name here'; ul.append(li); }
      at = -1; show(true);
    };
    const pick = g => { asked++; picked = g; input.value = g; x.hidden = !g; show(false); onPick(g); };
    input.addEventListener('input', e => { draw(); if (picked && input.value.trim() !== picked) { picked = ''; if (!input.value.trim()) onPick(''); } });
    input.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown' && rows.length) { e.preventDefault(); if (ul.hidden) show(true); mark(Math.min(at + 1, rows.length - 1)); }
      else if (e.key === 'ArrowUp' && !ul.hidden) { e.preventDefault(); mark(Math.max(at - 1, 0)); }
      else if (e.key === 'Escape' && !ul.hidden) { e.preventDefault(); show(false); }
      else if (e.key === 'Enter' && !ul.hidden) {
        const hit = at >= 0 ? rows[at] : rows.find(r => r[0].toLowerCase() === input.value.trim().toLowerCase());
        if (hit) { e.preventDefault(); e.stopImmediatePropagation(); pick(hit[0]); }
      }
    });
    input.addEventListener('focus', () => { if (input.value.trim() !== picked) draw(); });
    input.addEventListener('blur', () => show(false));
    x.onclick = () => { input.value = ''; picked = ''; x.hidden = true; show(false); onPick(''); input.focus(); };
    return {set: g => { picked = g; input.value = g; x.hidden = !g; show(false); }, clear: () => x.onclick(), update: l => { list = l; }};
  };
})();
