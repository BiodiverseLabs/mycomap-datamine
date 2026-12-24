// What the Places page's scripts share: a search box with suggestions, and what the address keeps.
// The same behaviour as MycoMap.org's species search box: 2 letters, a short pause, names that start with them, applied only when picked or on Enter.
function complete(id, find, pick) {
  const i = document.getElementById(id),
    l = document.getElementById(id + '-l'),
    E = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => '&#' + c.charCodeAt(0) + ';'),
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
/** Puts these values in the address after #, and takes the empty ones out. What else is there stays. */
function keepInAddress(values) {
  const q = new URLSearchParams(location.hash.slice(1));
  for (const [k, v] of Object.entries(values)) v ? q.set(k, v) : q.delete(k);
  if (`#${q}` !== (location.hash || '#')) history.replaceState(null, '', q.size ? `#${q}` : location.pathname);
}
/** The places that the lists at the top of the Places page know, filled by leads.js, which then sends the document a "leads" event. */
const leadPlaces = new Set();
