// Shows the parts of a page about 18S and 28S when the edition holds them.
fetch('/data/facts.json').then(r => r.json()).then(facts => {
  if (!facts.loci) return;
  for (const part of document.querySelectorAll('[data-loci]')) part.hidden = false;
  // A link to one of these parts found nothing to scroll to while they were hidden.
  const asked = location.hash && document.getElementById(location.hash.slice(1));
  if (asked?.closest('[data-loci]')) asked.scrollIntoView();
}).catch(() => {});
