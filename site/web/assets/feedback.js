// The feedback panel. A Feedback button in the beta line opens it beside the page, which stays usable; on a phone it is a sheet over the page.
// server/src/feedback.rs saves what is sent and emails it. Nothing is stored in the browser: a draft lives as long as the page.
{
const icon = d => `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
const BUBBLE = icon('<path d="M20 11.5a7.5 7.5 0 0 1-11 6.6L4 19.5l1.4-4.6A7.5 7.5 0 1 1 20 11.5z"/>');
const KINDS = {
  idea: ['Idea', '<path d="M9 18h6M10 21h4M8.5 14.5A6 6 0 1 1 15.5 14.5c-.6.5-.9 1-1 1.5h-5c-.1-.5-.4-1-1-1.5z"/>', 'What would make DataMine more useful to you?', 'I wish I could…'],
  problem: ['Problem', '<path d="M12 8v5M12 16.5v.01M10.3 4.2 2.9 17a2 2 0 0 0 1.7 3h14.8a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0z"/>', 'What went wrong?', 'What you did, and what you expected to see'],
  question: ['Question', '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.6 2.2c-.7.4-1.1.9-1.1 1.8M12 16.5v.01"/>', 'What would you like to know?', 'Ask about a sequence, a study or how something works'],
};
const MOST = 4000, COLORS = ['#96c43f', '#4f7a16', '#a36a48', '#c3d79d'];

document.body.insertAdjacentHTML('beforeend', `<button type="button" class="fb-float">${BUBBLE}Feedback</button><div class="fb-veil"></div>
<div class="fb" role="dialog" aria-labelledby="fb-title"><div class="fb-seq" aria-hidden="true">${Array.from({ length: 56 }, (_, i) => `<i style="--h:${[7, 13, 9, 16, 11, 6, 14][i * 5 % 7]}px;--c:${COLORS[i * 7 % 11 % 4]}"></i>`).join('')}</div><div class="fb-body">
<form id="fb-form" novalidate><div class="fb-head"><div><h2 id="fb-title">Help shape DataMine</h2><p>It’s new, and what you tell us decides what comes next.</p></div><button type="button" class="fb-x" aria-label="Close">${icon('<path d="M6 6l12 12M18 6 6 18"/>')}</button></div>
<fieldset><legend class="fb-hide">Kind of message</legend><div class="fb-kinds">${Object.entries(KINDS).map(([k, [name, d]]) => `<label><input type="radio" name="kind" value="${k}"${k === 'idea' ? ' checked' : ''}>${icon(d)}${name}</label>`).join('')}</div></fieldset>
<div class="fb-fields"><label class="fb-l" for="fb-text"></label><textarea id="fb-text" maxlength="${MOST}" aria-describedby="fb-text-why"></textarea><p class="fb-left" hidden></p><p class="fb-why" id="fb-text-why" hidden>Write a few words first.</p>
<label class="fb-page"><span>Include this page: <b></b></span><input type="checkbox" role="switch" id="fb-page" checked></label>
<p class="fb-link" hidden>The link of this search goes with it, so we can see the sequences you searched for.</p>
<label class="fb-l" for="fb-mail" style="margin-top:8px">Email <span>if you’d like a reply</span></label><input type="email" id="fb-mail" autocomplete="email" placeholder="you@example.org" aria-describedby="fb-mail-why"><p class="fb-why" id="fb-mail-why" hidden>That email address doesn’t look complete.</p>
<input class="fb-hide" id="fb-website" aria-hidden="true" tabindex="-1" autocomplete="off"></div>
<div class="fb-bad" role="alert" hidden>${icon('<circle cx="12" cy="12" r="9"/><path d="M12 7.5v5M12 16v.01"/>')}<div><strong>That didn’t send.</strong><span id="fb-reason"></span> Your message is still here.<br><button type="button" id="fb-copy">Copy my message</button></div></div>
<button class="fb-send"></button><p class="fb-fine">No account needed. We use your email only to reply.</p></form>
<div class="fb-done" hidden>${icon('<circle cx="12" cy="12" r="10.5"/><path d="m7.5 12.3 3.2 3.2 6-6.6"/>').replace('<svg', '<svg class="fb-tick"')}<h2 tabindex="-1">Thank you</h2><p id="fb-thanks"></p><p class="fb-said"></p><div class="fb-next"><button type="button" id="fb-more">Send another</button><button type="button" id="fb-back">Back to the page</button></div></div>
</div></div>`);

const $ = s => document.querySelector(s), box = $('.fb'), form = $('#fb-form'), text = $('#fb-text'), mail = $('#fb-mail'), send = $('.fb-send'), bars = [...document.querySelectorAll('.fb-seq i')];
const opener = $('.fb-open'), float = $('.fb-float'), veil = $('.fb-veil'), phone = matchMedia('(max-width:600px)');
const others = [...document.body.children].filter(e => ![box, veil].includes(e) && !/SCRIPT|STYLE/.test(e.tagName));
let state = 'open', from = opener, pace = 0, address = '';

const kind = () => form.elements.kind.value;
const light = share => bars.forEach((b, i) => b.classList.toggle('lit', i < share * bars.length));
const isOn = () => box.classList.contains('on');
const mark = () => { opener.classList.toggle('draft-kept', !isOn() && Boolean(text.value.trim()) && state !== 'sent'); };
const ask = () => { [, , $('label[for=fb-text]').textContent, text.placeholder] = KINDS[kind()]; };
// What is sent is the address that was named last, not one that the page has moved to since. Programs fill in #fb-website; people don't see it.
const about = () => {
  address = location.pathname + location.search + location.hash;
  $('.fb-page b').textContent = document.title.replace(/ \| MycoMap DataMine$/, '');
  $('.fb-link').hidden = !$('#fb-page').checked || !/^\/search\/./.test(address);
};
const deliver = async () => {
  let answer;
  try {
    answer = await fetch('/api/v1/feedback', { method: 'POST', headers: { 'content-type': 'application/json' }, signal: AbortSignal.timeout(20000),
      body: JSON.stringify({ kind: kind(), message: text.value.trim(), email: mail.value.trim() || null, page: $('#fb-page').checked ? address : null, website: $('#fb-website').value }) });
  } catch { throw new Error('Check your connection and try again.'); }
  if (!answer.ok) throw new Error((await answer.json().catch(() => null))?.error?.message || 'Try again in a moment.');
};
const show = next => {
  state = next;
  clearInterval(pace);
  for (const s of ['sending', 'sent', 'error']) box.classList.toggle(s, s === next);
  form.hidden = next === 'sent';
  $('.fb-done').hidden = next !== 'sent';
  $('.fb-bad').hidden = next !== 'error';
  text.readOnly = mail.readOnly = next === 'sending';
  for (const e of form.querySelectorAll('[name=kind],#fb-page')) e.disabled = next === 'sending';
  send.setAttribute('aria-disabled', next === 'sending');
  send.innerHTML = next === 'sending' ? 'Sending…' : next === 'error' ? 'Try again' : `Send${icon('<path d="M5 12h14M13 6l6 6-6 6"/>')}`;
  if (next === 'open') light(0);
  if (next === 'sent') {
    light(1);
    $('#fb-thanks').textContent = mail.value.trim() ? `Your message is with us. If it needs an answer, we’ll write to ${mail.value.trim()}.` : 'Your message is with us.';
    $('.fb-said').textContent = text.value.trim();
    if (isOn()) $('.fb-done h2').focus({ preventScroll: true });
  }
  if (next === 'error') { light(.62); $('.fb-body').scrollTop = 1e4; }
  if (next === 'sending') { let share = 0; light(0); pace = setInterval(() => light(share += (.92 - share) * .09), 60); }
};
const place = () => box.style.setProperty('--fb-top', `${Math.round(Math.max($('.preview').getBoundingClientRect().bottom, 0) + $('.site-head').offsetHeight + 14)}px`);
const open = by => {
  from = by || opener;
  place(); about();
  box.classList.add('on'); veil.classList.add('on'); float.classList.remove('on');
  opener.setAttribute('aria-expanded', 'true');
  box.setAttribute('aria-modal', phone.matches);
  for (const e of others) e.inert = phone.matches;
  mark();
  // On a phone the keyboard would cover half of the sheet before it is read.
  if (state !== 'sent') (phone.matches ? $('.fb-x') : text).focus({ preventScroll: true });
};
const close = () => {
  if (!isOn()) return;
  box.classList.remove('on'); veil.classList.remove('on');
  opener.setAttribute('aria-expanded', 'false');
  for (const e of others) e.inert = false;
  mark(); away();
  if (state === 'sent') fresh();
  (float.classList.contains('on') ? float : from === float ? opener : from).focus({ preventScroll: true });
};
const fresh = () => { form.reset(); ask(); check(true); show('open'); mark(); };
const away = () => float.classList.toggle('on', !isOn() && $('.preview').getBoundingClientRect().bottom < 0);
const check = quiet => {
  const noText = !text.value.trim(), noMail = Boolean(mail.value.trim()) && !/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(mail.value.trim());
  for (const [field, wrong] of [[text, noText], [mail, noMail]]) {
    field.setAttribute('aria-invalid', wrong && !quiet);
    $(`#${field.id}-why`).hidden = !wrong || quiet;
  }
  const left = MOST - text.value.length;
  $('.fb-left').hidden = left > 400;
  $('.fb-left').textContent = `${left} characters left`;
  return noText ? text : noMail ? mail : null;
};

