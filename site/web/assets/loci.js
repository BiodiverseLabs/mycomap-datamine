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
  /** What an ITS sequence likely is, if not a fungus. */
  other: g => ({ fungus: '', unclear: '', plant: 'Likely a plant', nematode: 'Likely a nematode', 'other animal': 'Likely an animal', alga: 'Likely an alga', 'other organism': 'Likely not a fungus' })[g] || '',
  /** The mark of an 18S or 28S sequence, by its nearest named reference. A prediction. */
  fungal: m => ({ fungal: 'Likely fungal', unclear: 'Unclear if fungal', 'not fungal': 'Likely not fungal' })[m] || '',
  /** Its class in base.css. Every gene that is not ribosomal has the same color. */
  color: l => ({ ITS: 'l-its', '18S': 'l-18s', '28S': 'l-28s' })[l] || 'l-other',
  chip: (l, n) => `<span class="locus ${LOCI.color(l)}">${LOCI.name(l).replace(/[&<>"]/g, '')}${n === undefined ? '' : ` ${Number(n).toLocaleString('en-US')}`}</span>`,
};
// Where a study and a run are kept. Most are at NCBI. Studies of NEON are named NEON- and its data product. A dataset deposited in Dryad, Zenodo,
// figshare or the University of Wyoming's repository is named by the end of its DOI, after dryad., zenodo., figshare. or wyoming., and a study of Qiita by its
// number there, after qiita. A dataset of Landcare Research, CSIRO or the Australian Antarctic Data Centre has a page by its DOI (PAGES), and the soils
// that only the Australian Microbiome's own portal holds are one study. Projects of China National GeneBank are named CNP and a number. Runs that are not NCBI's have no page of their own.
const DEPOSITS = { dryad: ['Dryad', 'https://doi.org/10.5061/dryad.'], zenodo: ['Zenodo', 'https://doi.org/10.5281/zenodo.'], figshare: ['figshare', 'https://doi.org/10.6084/m9.figshare.'],
  wyoming: ['the University of Wyoming', 'https://doi.org/10.15786/'], qiita: ['Qiita', 'https://qiita.ucsd.edu/public/?study_id='] };
const PAGES = { 'landcare.kauri-endophytes': ['Landcare Research', 'https://doi.org/10.7931/7z6y-en41'], 'landcare.manuka-soils': ['Landcare Research', 'https://doi.org/10.7931/zkbm-3985'],
  'CSIRO-79765': ['CSIRO', 'https://doi.org/10.25919/0qnk-rt14'], 'AADC-3713': ['the Australian Antarctic Data Centre', 'https://doi.org/10.4225/15/526F42ADA05B1'], 'AADC-5664': ['the Australian Antarctic Data Centre', 'https://doi.org/10.26179/kf6y-zk36'],
  'BPA-AUSTRALIAN-MICROBIOME': ['the Australian Microbiome', 'https://data.bioplatforms.com/organization/australian-microbiome'] };
const ARCHIVE = {
  /** The deposit's repository, the start of its page's address, and the rest of it. */
  deposit: study => { const [, kind, rest] = /^(dryad|zenodo|figshare|wyoming|qiita)\.(.+)$/.exec(study) || []; return kind && [...DEPOSITS[kind], rest]; },
  name: study => /^NEON-/.test(study) ? 'NEON' : /^CNP\d+$/.test(study) ? 'China National GeneBank' : PAGES[study]?.[0] || ARCHIVE.deposit(study)?.[0] || 'NCBI',
  study: study => {
    if (/^NEON-/.test(study)) return `https://data.neonscience.org/data-products/${encodeURIComponent(study.slice(5))}`;
    if (/^CNP\d+$/.test(study)) return `https://db.cngb.org/search/project/${study}/`;
    if (PAGES[study]) return PAGES[study][1];
    const [, page, rest] = ARCHIVE.deposit(study) || [];
    return page ? `${page}${encodeURIComponent(rest)}` : `https://www.ncbi.nlm.nih.gov/sra/?term=${encodeURIComponent(study)}`;
  },
  /** The run's name, already escaped, as a link where it has a page. */
  run: (run, escaped) => /^(NEON|DRYAD|ZENODO|FIGSHARE|WYO|QIITA|LANDCARE|CSIRO\d+|AADC\d+|BPA|CNGB)_/.test(run) ? escaped : `<a href="https://www.ncbi.nlm.nih.gov/sra/${encodeURIComponent(run)}">${escaped}</a>`,
};
