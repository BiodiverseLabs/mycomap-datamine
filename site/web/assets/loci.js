// The loci and regions that an edition can hold, as every page names and colors them. site/edition/regions.py has the same list.
const LOCI = {
  /** A region as people write it: 18S_V5S is the last third of 18S V5. */
  region: r => ({ '18S_V5S': '18S V5, last third', '28S_AGF': '28S D2, gut fungi', '18S_V7V8': '18S V7-V8' })[r] || String(r ?? '').replace('_', ' '),
  /** The regions of 18S and 28S, in their order along the genes. */
  windows: ['18S_V2', '18S_V4', '18S_V5', '18S_V5S', '18S_V7V8', '18S_V9', '28S_D1', '28S_D2', '28S_AGF'],
  /** The locus a region is part of. */
  of: r => /^(18|28)S/.exec(r)?.[0] || 'ITS',
  /** The wider region that a region lies inside. The two are never added up. */
  inside: { '18S_V5S': '18S_V5', '28S_AGF': '28S_D2' },
  name: l => ({ '18S': 'SSU (18S)', '28S': 'LSU (28S)', TEF1: 'EF1 (TEF1)' })[l] || l,
  /** The mark of an 18S or 28S sequence, by its nearest named reference. A prediction. */
  fungal: m => ({ fungal: 'Likely fungal', unclear: 'Unclear if fungal', 'not fungal': 'Likely not fungal' })[m] || '',
  /** Its class in base.css. Every gene that is not ribosomal has the same color. */
  color: l => ({ ITS: 'l-its', '18S': 'l-18s', '28S': 'l-28s' })[l] || 'l-other',
  chip: (l, n) => `<span class="locus ${LOCI.color(l)}">${LOCI.name(l).replace(/[&<>"]/g, '')}${n === undefined ? '' : ` ${Number(n).toLocaleString('en-US')}`}</span>`,
};
// Where a study and a run are kept. Most are at NCBI. Studies of NEON are named NEON- and its data product. A dataset deposited in Dryad, Zenodo or
// the University of Wyoming's repository is named by the end of its DOI, after dryad., zenodo. or wyoming. Runs that are not NCBI's have no page of their own.
const DEPOSITS = { dryad: ['Dryad', '10.5061/dryad.'], zenodo: ['Zenodo', '10.5281/zenodo.'], wyoming: ['the University of Wyoming', '10.15786/'] };
const ARCHIVE = {
  /** The deposit's repository, the start of its DOI, and the rest of it. */
  deposit: study => { const [, kind, rest] = /^(dryad|zenodo|wyoming)\.(.+)$/.exec(study) || []; return kind && [...DEPOSITS[kind], rest]; },
  name: study => /^NEON-/.test(study) ? 'NEON' : ARCHIVE.deposit(study)?.[0] || 'NCBI',
  study: study => {
    if (/^NEON-/.test(study)) return `https://data.neonscience.org/data-products/${encodeURIComponent(study.slice(5))}`;
    const [, doi, rest] = ARCHIVE.deposit(study) || [];
    return doi ? `https://doi.org/${doi}${encodeURIComponent(rest)}` : `https://www.ncbi.nlm.nih.gov/sra/?term=${encodeURIComponent(study)}`;
  },
  /** The run's name, already escaped, as a link where it has a page. */
  run: (run, escaped) => /^(NEON|DRYAD|ZENODO|WYO)_/.test(run) ? escaped : `<a href="https://www.ncbi.nlm.nih.gov/sra/${encodeURIComponent(run)}">${escaped}</a>`,
};
