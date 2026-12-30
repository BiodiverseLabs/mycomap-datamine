// A saved result (server/src/edition/whole.rs) answers what the search page would otherwise ask the server, so the page draws it like any
// other and nothing is searched or looked up. site/saved-results.md says how mycomap.org uses it.

/**
 * `answer(path, body)` is what the API answers to the same question. The sums over samples are added up here, by the rules of `together` and `finds` in
 * server/src/edition.rs, because which matches are merged can still be changed.
 */
function savedResult(file) {
  if (file?.format !== 1) throw new Error('This saved result can’t be read here. Reload the page and try again.');
  const { samples, studies, held } = file;
  const valueOf = (field, i) => samples[field].values[samples[field].at[i]] ?? null;

  /** The samples that hold any of some sequences, in the file's order, each with all its reads of them. */
  function holding(ids) {
    const reads = new Map();
    for (const [region, list] of Object.entries(ids)) for (const id of list) {
      const own = held[region]?.[id];
      own?.at.forEach((s, i) => reads.set(s, (reads.get(s) || 0) + own.reads[i]));
    }
    return [...reads].sort((a, b) => a[0] - b[0]);
  }
  function together(ids) {
    const found = holding(ids).map(x => x[0]), materials = new Map(), regions = Object.keys(ids);
    for (const s of found) { const m = samples.material.at[s]; if (m !== null) materials.set(m, (materials.get(m) || 0) + 1); }
    return {
      regions, sequences: Object.values(ids).flat().length, checked: file.checked[regions.length > 1 ? 'both' : regions[0]], samples: found.length,
      studies: new Set(found.map(s => samples.group ? valueOf('group', s) : studies[valueOf('study', s)].group)).size, // the same samples deposited again are one study, and so is each NEON site
      materials: [...materials].map(([m, n]) => [samples.material.values[m], n]).sort((a, b) => b[1] - a[1]),
    };
  }
  function finds({ records, ...ids }) {
    const found = holding(ids), columns = Object.fromEntries(Object.entries(samples).map(([field, { values, at }]) => [field, { values, at: found.map(x => at[x[0]]) }]));
    return { reads: found.map(x => x[1]), columns, studies: Object.fromEntries(found.map(([s]) => valueOf('study', s)).map(id => [id, studies[id].title])),
      records: Object.fromEntries(records.filter(id => file.records[id]).map(id => [id, file.records[id]])) };
  }
  function samplesWith(id, query) {
    const { at, reads } = held[query.get('region')]?.[id] || { at: [], reads: [] };
    return { total: at.length, samples: at.slice(0, Number(query.get('limit'))).map((s, i) => ({ ...Object.fromEntries(Object.keys(samples).map(field => [field, valueOf(field, s)])), reads: reads[i], study_title: studies[valueOf('study', s)].title })) };
  }

  function answer(path, body) {
    const [where, query] = path.split('?'), one = /^sequences\/(\w+)\/samples$/.exec(where);
    if (one) return samplesWith(one[1], new URLSearchParams(query));
    if (where === 'search' && file.error) return { edition: file.edition, difference: file.difference, results: [{ error: file.error }] }; // one of a list that could not be searched
    if (where === 'search') return { edition: file.edition, difference: file.difference, results: [structuredClone(file.search)] };
    if (where === 'current') return { complete: file.names.complete, found: Object.fromEntries(body.records.filter(r => r in file.names.found).map(r => [r, file.names.found[r]])) };
    if (where === 'sequences/together') return together(body);
    if (where === 'sequences/finds') return finds(body);
    if (where === 'merged') return structuredClone(file.merged.answer);
    if (where === 'distances') {
      const { region, likely_errors: errors } = typeof body === 'string' ? JSON.parse(body) : body, counted = file.distances[`${region} ${errors}`];
      if (counted && !counted.error) return counted;
      throw new Error(counted?.error || 'It was not saved with this result.');
    }
    throw new Error('A saved result does not hold this.');
  }
  /** Whether it has every match that these options merge, and not only the listed ones: a cited result has them for the options it was cited with. */
  const inOrder = options => JSON.stringify(Object.entries(options).sort((a, b) => (a[0] < b[0] ? -1 : 1)));
  const hasMerged = options => !!file.merged && inOrder(file.merged.options) === inOrder(options);
  return { answer, hasMerged, land: file.land, sequence: file.sequence, difference: file.difference, edition: file.edition, made: file.made, loci: file.loci, genbank: !!file.search?.pieces.some(p => 'genbank' in p) };
}
