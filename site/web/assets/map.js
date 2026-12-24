// Zoom and movement for the maps: buttons, double-click, dragging, and the keyboard's arrows. On a page, the mouse wheel still scrolls the page.
/**
 * Makes an <svg> map zoomable. `keys: false` leaves the arrow keys to the page, which then calls show() to keep a point in view.
 * `wheel: true` zooms with the mouse wheel, for a map in a window of its own. `moved` is called whenever the map has moved.
 */
function zoomMap(svg, { keys = true, wheel = false, moved = () => {} } = {}) {
  const MOST = 16, whole = svg.viewBox.baseVal;
  let [left, top, width, height] = [whole.x, whole.y, whole.width, whole.height];
  let zoom = 1, x = left + width / 2, y = top + height / 2;
  const box = document.createElement('div'), pad = document.createElement('div');
  box.className = 'mapbox';
  pad.className = 'zoom';
  pad.innerHTML = [['in', 'Zoom in', '+'], ['out', 'Zoom out', '−'], ['up', 'Move up', '↑'], ['left', 'Move left', '←'], ['all', 'Show the whole map', '⟲'], ['right', 'Move right', '→'], ['down', 'Move down', '↓']]
    .map(([to, label, sign]) => `<button type="button" data-to="${to}" aria-label="${label}" title="${label}">${sign}</button>`).join('');
  svg.replaceWith(box);
  box.append(svg, pad);

  const draw = () => {
    const w = width / zoom, h = height / zoom;
    x = Math.min(Math.max(x, left + w / 2), left + width - w / 2);
    y = Math.min(Math.max(y, top + h / 2), top + height - h / 2);
    svg.setAttribute('viewBox', `${x - w / 2} ${y - h / 2} ${w} ${h}`);
    // Dots grow a little and lines not at all, so that crowded places come apart.
    svg.style.setProperty('--dot', zoom ** -.8);
    svg.style.setProperty('--line', 1 / zoom);
    box.classList.toggle('zoomed', zoom > 1);
    pad.querySelector('[data-to=in]').disabled = zoom >= MOST;
    pad.querySelector('[data-to=out]').disabled = zoom <= 1;
    moved();
  };
  const at = e => new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse());
  /** Zooms by `by`, keeping the point p where it is on the screen. */
  const change = (by, p = { x, y }) => {
    const next = Math.min(MOST, Math.max(1, zoom * by));
    x = p.x + (x - p.x) * zoom / next;
    y = p.y + (y - p.y) * zoom / next;
    zoom = next;
    draw();
  };
  const move = (dx, dy) => { x += dx * width / zoom / 4; y += dy * height / zoom / 4; draw(); };
  const reset = () => { zoom = 1; draw(); };
  const STEPS = { up: [0, -1], down: [0, 1], left: [-1, 0], right: [1, 0] };

  pad.addEventListener('click', e => {
    const to = e.target.closest('button')?.dataset.to;
    if (to === 'in') change(2);
    else if (to === 'out') change(.5);
    else if (to === 'all') { reset(); pad.querySelector('[data-to=in]').focus({ preventScroll: true }); }
    else if (to) move(...STEPS[to]);
  });
  svg.addEventListener('dblclick', e => { e.preventDefault(); change(e.shiftKey ? .5 : 2, at(e)); });
  svg.addEventListener('mousedown', e => { if (e.detail > 1) e.preventDefault(); }); // a double-click would select text
  if (wheel) svg.addEventListener('wheel', e => { e.preventDefault(); change(Math.exp(-Math.max(-60, Math.min(60, e.deltaY * (e.deltaMode ? 30 : 1))) / 150), at(e)); }, { passive: false });
  if (keys) svg.tabIndex = 0;
  svg.addEventListener('keydown', e => {
    const step = keys && zoom > 1 && STEPS[e.key.replace('Arrow', '').toLowerCase()];
    if (e.key === '+' || e.key === '=') change(2);
    else if (e.key === '-') change(.5);
    else if (step) move(...step);
    else return;
    e.preventDefault();
  });

  let from = null, dragged = false;
  svg.addEventListener('pointerdown', e => {
    dragged = false;
    if (zoom > 1 && e.isPrimary && e.button === 0) from = { id: e.pointerId, px: e.clientX, py: e.clientY, x, y, scale: svg.getScreenCTM().a };
  });
  svg.addEventListener('pointermove', e => {
    if (from?.id !== e.pointerId) return;
    const dx = e.clientX - from.px, dy = e.clientY - from.py;
    if (!dragged && Math.hypot(dx, dy) < 6) return;
    if (!dragged) { dragged = true; svg.setPointerCapture(e.pointerId); box.classList.add('dragging'); }
    x = from.x - dx / from.scale; y = from.y - dy / from.scale;
    draw();
  });
  const stop = () => { from = null; box.classList.remove('dragging'); };
  svg.addEventListener('pointerup', stop);
  svg.addEventListener('pointercancel', stop);
  // Letting go after a drag is not a click on the dot underneath.
  svg.addEventListener('click', e => { if (dragged) { e.stopImmediatePropagation(); dragged = false; } }, true);
  draw();
  return {
    reset, get zoom() { return zoom; },
    /** Shows this part of the plane as the whole map: the `view` of land.json, which editions from before 2027 don't have. */
    frame(view) { if (view) { [left, top, width, height] = view; reset(); } },
    /** Moves the map only if the point is outside it. */
    show(px, py) {
      if (Math.abs(px - x) > width / zoom / 2.2 || Math.abs(py - y) > height / zoom / 2.2) { x = px; y = py; draw(); }
    },
  };
}
