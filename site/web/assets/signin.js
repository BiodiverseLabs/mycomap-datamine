// Takes the page someone was headed for along to the sign-in, so they land there afterwards. The server refuses addresses on other sites.
const asked = new URLSearchParams(location.search), to = asked.get('to');
document.getElementById('out').hidden = !asked.has('out'); // the FungAI chat goes by the sign-in at MycoMap.org, which lasts after this one
if (to) document.getElementById('signin').href = `/auth/dev-bridge/start?return_to=${encodeURIComponent(to + location.hash)}`; // the browser keeps what follows # when it is sent here
