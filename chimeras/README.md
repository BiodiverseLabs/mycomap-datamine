# Chimera evidence

The method explained with pictures: [datamine.mycomap.org/methods/chimeras](https://datamine.mycomap.org/methods/chimeras).

A flag to show beside the raw counts. `flag_runs.py` runs it over finished runs and writes the three chimera tables.
`flag_all.py` does the same for hundreds of thousands of runs, file by file, and keeps the sequences that have a page: the website's flag comes from there. It records evidence about a sequence and never deletes it or lowers its count.

| Step | Question | Needs |
| --- | --- | --- |
| `shape` | Is the read built like one ITS copy? Joined and reversed copies are not | One read and a flank list (`sequences/flanks-*.tsv`) |
| `fusions` | In its own run, can it be built exactly from the two ends of two more abundant sequences? | One run, one region, copies per sequence |
| `copies_of_suspects` | Is it one edit from a more abundant suspect? | The output of `fusions` |
| `parents_present`, `verdict` | How often does it turn up in a study with no possible parents, however rare? | Every sequence in those runs, one-time ones too, and exact voucher matches |
| `Pairs` | In a full-length read, do voucher specimens show this ITS1 with this ITS2? | Full-length voucher reads. Not part of `flag_runs.py` yet |

## Results

| `verdict` | Meaning |
| --- | --- |
| `matches specimens` | Exactly matches two or more voucher specimens, not counting reads listed as chimeric. Prefer specimens from different labs |
| `suspected` | Fusion at least 3 differences from the nearer parent, and no study holds it without parents |
| `disputed` | The same, but one study holds it with no possible parents |
| `seen without parents` | The same, but two or more do |
| `too close to call` | Fusion only 1 or 2 differences from a parent: could be a copying error or a real variant |
| `no evidence` | No fusion found. Not proof that it is real |
| `not testable` | Seen only in Nanopore runs, where nearly every raw read is unique and there are no copies to compare. Not the same as clean. Their consensus sequences are tested by `flag_consensus.py`, in tables of their own |

Keep the numbers behind the label: studies holding it, studies explained, studies without parents, margins. Show them beside
the raw study count and let each user choose.

## Limits

- A join inside 5.8S leaves a real ITS1 and a real ITS2. It shows only in reads that cover both spacers. `Pairs` finds it when
  both halves exactly match specimens: no false alarm in 127,207 specimen reads, but it could judge only 709 of 7,406 full-length
  pilot reads.
- `fusions` needs an exact join. `copies_of_suspects` picks up chimeras with one copying error, but not more.
- Parents can be missed by primers or shallow sequencing, so a study without parents is counter-evidence, not proof.
- A read cut short before its boundary should not be given to `fusions`. Report it as not testable.
- Parents absent from the run, or seen no more often than the suspect, are missed.
- Tag jumping can carry a chimera into a run without its parents. Studies are compared, not runs, for that reason.
- The margin of 3 was chosen on 60 studies, then tested unchanged on 70 others: it wrongly suspected 1 of 1,423 exact specimen
  matches and 4 of 1,975 exact GenBank type matches.
- [`benchmark/`](benchmark/README.md) repeats this one: against two mock communities with published member sequences (Bakker 2018, ITS1; Palmer et al. 2018, ITS2) it suspected 1,752 of
  2,025 two-parent chimeras (86.5%), called 8% too close, and suspected none of 1,151 exact members. It found 78 of 170 three-piece
  chimeras. Adding `copies_of_suspects` raises 86.5% to 92.9%, flags 33 more of 56,191 near copies of members, and flagged none of
  the specimen or type matches in the 70 studies. Soil is likely to be harder.

## Nanopore reads

`nanopore.py` tests reads that nearly all differ through their own errors. It builds consensus sequences inside one run, splitting a
group wherever its reads consistently differ, then asks whether a read fits two consensus sequences at least 10 edits better than
one. A consensus is inferred: keep it apart from exact sequences and never add its reads to exact counts.

`flag_consensus.py` applies it to the consensus sequences that `../sequences/consensus.py` stores. A consensus is suspected in a run when
two others with twice its reads or more explain it. The labels are those above, except that `too close to call` never comes up:
under 10 edits nothing is recorded. Only runs with status `built` (typical error up to 2%) count towards a label. It judges
consensus sequences, not single reads, so a chimera with fewer than 5 reads is not listed.

Tested on MycoMap Run 122, a mushroom run whose typical ITS read has 0.7% errors:

- **Chimeras:** with parents built only from 30,464 of the run's raw reads, all 23 testable chimeras from a separately made list were
  suspected, and so were 7 of 675 other specimen sequences (unchecked). Of random reads under 5% error, 0.45% were suspected.
- **Exact rebuilds:** of specimen sequences with 10 or more reads, 79% in the specimens used for tuning and 71% in the others came
  back exactly. Without splitting it was 61% and 55%.
- **Quality scores:** weighting votes by per-base quality rebuilt no more sequences, even on reads averaging 6% errors.

Limits: a version one base apart is kept only if about 20% of its group carries it (8% if two or more differences go together), and
differences in the length of single-base runs of 4 or more are ignored. Joins between close relatives, under 10 edits, are not
called.

Tested on 11 public runs of soil, bark and deadwood from 9 studies in 8 countries, with made-up chimeras (two real reads of different
sequences, never used to build the consensus, joined at the matching place) and 12,000 reads or fewer behind the consensus:

| Typical read error | Runs | Made-up chimeras suspected | Real reads suspected when their own sequence was missing from the list |
| --- | --- | --- | --- |
| under 2% | 9 | 12,236 of 12,759 (96%) | 72 of 12,507 (0.6%) |
| about 4% | 2 | 2,124 of 2,901 (73%) | 225 of 3,000 (7.5%) |
| about 8% | 1 more | not testable: no consensus could be built | |

The chimeras counted are at least 15 edits from both parents. Of 741 closer ones, 2 were suspected.

- **Against PacBio:** in two soil samples also read by PacBio, 559 of 659 Nanopore consensus sequences were in the PacBio reads base
  for base, and 133 of the 135 with 20 or more reads were there at least twice.
- **Signs that the suspects are real chimeras:** 128 of 1,681 kept consensus sequences also turned up in another of these studies, but only 1 of 216
  suspected ones, which looks like a false alarm (12 edits, just over the limit of 10). In the 9 better runs, 127 of 189
  joins fell in 5.8S, about a third of the length.
- **It varies by study:** from 0.1% to 22% of a run's own reads were suspected.
- **Errors near 5%:** a mock community of 5 strains gave 33 consensus sequences, so consensus sequences from such runs can't be
  trusted base for base. Only reads under 3% error were used to build them.

## Run it

Python 3.11+. `pip install -r requirements.txt`, then `python -m pytest tests`.

```
python flag_runs.py --observations observations.parquet --runs runs.csv --vouchers vouchers.parquet --out DIR
python flag_consensus.py --consensus 'DIR/*.consensus.parquet' --runs runs.csv --vouchers vouchers.parquet --out DIR   # Nanopore
```

For all of North America (316,000 runs, 260 packed files) a machine with 32 cores takes about an hour. `python flag_all.py --help` lists the five steps. Then `../site/edition/chimeras.py`
puts the result in an edition of the website.

```python
from evidence import fusions, verdict
found = fusions(sequences, copies)          # one run, one region, most copies first
verdict([f.margin for f in same_sequence_in_each_study if f])

from nanopore import Parents, consensus, suspected, without_fused
parents, fused = without_fused(consensus(reads))     # one run, one region, same strand, best reads first
suspected(Parents(parents).test(read), len(read))
```
