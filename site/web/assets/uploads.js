// Check an eDNA pool: sends the files straight to private storage, starts the check, and lists a person's pools.
{
const $ = id => document.getElementById(id);
const AT_ONCE = 4, TRIES = 4;
const make = (tag, props, ...inside) => { const e = Object.assign(document.createElement(tag), props); e.append(...inside); return e; };
const ask = async (path = '', method = 'GET', body) => {
  const r = await fetch(`/api/v1/uploads${path}`, { method, ...body && { headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) } });
  const answer = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(answer.error?.message ?? 'That did not work. Try again.'), { status: r.status });
  return answer;
};
const n = x => x.toLocaleString();
const size = b => b < 1e6 ? `${Math.max(1, Math.round(b / 1e3))} KB` : b < 1e9 ? `${Math.round(b / 1e6)} MB` : `${(b / 1e9).toFixed(1)} GB`;
const day = when => new Date(when).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' });
const wrong = text => { $('wrong').textContent = text ?? ''; $('wrong').hidden = !text; };

// ---------------------------------------------------------------- the list

const PAGE = 20, FILTERS = ['q', 'state', 'released', 'sent_by', 'from', 'to'];
let resume = null, timer, sending = false, page = 1, asked = 0;
/** A button that says what went wrong beside it. One that can't be undone asks once more. */
function button(words, sure, act) {
  const b = make('button', { type: 'button', className: 'plain', textContent: words });
  b.onclick = async () => {
    if (sure && !b.dataset.sure) { b.dataset.sure = 1; b.textContent = sure; return; }
    b.disabled = true;
    try { await act(); await list(); } catch (e) { b.disabled = false; b.closest('li')?.querySelector('.wrong').replaceChildren(e.message); }
  };
  return b;
}
function says(p) {
  if (p.state === 'uploading') return 'Not all files have arrived.';
  if (p.state === 'waiting') return 'Waiting for a machine. This takes a few minutes.';
  if (p.state === 'running') return `Checking: ${p.step ?? 'starting'}. You can close this page.`;
  if (p.state === 'failed') return 'The check did not work.';
  const s = p.summary;
  return s ? `${n(s.counted)} of ${n(s.reads)} reads count toward ${n(s.dm_numbers)} DM numbers. ${n(s.known)} are in DataMine, ${n(s.new)} are new.` : 'Checked.';
}
function row(p) {
  const file = (name, words) => make('a', { href: `/api/v1/uploads/${p.id}/files/${name}`, textContent: words });
  const acts = make('div', { className: 'acts' });
  if (p.state === 'done') acts.append(make('a', { className: 'btn', href: `/api/v1/uploads/${p.id}/files/report.html`, target: '_blank', rel: 'noopener', textContent: 'Open the report' }),
    file('dm_numbers.tsv', 'DM numbers'), file('wells.tsv', 'By well'), file('reads.tsv', 'Reads by outcome'), file('dropped.tsv.gz', 'Everything dropped'), file('report.json', 'Report for MycoMap.org (JSON)'));
  const newer = p.new_names;
  if (newer && p.yours) acts.append(button('Use the new names', `Change ${n(newer.changed)} names in this report?`, () => ask(`/${p.id}/names`, 'POST')));
  if (p.yours && p.state === 'uploading') acts.append(button('Send the rest', '', async () => { resume = p; show(); $('new').scrollIntoView(); $('files').focus(); }));
  if (p.state === 'failed') acts.append(button('Check again', '', () => ask(`/${p.id}/rerun`, 'POST')));
  if (p.may_release && p.state === 'done' && !p.release_asked && !p.replaced_by) acts.append(button('Release', 'Release into the public data?', () => ask(`/${p.id}/release`, 'POST')));
  if (p.yours && !p.release_asked && !['waiting', 'running'].includes(p.state)) acts.append(button('Remove', 'Remove for good?', () => ask(`/${p.id}`, 'DELETE')));
  const about = [day(p.made), `${n(p.files)} files, ${size(p.bytes)}`, p.release_asked ? `Released${p.released_by ? ` by ${p.released_by}` : ''}, and public with the next data edition` : 'Private'];
  if (p.sent_by) about.push(`Sent by ${p.sent_by}${p.reference ? `: ${p.reference.run}, version ${p.reference.version}` : ''}`); else if (!p.yours) about.push('Someone else’s');
  if (p.cost.dollars) about.push(`This check cost about $${p.cost.dollars.toFixed(2)}`);
  if (p.replaced_by) about.push('Replaced by a newer version');
  return make('li', {}, make('h3', { textContent: p.title }), make('p', { className: 'note', textContent: about.join(' · ') }),
    make('p', { textContent: says(p) }), ...newer ? [make('p', { className: 'note' }, `${n(newer.changed)} tentative names or groups would change with newer references: ${n(newer.gained)} DM numbers would gain a species name and ${n(newer.lost)} would lose one. Nothing changes until you ask for it. `, file('changed.tsv', 'See which'))] : [], make('p', { className: 'wrong', textContent: p.message || '' }), acts);
}
async function list() {
  clearTimeout(timer);
  const mine = ++asked, q = new URLSearchParams({ limit: PAGE, offset: (page - 1) * PAGE });
  for (const id of FILTERS) if ($(id).value.trim()) q.set(id, $(id).value.trim());
  const { total, uploads } = await ask(`?${q}`);
  if (mine !== asked) return;       // the filters changed meanwhile
  const pages = Math.max(1, Math.ceil(total / PAGE)), filtered = q.size > 2;
  if (page > pages) { page = pages; return list(); }
  $('pools').replaceChildren(...uploads.map(row));
  $('count').textContent = total ? `${n(total)} ${total === 1 ? 'pool' : 'pools'}${pages > 1 ? `, ${n((page - 1) * PAGE + 1)} to ${n(Math.min(total, page * PAGE))} shown` : ''}` : filtered ? 'No pool fits this.' : 'You haven’t sent any yet.';
  $('find').hidden = !total && !filtered;
  if (uploads.some(p => p.may_release)) { $('sent_by').hidden = false; $('mine-title').textContent = 'All pools'; }
  const go = (words, to) => make('button', { type: 'button', className: 'plain', textContent: words, disabled: to < 1 || to > pages, onclick: () => { page = to; list().then(() => $('mine').scrollIntoView()).catch(e => { $('count').textContent = e.message; }); } });
  $('pager').replaceChildren(go('‹ Previous', page - 1), `Page ${n(page)} of ${n(pages)}`, go('Next ›', page + 1));
  $('pager').hidden = pages < 2;
  $('mine').hidden = $('new').hidden = false;
  if (uploads.some(p => ['waiting', 'running'].includes(p.state))) timer = setTimeout(() => list().catch(() => {}), 20_000);
}
let typing;
const again = () => { page = 1; list().catch(e => { $('count').textContent = e.message; }); };
$('find').oninput = e => { clearTimeout(typing); if (e.target.id === 'q') typing = setTimeout(again, 300); else again(); };
$('find').onsubmit = e => { e.preventDefault(); clearTimeout(typing); again(); };

