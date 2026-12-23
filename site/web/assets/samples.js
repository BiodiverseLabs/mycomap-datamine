// The samples a sequence was found in, for the pages that draw them. The server sends what every sample needs as columns, because a
// common sequence is in thousands, and the rest of a sample only when it is asked for.
/** The samples of GET /api/v1/sequences/{id}/samples/columns as one object each. `i` is a sample's place in the list. */
function samplesOf({ reads, share, columns }) {
  const list = reads.map((n, i) => ({ i, reads: n, share: share?.[i] }));
  for (const [field, { values, at }] of Object.entries(columns)) at.forEach((v, i) => { if (v !== null) list[i][field] = values[v]; });
  return list;
}
