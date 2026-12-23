// The FungAI box on the home page. FungAI runs on MycoMap.org; /api/v1/fungai passes questions to it and its answers back as they are written.
{
const $ = id => document.getElementById(id), box = $('fungai'), form = $('fa-form'), area = $('fa-q');
const ORG = 'https://mycomap.org', KEPT = 'datamine-fungai';
const QUESTIONS = ['Where has Hericium coralloides DNA turned up?', 'Show me a widespread fungus with no specimen', 'How many species of Psathyrella are in Indiana?', 'What has been sampled in Michigan?'];
/** Photos are made this small together, so that a question fits in one request to this server. */
const ROOM = 900_000, MOST_PHOTOS = 4;
const THUMB = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10v11M15 6l-1 4h6a2 2 0 0 1 2 2l-2 7a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3l4-8a3 3 0 0 1 4 4z"/></svg>';
const E = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);

// ---------------------------------------------------------------- an answer's text

/** Where a link in an answer goes. A path belongs to MycoMap.org, where the answer was written. Only web addresses are links. */
function address(to) {
  if (/^\/(?![/\\])/.test(to)) return ORG + to;
  try { const u = new URL(to); return ['https:', 'http:'].includes(u.protocol) ? u.href : null; } catch { return null; }
}
const styled = text => E(text).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/(^|[^*])\*(?!\s)(.+?)\*(?!\*)/g, '$1<i>$2</i>').replace(/`(.+?)`/g, '<code>$1</code>');
/** Links are taken out first and everything else is escaped, so an answer can never put markup of its own on the page. */
function inline(text) {
  return text.split(/(\[[^\]]+\]\([^)\s]+\))/).map((part, i) => {
    if (i % 2 === 0) return styled(part);
    const [, words, to] = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(part), at = address(to);
    if (!at) return styled(words);
    return `<a href="${E(at)}"${new URL(at).origin === location.origin ? '' : ' target="_blank" rel="noopener"'}>${styled(words)}</a>`;
  }).join('');
}
const cells = line => line.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim());
const isNumber = c => /^[~<>]?[\d,.]+\s?%?$/.test(c.replace(/\*/g, ''));
function table(head, rows) {
  const right = head.map((_, i) => i > 0 && rows.length > 0 && rows.every(r => !r[i] || isNumber(r[i])));
  const row = (list, tag) => `<tr>${head.map((_, i) => `<${tag}${right[i] ? ' class="r"' : ''}>${inline(list[i] ?? '')}</${tag}>`).join('')}</tr>`;
  return `<div class="fa-wide" tabindex="0"><table><thead>${row(head, 'th')}</thead><tbody>${rows.map(r => row(r, 'td')).join('')}</tbody></table></div>`;
}
function blocks(text) {
  const lines = text.replace(/\r/g, '').split('\n'), out = [];
  for (let i = 0; i < lines.length;) {
    const line = lines[i], item = /^\s*(?:([-*•])|\d+[.)])\s+(.*)$/;
    if (line.includes('|') && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(lines[i + 1] ?? '')) {
      const head = cells(line), rows = [];
      for (i += 2; i < lines.length && lines[i].includes('|'); i++) rows.push(cells(lines[i]));
      out.push(table(head, rows));
    } else if (item.test(line)) {
      const bullet = Boolean(item.exec(line)[1]), items = [];
      for (let m; i < lines.length && (m = item.exec(lines[i])) && Boolean(m[1]) === bullet; i++) items.push(`<li>${inline(m[2])}</li>`);
      out.push(bullet ? `<ul>${items.join('')}</ul>` : `<ol>${items.join('')}</ol>`);
    } else {
      const title = /^#{1,4}\s+(.*)$/.exec(line);
      if (title) out.push(`<h3>${inline(title[1])}</h3>`);
      else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
      i++;
    }
  }
  return out.join('');
}
/** An answer's text, a chart's numbers as a table, and the questions it offers next. A part still being written is held back. */
function read(answer) {
  const next = [], json = t => { try { return JSON.parse(t); } catch { return null; } };
  let text = answer.replace(/```followups\s*([\s\S]*?)```/g, (_, t) => {
    const list = json(t);
    if (Array.isArray(list)) next.push(...list.filter(q => typeof q === 'string' && q.trim() && q.length <= 120).slice(0, 3));
    return '';
  }).replace(/```chart\s*([\s\S]*?)```/g, (_, t) => {
    const c = json(t);
    if (!Array.isArray(c?.data)) return '';
    const x = c.xKey || 'name', y = c.yKey || 'value', plain = v => String(v ?? '').replace(/\|/g, '/');
    return `\n${c.title ? `### ${c.title}\n` : ''}| ${plain(x)} | ${plain(y)} |\n| --- | --- |\n${c.data.map(d => `| ${plain(d[x])} | ${plain(d[y])} |`).join('\n')}\n`;
  });
  const open = text.search(/```(chart|followups|[a-z]*$)/);
  if (open >= 0 && (text.slice(0, open).split('```').length - 1) % 2 === 0) text = text.slice(0, open);
  return { html: blocks(text.trim()), next };
}

// ---------------------------------------------------------------- the conversation

let turns = [], session = crypto.randomUUID(), photos = [], asking = null, signedIn = false;
const keep = () => { try { sessionStorage.setItem(KEPT, JSON.stringify({ session, turns: turns.filter(t => t.done).map(({ q, answer, log, rating }) => ({ q, answer, log, rating, done: true })) })); } catch { /* storage is blocked or full: the conversation lasts until the page is left */ } };
function restore() {
  try { const was = JSON.parse(sessionStorage.getItem(KEPT)); if (was?.turns?.length) ({ session, turns } = was); } catch { /* nothing was kept */ }
}
const pill = q => `<button type="button" class="pill">${E(q)}</button>`;
const looking = tool => /datamine/i.test(tool) ? 'Checking DataMine…' : /blast|sequence/i.test(tool) ? 'Checking sequences…' : /library|paper/i.test(tool) ? 'Checking the Library…' : 'Checking MycoMap…';

function drawTurn(t) {
  const { html } = read(t.answer);
  t.at.querySelector('.fa-say').innerHTML = html;
  const busy = t.at.querySelector('.fa-busy');
  busy.hidden = t.done || Boolean(t.answer && !t.busy);
  busy.textContent = t.busy || 'Thinking…';
  const rate = t.at.querySelector('.fa-rate');
  rate.hidden = !(t.done && t.log);
  for (const b of rate.querySelectorAll('button')) b.setAttribute('aria-pressed', Number(b.dataset.r) === t.rating);
}
function draw() {
  $('fa-list').innerHTML = '';
  for (const t of turns) {
    t.at = document.createElement('div');
    t.at.className = 'fa-turn';
    t.at.innerHTML = `<div class="fa-ask"><img class="fa-who" alt=""><b></b><span>${(t.photos || []).map(p => `<img src="${p}" alt="Your photo">`).join('')}</span></div><p class="fa-busy"></p><div class="fa-say"></div><div class="fa-rate">Was this helpful?<button type="button" class="fa-ic" data-r="1" aria-label="Helpful">${THUMB}</button><button type="button" class="fa-ic" data-r="-1" aria-label="Not helpful">${THUMB}</button></div>`;
    t.at.querySelector('.fa-who').src = box.querySelector('.fa-title img').src;
    t.at.querySelector('b').textContent = t.q || 'What is this?';
    for (const b of t.at.querySelectorAll('.fa-rate button')) b.onclick = () => rate(t, Number(b.dataset.r));
    $('fa-list').append(t.at);
    drawTurn(t);
  }
  frame();
}
/** Everything around the answers. */
function frame() {
  const last = turns.at(-1), asked = new Set(turns.map(t => t.q));
  $('fa-talk').hidden = $('fa-foot').hidden = !last;
  $('fa-try').innerHTML = last ? '' : `<span>Try:</span>${QUESTIONS.map(pill).join('')}`;
  const next = last?.done ? read(last.answer).next : [];
  $('fa-more').innerHTML = !last?.done ? '' : (next.length ? next : QUESTIONS).filter(q => !asked.has(q)).slice(0, 3).map(pill).join('');
  area.placeholder = last ? 'Ask another question…' : innerWidth < 600 ? 'Ask a question…' : 'Ask a question, or paste a sequence…';
  $('fa-send').setAttribute('aria-label', asking ? 'Stop' : 'Ask');
  $('fa-send').innerHTML = asking ? '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>' : SEND;
  $('fa-on').href = `${ORG}/fungai?thread=${encodeURIComponent(session)}`;
}
const SEND = $('fa-send').innerHTML;
const say = text => { $('fa-msg').textContent = text; };
/** Puts a question that got no answer back in the box, so that it isn't lost. */
function giveBack(t, why) {
  turns = turns.filter(x => x !== t);
  if (!area.value) { area.value = t.q; grow(); }
  if (!photos.length) { photos = t.photos || []; drawPhotos(); }
  say(why);
}

async function ask(text) {
  const q = text.trim();
  if (asking || !q && !photos.length) return;
  if (!signedIn) { say('Asking FungAI here needs a MycoMap sign-in.'); return; }
  const before = turns.flatMap(t => [{ role: 'user', content: t.q || 'What is this?' }, { role: 'model', content: t.answer }]);
  const t = { q, photos, answer: '', busy: '', done: false }, stop = asking = new AbortController();
  const body = { userMessage: q, messages: before.slice(-20), sessionId: session, ...(photos.length && { images: photos.map(p => ({ mediaType: 'image/jpeg', data: p.split(',')[1] })) }) };
  turns.push(t);
  photos = []; drawPhotos(); area.value = ''; grow(); say(''); draw();
  let failed = '';
  try {
    const answer = await fetch('/api/v1/fungai', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body), signal: stop.signal });
    if (!answer.ok) throw new Error((await answer.json().catch(() => null))?.error?.message || 'FungAI can’t be reached right now. Try again in a moment.');
    const words = answer.body.pipeThrough(new TextDecoderStream()).getReader();
    for (let rest = ''; !t.done && !failed;) {
      const { value, done } = await words.read();
      if (done) break;
      const events = (rest + value).split('\n\n');
      rest = events.pop();
      for (const event of events) {
        const data = event.split('\n').filter(l => l.startsWith('data:')).map(l => l.slice(5)).join('\n');
        if (!data) continue; // a sign of life
        const e = JSON.parse(data);
        if (e.type === 'delta') { t.answer += e.text; t.busy = ''; }
        else if (e.type === 'reset') { t.answer = ''; t.busy ||= 'Thinking…'; }
        else if (e.type === 'status') t.busy = looking(String(e.tool));
        else if (e.type === 'done') Object.assign(t, { answer: e.response ?? t.answer, log: e.chatLogId, busy: '', done: true });
        else if (e.type === 'error') failed = e.error || 'Something went wrong. Try again.';
      }
      if (turns.includes(t)) drawTurn(t);
    }
    if (!t.done && !failed) failed = 'The answer broke off. Try again.';
  } catch (e) {
    failed = stop.signal.aborted ? 'Stopped.' : e instanceof TypeError ? 'FungAI can’t be reached right now. Try again in a moment.' : e.message;
  }
  if (asking !== stop) return; // started over meanwhile
  asking = null;
  if (failed) { giveBack(t, failed); draw(); return; }
  drawTurn(t); frame(); keep();
}
function startOver() {
  asking?.abort(); asking = null;
  turns = []; session = crypto.randomUUID(); photos = [];
  try { sessionStorage.removeItem(KEPT); } catch { /* nothing was kept */ }
  say(''); drawPhotos(); draw(); area.focus();
}
async function rate(t, rating) {
  const was = t.rating;
  t.rating = was === rating ? 0 : rating; drawTurn(t);
  const answer = await fetch(`/api/v1/fungai/${t.log}/feedback`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ rating: t.rating, sessionId: session }) }).catch(() => null);
  if (answer?.ok) keep(); else { t.rating = was; drawTurn(t); say('That could not be saved. Try again in a moment.'); }
}

