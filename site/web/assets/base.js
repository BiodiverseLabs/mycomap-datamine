// On every page: the small-screen menu, and who is signed in.
{
const menu = document.getElementById('site-menu'), account = document.getElementById('account');
menu.addEventListener('click', e => { if (e.target.closest('a')) menu.open = false; });
document.addEventListener('click', e => { if (!menu.contains(e.target)) menu.open = false; });
document.addEventListener('keydown', e => { if (e.key === 'Escape') menu.open = false; });
fetch('/auth/me').then(r => r.json()).then(me => {
  if (!me.signed_in) return;
  account.firstElementChild.textContent = me.name ? `Signed in as ${me.name}.` : 'Signed in with MycoMap.';
  account.hidden = false;
}).catch(() => {});
account.querySelector('button').onclick = async () => {
  const answer = await fetch('/auth/logout', { method: 'POST' }).catch(() => null);
  if (answer?.ok || answer?.redirected) {
    try { sessionStorage.clear(); } catch { /* storage is blocked, so nothing was kept */ }
    location.assign('/signin');
  }
  else account.firstElementChild.textContent = 'Signing out did not work. Try again.';
};
}
