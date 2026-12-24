// The boxes on Downloads and API: a person's keys, and their background jobs. They show only to someone who is signed in.
{
const $ = id => document.getElementById(id), says = $('key-says');
const ask = async (path, method = 'GET', body) => {
  const r = await fetch(`/api/v1/${path}`, { method, body: body && JSON.stringify(body) });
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
async function showKeys() {
  const { keys } = await ask('keys');
  $('key-list').replaceChildren(...keys.map(k => line(`${k.name}, made ${day(k.made)}`, [], `the key ${k.name}`, async () => {
    await ask(`keys/${k.id}`, 'DELETE');
    says.textContent = `The key “${k.name}” no longer works.`;
    await showKeys();
  })));
  $('my-keys').hidden = false;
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
$('new-key').onsubmit = async e => {
  e.preventDefault();
  const name = $('key-name'), button = e.target.querySelector('button');
  button.disabled = true;
  try {
    const made = await ask('keys', 'POST', { name: name.value });
    says.replaceChildren('Copy this key now. It is not shown again.', Object.assign(document.createElement('code'), { className: 'secret', textContent: made.key }));
    name.value = '';
    await showKeys();
  } catch (e) { says.textContent = e.message; }
  button.disabled = false;
};
fetch('/auth/me').then(r => r.json()).then(me => { $('files-need').hidden = me.files; if (me.signed_in) return Promise.all([showKeys(), showJobs()]); }).catch(() => {});
}