// ---------------------------------------------------------------- the box

function grow() { area.style.height = '46px'; if (area.value) area.style.height = `${Math.min(area.scrollHeight, 220)}px`; }
/** A photo as a JPEG whose text is at most `room` characters. */
async function shrink(file, room) {
  const picture = await createImageBitmap(file);
  for (let side = 1600; ; side = Math.round(side * .75)) {
    const by = Math.min(1, side / Math.max(picture.width, picture.height)), c = document.createElement('canvas');
    c.width = Math.max(1, Math.round(picture.width * by)); c.height = Math.max(1, Math.round(picture.height * by));
    const ink = c.getContext('2d');
    ink.fillStyle = '#fff'; ink.fillRect(0, 0, c.width, c.height); ink.drawImage(picture, 0, 0, c.width, c.height);
    const made = c.toDataURL('image/jpeg', .82);
    if (made.length <= room || side < 200) return made;
  }
}
async function add(files) {
  const some = [...files].filter(f => f.type.startsWith('image/')), left = MOST_PHOTOS - photos.length;
  if (some.length > left) say(`Up to ${MOST_PHOTOS} photos fit in one question.`);
  for (const f of some.slice(0, Math.max(0, left))) {
    try { photos.push(await shrink(f, ROOM / MOST_PHOTOS)); } catch { say('That photo could not be opened. Try a JPEG or PNG.'); }
  }
  drawPhotos();
}
function drawPhotos() {
  $('fa-photos').innerHTML = photos.map((p, i) => `<button type="button" aria-label="Remove photo ${i + 1}"><img src="${p}" alt=""></button>`).join('');
  [...$('fa-photos').children].forEach((b, i) => { b.onclick = () => { photos.splice(i, 1); drawPhotos(); }; });
}

form.onsubmit = e => { e.preventDefault(); if (asking) asking.abort(); else ask(area.value); };
area.oninput = grow;
area.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!asking) ask(area.value); } };
area.onpaste = e => { if (e.clipboardData.files.length) { e.preventDefault(); add(e.clipboardData.files); } };
$('fa-photo').onclick = () => $('fa-file').click();
$('fa-file').onchange = e => { add(e.target.files); e.target.value = ''; };
$('fa-over').onclick = startOver;
box.addEventListener('click', e => { if (e.target.matches('.pill')) ask(e.target.textContent); });

fetch('/api/v1/fungai').then(r => r.json()).then(about => {
  if (!about.ready) return;
  signedIn = about.signed_in;
  restore(); draw();
  box.hidden = false;
}).catch(() => { /* the page is whole without it */ });
}
