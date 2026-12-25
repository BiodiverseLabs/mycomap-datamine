// On every page: the small-screen menu, who is signed in, and downloads that wait for that.
{
const menu = document.getElementById('site-menu'), account = document.getElementById('account');
menu.addEventListener('click', e => { if (e.target.closest('a')) menu.open = false; });
document.addEventListener('click', e => { if (!menu.contains(e.target)) menu.open = false; });
document.addEventListener('keydown', e => { if (e.key === 'Escape') menu.open = false; });
fetch('/auth/me').then(r => r.json()).then(me => {
  // As a download, the sign-in page would be saved as if it were the file. Without it the browser goes there, and comes back to the file.
  if (!me.files) for (const a of document.querySelectorAll('a[href^="/files/"][download]')) { a.removeAttribute('download'); a.title = 'Needs a MycoMap sign-in'; }
  if (!me.signed_in) {
    if (!me.can_sign_in || location.pathname === '/signin') return;
    const to = Object.assign(document.createElement('a'), { textContent: 'Sign in with MycoMap', href: `/signin?to=${encodeURIComponent(location.pathname + location.search + location.hash)}` });
    account.replaceChildren(to, ' to search and to download files.');
    account.hidden = false;
    return;
  }
  account.firstElementChild.textContent = me.name ? `Signed in as ${me.name}.` : 'Signed in with MycoMap.';
  account.hidden = false;
}).catch(() => {});
account.querySelector('button').onclick = async () => {
  const answer = await fetch('/auth/logout', { method: 'POST' }).catch(() => null);
  if (answer?.ok || answer?.redirected) {
    try { sessionStorage.clear(); } catch { /* storage is blocked, so nothing was kept */ }
    location.assign('/signin?out');
  }
  else account.firstElementChild.textContent = 'Signing out did not work. Try again.';
};
}
