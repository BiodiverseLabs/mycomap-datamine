# Chimera evidence

Draft for review. Nothing in DataMine uses this yet. It records evidence about a sequence and never deletes it or lowers its count.

| Step | Question | Needs |
| --- | --- | --- |
| `shape` | Is the read built like one ITS copy? Joined and reversed copies are not | One read and a flank list (`sequences/flanks-*.tsv`, pull request 2) |
| `fusions` | In its own run, can it be built exactly from the two ends of two more abundant sequences? | One run, one region, copies per sequence |
| `verdict` | Does it ever turn up in another study without such parents? A chimera cannot | The margins from every study holding it, and exact voucher matches |

## Results

| `verdict` | Meaning |
| --- | --- |
| `real: specimens` | Exactly matches two or more voucher specimens, not counting reads listed as chimeric |
| `suspected` | Fusion at least 3 differences from the nearer parent, and no study holds it without parents |
| `cleared: seen without parents` | Such a fusion somewhere, but another study holds it with nothing to explain it |
| `too close to call` | Fusion only 1 or 2 differences from a parent: could be a copying error or a real variant |
| `no evidence` | No fusion found. Not proof that it is real |

`studies_without_parents` is the support to show beside the raw study count.

## Limits

- A join inside 5.8S leaves a real ITS1 and a real ITS2. It shows only in reads that cover both spacers.
- Joins must be exact. A chimera with a copying error on top is missed.
- A read cut short before its boundary should not be given to `fusions`. Report it as not testable.
- Parents absent from the run, or seen no more often than the suspect, are missed.
- Tag jumping can carry a chimera into a run without its parents. Studies are compared, not runs, for that reason.
- The margin of 3 was chosen on the same data it was tested on. It needs a fresh set of runs.

## Run it

Python 3.11+. `pip install -r requirements.txt`, then `python -m pytest tests`.

```python
from evidence import fusions, verdict
found = fusions(sequences, copies)          # one run, one region, most copies first
verdict([f.margin if f else 0 for f in same_sequence_in_each_study])
```
