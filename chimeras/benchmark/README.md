# Test on mock communities

Repeats DataMine's main accuracy figures from the files in this folder. No download is needed.

```
pip install -r ../requirements.txt
python mock.py             # our method on every dataset, beside the saved calls of the other tools
python mock.py --labels    # also works out again what each sequence is, from members.fasta (about a minute)
python mock.py --example   # the chimera of two Fusarium species shown on the website
```

| Tool | Chimeras of two members found (2,025) | Of three pieces (170) | Members flagged (1,151) | Near copies flagged (56,191) |
| --- | --- | --- | --- | --- |
| DataMine | 92.9% | 46.5% | 0 | 0.2% |
| DADA2 | 93.0% | 69.4% | 0 | 21.5% |
| UCHIME2 | 80.1% | 13.5% | 0 | 1.4% |
| UCHIME3 | 75.5% | 18.2% | 0 | 0.2% |
| VSEARCH long-read | 75.5% | 30.6% | 6 | 4.9% |
| UCHIME | 52.6% | 7.1% | 0 | 0.0% |

Each count is a sequence in one dataset, so one that turns up in ten datasets counts ten times.

## Files

- `mock.tsv.gz`: every ITS1 or ITS2 sequence with 2 or more copies in 74 datasets, its label, and whether each tool flagged it (1 or 0).
  - 57 datasets come from the mock of Bakker 2018 (`bakker`, nearly all ITS1) and 17 from BioMock of Palmer et al. 2018 (`palmer`, ITS2).
  - Reads are from the NCBI Sequence Read Archive. Pairs were merged and filtered with VSEARCH at 1 expected error or fewer, then cut at
    the ITS boundaries with the flank list in `../../sequences`. Datasets with under 50 distinct sequences were left out.
- `members.fasta`: the members' published sequences, cut the same way. Bakker's are as packaged by
  [THAPBI PICT](https://github.com/peterjc/thapbi-pict) (MIT license), Palmer's by [AMPtk](https://github.com/nextgenusfs/amptk) (BSD 2-Clause).

## Labels

They use the members alone, not any chimera tool.

| Label | Rule |
| --- | --- |
| `member`, `near member` | 0, or 1 to 2 edits from a member |
| `chimera` | 3 or more edits from every member, and two members joined explain it with at most 1 edit |
| `chimera, 3 pieces` | The same with three pieces, where two pieces fit at least 2 edits worse |
| `deletion or repeat` | Two pieces of one member explain it |
| `variant 3-6`, `other` | None of these |

## How the other tools were run

All on the same sequences and copy numbers, one dataset at a time, with default settings unless shown.

- VSEARCH 2.33.0: `--uchime_denovo`, `--uchime2_denovo`, `--uchime3_denovo` and `--chimeras_denovo` (here "VSEARCH long-read"), with
  `--sizein --minseqlength 32`
- DADA2 1.30.0: `isBimeraDenovo` on the table of copies

## Read the comparison with care

- DADA2 expects copying errors to be removed first. DataMine keeps every exact sequence, so near copies are a harder test for it.
- The check for one-base copies of a suspect was added after a first look at these mocks. It raised our result from 86.5% to 92.9%.
- These are simple mixtures of about 20 fungi. Soil is likely to be harder.