form.addEventListener('submit', async e => {
  e.preventDefault();
  if (state === 'sending') return;
  const wrong = check(false);
  if (wrong) return wrong.focus();
  show('sending');
  try {
    await deliver();
    show('sent');
  } catch (e) { $('#fb-reason').textContent = e.message; show('error'); }
});
form.addEventListener('change', e => { if (e.target.name === 'kind') { ask(); if (!phone.matches) text.focus(); } });
form.addEventListener('input', () => { check(true); about(); });
text.addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) form.requestSubmit(); });
$('#fb-copy').onclick = async e => { const b = e.target; try { await navigator.clipboard.writeText(text.value); b.textContent = 'Copied'; } catch { text.select(); b.textContent = 'Selected. Copy it from here'; } setTimeout(() => { b.textContent = 'Copy my message'; }, 2500); };
$('#fb-more').onclick = () => { fresh(); text.focus(); };
$('#fb-back').onclick = $('.fb-x').onclick = veil.onclick = close;
opener.onclick = () => isOn() ? close() : open(opener);
float.onclick = () => open(float);
document.addEventListener('keydown', e => { if (e.key === 'Escape') close(); });
addEventListener('scroll', () => { away(); if (isOn()) place(); }, { passive: true });
phone.addEventListener('change', () => { for (const e of others) e.inert = isOn() && phone.matches; place(); });
ask(); show('open'); away();
}
