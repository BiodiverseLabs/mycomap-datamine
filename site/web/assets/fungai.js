// FungAI on the home page: MycoMap.org's own chat, in a frame, so that a change to it there shows here too. The frame says
// { type: 'ready' } once and { type: 'size', height } whenever its height changes, so that only this page scrolls. Who is asking is
// between the frame and MycoMap.org: this page never learns the question, the answer or the person.
{
  const ORG = 'https://mycomap.org', WAIT = 12000, TALLEST = 200000; // milliseconds, and pixels
  const place = document.getElementById('fa-chat'), instead = document.getElementById('fa-instead');
  let frame, timer;

  function open() {
    frame = document.createElement('iframe');
    frame.src = `${ORG}/embed/fungai`;
    frame.setAttribute('aria-label', 'FungAI chat'); // a title would show over the chat as a tooltip
    frame.allow = 'clipboard-write';
    // The link to MycoMap.org shows when the chat never answers, and goes again if it was only slow.
    timer = setTimeout(() => { instead.hidden = false; place.hidden = true; }, WAIT);
    place.append(frame);
  }
  addEventListener('message', e => {
    if (!frame || e.origin !== ORG || e.source !== frame.contentWindow) return;
    const { type, height } = e.data || {};
    if (type !== 'ready' && type !== 'size') return;
    clearTimeout(timer);
    instead.hidden = true;
    place.hidden = false;
    if (type === 'size' && height > 0) frame.style.height = `${Math.min(Math.ceil(height), TALLEST)}px`;
  });

  // The chat is a whole page of its own, so it is fetched only when someone comes near it.
  if (!('IntersectionObserver' in window)) open();
  else {
    const near = new IntersectionObserver(seen => { if (seen.some(x => x.isIntersecting)) { near.disconnect(); open(); } }, { rootMargin: '600px' });
    near.observe(place);
  }
}
