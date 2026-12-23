// MycoMap.org's own table of a MycoBLAST search, shown in a frame in the classic view, so that both sites show the same one.
// The frame says { type: 'shown', matches } once its table is there, or { type: 'failed' }. When it doesn't answer, the page shows
// DataMine's table of the same matches. { type: 'size', height } gives the height of all it holds, now and whenever that changes, so that
// only the page scrolls. Until it says so, the frame is as high as the window and scrolls inside. search.js calls theirTables() once.

/** `after` is what the frame comes under. A frame starts again when it is moved, so each stays where it is while the page is drawn anew. */
function theirTables({ after, redraw }) {
  const WAIT = 8000, MOST = 5, TALLEST = 200000; // milliseconds, frames kept at a time, and pixels
  const frames = new Map(), place = Object.assign(document.createElement('div'), { className: 'theirs', hidden: true });
  let silent = false, wanted = '';
  after.after(place);

  function settle(key, status, matches) {
    const one = frames.get(key);
    clearTimeout(one.timer);
    Object.assign(one, { status, matches });
    if (status === 'ours') one.frame.remove();
    if (key === wanted) redraw();
  }
  function open(key, search, db, name) {
    const { origin, pathname } = new URL(search.address), frame = document.createElement('iframe');
    frame.src = `${origin}/embed${pathname}?db=${db}`;
    frame.setAttribute('aria-label', `${name} matches on MycoMap.org`); // a title would show over the rows as a tooltip
    frame.allow = 'clipboard-write';
    // One that never answers is not there, or can't be shown here. The next one would only be waited for again.
    const timer = setTimeout(() => { silent = true; settle(key, 'ours'); }, WAIT);
    frames.set(key, { frame, origin, timer, status: 'waiting', found: search.matches.length });
    place.append(frame);
    for (const [old, { frame, timer }] of [...frames].slice(0, -MOST)) { clearTimeout(timer); frame.remove(); frames.delete(old); }
  }
  addEventListener('message', e => {
    const [key, one] = [...frames].find(([, x]) => x.frame.contentWindow && x.frame.contentWindow === e.source) || [];
    if (!one || e.origin !== one.origin) return;
    const { type, matches, height } = e.data || {};
    // A frame out of sight has no height to go by.
    if (type === 'size' && height > 0 && !one.frame.hidden) one.frame.style.height = `${Math.min(Math.ceil(height), TALLEST)}px`;
    // A table without a match, when there are some, would hide them.
    if (type === 'failed' || (type === 'shown' && !matches && one.found)) settle(key, 'ours');
    else if (type === 'shown' && (one.status !== 'shown' || one.matches !== matches)) settle(key, 'shown', Number(matches));
  });

  const keyOf = (search, db) => `${search.address} ${db}`;
  return {
    /** How a finished search's table stands: 'waiting', 'shown', or 'ours' for DataMine's own. Asking for it opens its frame. */
    status(search, db, name) {
      const key = keyOf(search, db);
      if (!frames.has(key)) {
        if (silent) return 'ours';
        open(key, search, db, name);
      }
      return frames.get(key).status;
    },
    /** How many matches its table lists, once it is shown. */
    matches: (search, db) => frames.get(keyOf(search, db))?.matches,
    /** Shows one frame under the page, or none. While it loads it has its full size but is out of sight. */
    show(search, db) {
      wanted = search ? keyOf(search, db) : '';
      const one = frames.get(wanted);
      place.hidden = !one || one.status === 'ours';
      place.classList.toggle('waiting', one?.status === 'waiting');
      for (const x of frames.values()) x.frame.hidden = x !== one;
    },
  };
}
