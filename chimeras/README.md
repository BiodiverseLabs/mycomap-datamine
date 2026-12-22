# Chimera evidence

Approved as a flag to show beside the raw counts; not wired into the pipeline yet. It records evidence about a sequence and never deletes it or lowers its count.

| Step | Question | Needs |
| --- | --- | --- |
| `shape` | Is the read built like one ITS copy? Joined and reversed copies are not | One read and a flank list (`sequences/flanks-*.tsv`, pull request 2) |
| `fusions` | In its own run, can it be built exactly from the two ends of two more abundant sequences? | One run, one region, copies per sequence |
| `copies_of_suspects` | Is it one edit from a more abundant suspect? | The output of `fusions` |
| `parents_present`, `verdict` | How often does it turn up in a study with no possible parents, however rare? | Every sequence in those runs, one-time ones too, and exact voucher matches |

## Results

| `verdict` | Meaning |
| --- | --- |
| `matches specimens` | Exactly matches two or more voucher specimens, not counting reads listed as chimeric. Prefer specimens from different labs |
| `suspected` | Fusion at least 3 differences from the nearer parent, and no study holds it without parents |
| `disputed` | The same, but one study holds it with no possible parents |
| `seen without parents` | The same, but two or more do |
| `too close to call` | Fusion only 1 or 2 differences from a parent: could be a copying error or a real variant |
| `no evidence` | No fusion found. Not proof that it is real |

Keep the numbers behind the label: studies holding it, studies explained, studies without parents, margins. Show them beside
the raw study count and let each user choose.

## Limits

- A join inside 5.8S leaves a real ITS1 and a real ITS2. It shows only in reads that cover both spacers.
- `fusions` needs an exact join. `copies_of_suspects` picks up chimeras with one copying error, but not more.
- Parents can be missed by primers or shallow sequencing, so a study without parents is counter-evidence, not proof.
- A read cut short before its boundary should not be given to `fusions`. Report it as not testable.
- Parents absent from the run, or seen no more often than the suspect, are missed.
- Tag jumping can carry a chimera into a run without its parents. Studies are compared, not runs, for that reason.
- The margin of 3 was chosen on 60 studies, then tested unchanged on 70 others: it wrongly suspected 1 of 1,423 exact specimen
  matches and 4 of 1,975 exact GenBank type matches. Nanopore is untested.
- Against two mock communities with published member sequences (Bakker 2018, ITS1; Palmer et al. 2018, ITS2) it suspected 1,752 of
  2,025 two-parent chimeras (86.5%), called 8% too close, and suspected none of 1,151 exact members. It found 78 of 170 three-piece
  chimeras. Adding `copies_of_suspects` raises 86.5% to 92.9%, flags 33 more of 56,191 near copies of members, and flagged none of
  the specimen or type matches in the 70 studies. Soil is likely to be harder.

## Run it

Python 3.11+. `pip install -r requirements.txt`, then `python -m pytest tests`.

```python
from evidence import fusions, verdict
found = fusions(sequences, copies)          # one run, one region, most copies first
verdict([f.margin for f in same_sequence_in_each_study if f])
```
