// What MycoMap.org says now about its records, in place of the edition's copy. A page shows the copy at once and corrects it when the
// answer is here. If there is no answer, the copy stays.

/** Asks for some records and corrects them where they are. `marks` is the number that stands for "validated" in a record's marks. */
function liveRecords({ ask, validated }) {
  const MOST = 2000; // the server's own limit for one request
  /** What MycoMap.org knows a record by: its observation, because observations are validated, not sequences. */
  const keyOf = x => (/^(inat|mo):\d+$/.test(x.observation) ? x.observation : x.record);

  /** Corrects one record. An observation is validated if any of its reads is, wherever that read is listed. */
  function correct(x, reads) {
    const own = reads.find(r => r.record === x.record), is = standing => reads.some(r => r.standing === standing);
    if (is('validated')) x.marks |= validated;
    // Not validated there, but in the copy: it can be so by a linked observation, which this answer doesn't cover. Only a rejection settles it.
    else if (is('rejected')) x.marks &= ~validated;
    if (!own) return;
    if (own.name) x.name = own.name;
    if (own.place) x.place = own.place;
    x.flags = own.flags;
    x.gone = own.trashed;
    x.live = true;
  }

  /** Resolves to 'now', 'partly' or 'copy', for how much could be looked up. `asked` answers in place of the server, for a result that was kept. */
  return async function update(records, asked = ask) {
    const by = new Map();
    for (const x of records) {
      if (!/^MM\d+$/.test(x.record)) continue; // a GenBank type is not MycoMap's record
      const key = keyOf(x);
      by.has(key) ? by.get(key).push(x) : by.set(key, [x]);
    }
    if (!by.size) return 'now';
    const keys = [...by.keys()].slice(0, MOST);
    try {
      const { found, complete } = await asked('current', { records: keys });
      for (const [key, reads] of Object.entries(found)) by.get(key).forEach(x => correct(x, reads));
      // One validated record of a specimen validates the ones linked to it.
      const good = new Set(records.filter(x => x.live && x.marks & validated).map(x => x.specimen || x.observation || x.record));
      for (const x of records) if (/^MM\d+$/.test(x.record) && good.has(x.specimen || x.observation || x.record)) x.marks |= validated;
      return complete && keys.length === by.size ? 'now' : Object.keys(found).length ? 'partly' : 'copy';
    } catch { return 'copy'; }
  };
}
