// Takes the page someone was headed for along to the sign-in, so they land there afterwards. The server refuses addresses on other sites.
const to = new URLSearchParams(location.search).get('to');
if (to) document.getElementById('signin').href = `/auth/dev-bridge/start?return_to=${encodeURIComponent(to + location.hash)}`; // the browser keeps what follows # when it is sent here
