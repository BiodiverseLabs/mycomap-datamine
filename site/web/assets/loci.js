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