// ---------------------------------------------------------------- sending

/** The form, for a new pool or for the files that one still lacks. */
function show() {
  $('new-title').textContent = resume ? `Send the rest of ${resume.title}` : 'Send a pool';
  for (const id of ['title', 'sheet']) { $(id).disabled = !!resume; $(id).hidden = !!resume; document.querySelector(`label[for=${id}]`).hidden = !!resume; }
  $('about-sheet').hidden = $('about-files').hidden = !!resume;
  $('stop').hidden = !resume;
  if (resume) $('chosen').textContent = 'Choose the same files again. Only the missing ones are sent.';
}
const isReads = f => /\.(fastq|fq)(\.gz)?$/i.test(f.name);
$('files').onchange = () => {
  const all = [...$('files').files], reads = all.filter(isReads);
  $('chosen').textContent = `${n(reads.length)} files, ${size(reads.reduce((s, f) => s + f.size, 0))}.${all.length > reads.length ? ` ${n(all.length - reads.length)} other ${all.length - reads.length === 1 ? "file is" : "files are"} left out.` : ''}`;
};
$('stop').onclick = () => { resume = null; $('f').reset(); $('chosen').textContent = ''; show(); };
/** Sends one file, and tells how much of it has gone. */
const put = (to, file, gone) => new Promise((yes, no) => {
  const x = new XMLHttpRequest();
  x.upload.onprogress = e => gone(e.loaded);
  x.onload = () => x.status === 200 ? (gone(file.size), yes()) : no(new Error(`Storage answered ${x.status}`));
  x.onerror = x.ontimeout = () => no(new Error('The connection was lost'));
  x.open('PUT', to);
  x.send(file.slice());      // without the file's type, which is not part of the signed address
});
async function send(pool, files) {
  const by = new Map(files.map(f => [f.name, f])), queue = [...pool.to_send], gone = new Map();
  const lacks = queue.filter(q => by.get(q.name)?.size !== q.bytes);
  if (lacks.length) throw new Error(`${n(lacks.length)} files are still needed, such as ${lacks[0].name}. Choose the same files as before.`);
  const total = queue.reduce((s, q) => s + q.bytes, 0);
  const tell = () => { const sum = [...gone.values()].reduce((a, b) => a + b, 0); $('bar').value = total ? sum / total : 1; $('say').textContent = `Sending ${size(sum)} of ${size(total)}. Keep this page open.`; };
  tell();
  await Promise.all(Array.from({ length: AT_ONCE }, async () => {
    for (let q; q = queue.shift();) {
      for (let i = 1; ; i++) {
        try { await put(q.put, by.get(q.name), b => { gone.set(q.name, b); tell(); }); break; } catch (e) {
          if (i === TRIES) { queue.length = 0; throw new Error(`${q.name} was not sent. ${e.message}. Use “Send the rest” to go on.`); }
          await new Promise(r => setTimeout(r, 1000 * 2 ** i));
        }
      }
    }
  }));
}
$('f').onsubmit = async e => {
  e.preventDefault();
  wrong();
  const files = [...$('files').files].filter(isReads);
  $('send').disabled = sending = true;
  $('going').hidden = false;
  $('say').textContent = 'Checking the sheet.';
  try {
    const pool = resume ? await ask(`/${resume.id}/files`, 'POST')
      : await ask('', 'POST', { title: $('title').value, sheet: await $('sheet').files[0].text(), files: files.map(f => ({ name: f.name, bytes: f.size })) });
    await send(pool, files);
    await ask(`/${pool.id}/start`, 'POST');
    $('stop').onclick();
  } catch (e) { wrong(e.message); }
  $('send').disabled = sending = false;
  $('going').hidden = true;
  list().catch(() => {});
};
addEventListener('beforeunload', e => { if (sending) e.preventDefault(); });
list().catch(e => { $('closed').textContent = e.message; $('closed').hidden = false; });
}
