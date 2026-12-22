// Runs the search engine off the page, so a long search never freezes it.
importScripts('engine.js');

let engine;
const send = (type, detail) => postMessage({ type, ...detail });

/** Copies bytes into the engine and returns its JSON answer. `call` gets the address and the size. */
function ask(bytes, call) {
  const at = engine.room(bytes.length);
  new Uint8Array(engine.memory.buffer, at, bytes.length).set(bytes);
  const size = call(at, bytes.length);
  const answer = JSON.parse(new TextDecoder().decode(new Uint8Array(engine.memory.buffer, engine.answer(), size)));
  if (answer.error) throw new Error(answer.error);
  return answer;
}

/** Bytes from pieces of base64. Each piece stands for a whole number of bytes. */
function decode(pieces) {
  const texts = pieces.map(atob), out = new Uint8Array(texts.reduce((n, t) => n + t.length, 0));
  let at = 0;
  for (const text of texts) for (let i = 0; i < text.length; i++) out[at++] = text.charCodeAt(i);
  return out;
}

async function start({ flanks, parts }) {
  const code = decode([ENGINE]);
  engine = (await WebAssembly.instantiate(code, {})).instance.exports;
  ask(new TextEncoder().encode(flanks), engine.load_flanks);
  const sequences = parts.map(p => ask(decode(p.pieces), (at, size) => engine.load_part(p.region, p.set, at, size)).sequences);
  send('ready', { sequences });
}

/** The DataMine ID of a sequence: SHA-256 of its bases. */
async function identify(bases) {
  const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(bases));
  return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('');
}

/** Where ITS1 and ITS2 lie in what is in the box, for the map under it. */
async function place({ job, bases }) {
  let map;
  try { map = ask(new TextEncoder().encode(bases), engine.place); } catch (e) { map = { error: e.message }; }
  send('placed', { job, map });
}

async function find({ job, sequences, limit }) {
  for (const [i, bases] of sequences.entries()) {
    const began = performance.now();
    let result;
    try {
      result = ask(new TextEncoder().encode(bases), (at, size) => engine.find(at, size, limit));
      result.ms = performance.now() - began;
      for (const piece of result.pieces) {
        await Promise.all(piece.hits.map(async h => { h.id = await identify(h.bases); }));
      }
    } catch (e) {
      result = { error: e.message };
    }
    send('found', { job, i, result });
  }
}

onmessage = ({ data }) => {
  const work = { start, place, find }[data.type](data);
  work.catch(e => send('failed', { message: e.message }));
};
