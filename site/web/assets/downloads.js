// The box on Downloads and API with a person's background jobs. It shows only to someone who is signed in.
{
const $ = id => document.getElementById(id);
const ask = async (path, method = 'GET') => {
  const r = await fetch(`/api/v1/${path}`, { method });
  const answer = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(answer.error?.message ?? 'That did not work. Try again.'), { status: r.status });
  return answer;
};
const day = when => new Date(when).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' });
/** A line of a list: words, then links, then a button that asks once more before it removes something. */
function line(words, links, what, remove) {
  const li = document.createElement('li'), text = document.createElement('span'), button = document.createElement('button');
  text.textContent = words;
  button.type = 'button';
  button.textContent = 'Remove';
  button.setAttribute('aria-label', `Remove ${what}`);
  button.onclick = async () => {
    if (!button.dataset.sure) { button.dataset.sure = 1; button.textContent = 'Remove for good?'; button.setAttribute('aria-label', `Remove ${what} for good?`); return; }
    button.disabled = true;
    try { await remove(); } catch (e) { text.textContent = e.message; button.disabled = false; }
  };
  li.append(text, ...links.map(([name, to]) => Object.assign(document.createElement('a'), { textContent: name, href: to })), button);
  return li;
}
const STATE = { waiting: 'waiting', running: 'running', failed: 'did not work' };
async function showJobs() {
  const { jobs } = await ask('jobs');
  $('my-jobs').hidden = !jobs.length;
  $('job-list').replaceChildren(...jobs.map(j => {
    const what = `${j.kind === 'search' ? 'Search' : 'List of sequences'} of ${day(j.made)}`;
    const how = j.state === 'done' ? `${j.rows.toLocaleString()} rows, kept until ${day(j.kept_until)}` : STATE[j.state] + (j.message ? `. ${j.message}` : '');
    return line(`${what}: ${how}`, j.state === 'done' ? [['Results', j.results], ['Credits', `${j.credits}?format=tsv`]] : [], what, async () => { await ask(`jobs/${j.id}`, 'DELETE'); await showJobs(); });
  }));
  if (jobs.some(j => ['waiting', 'running'].includes(j.state))) setTimeout(() => showJobs().catch(() => {}), 15_000);
}
// An edition made before 2026-12-28 has none of these lists, and one can lack the last.
fetch('/data/mycomap.json').then(r => r.ok && r.json()).then(m => {
  if (!m) return;
  $('mycomap').hidden = false;
  $('set-aside').hidden = !m.set_aside;
  $('read-finds').hidden = !m.reads;
  for (const row of document.querySelectorAll('[data-verified]')) row.hidden = !m.verified;
  if (location.hash === '#mycomap') $('mycomap').scrollIntoView();
}).catch(() => {});
// The same for GenBank.
fetch('/data/genbank.json').then(r => { if (!r.ok) return; $('genbank').hidden = false; if (location.hash === '#genbank') $('genbank').scrollIntoView(); }).catch(() => {});
fetch('/auth/me').then(r => r.json()).then(me => { $('files-need').hidden = me.files; if (me.signed_in) return showJobs(); }).catch(() => {});
}
