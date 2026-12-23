# Contaminant evidence

A flag to show beside the raw counts, like the one in [`chimeras/`](../chimeras/README.md). It finds sequences that keep turning up in
blanks (negative controls), lab after lab, more than in the real samples beside them. Nothing is removed and no count is changed.
It is a draft: the rule has not been approved for the website.

## Why being in a blank is not enough

Real fungi reach blanks from the wells next to them. In 97 studies, the median blank had 76% of its reads (sequences at 0.1% or more) in sequences
also found in the samples of its own study. Of 126 sequences found in the samples of 10 or more labs, 117 also turned up in some blank.
Flagging everything seen in a blank would flag the commonest real fungi first. Work on bacteria found the same and advises against it
([Minich et al. 2019](https://pmc.ncbi.nlm.nih.gov/articles/PMC6593221/)).

## The rule

A study is compared when it has a labelled blank with 50 or more complete ITS reads and 5 or more samples with 500 or more. A sequence is
present in a run when it makes up 0.5% of the run, with 2 or more copies and no one-base neighbour 50 times commoner. Each study compares
its own blanks with its own samples, and the comparisons are pooled (Mantel-Haenszel).

| `result` | Meaning |
| --- | --- |
| `likely contaminant` | Blanks in 3 or more labs hold more of it than their samples do, its odds of being in a blank are 3 or more times those of a sample, z is 3 or more, and z stays at 2 or more when any one lab is taken away |
| `in blanks, not more than in samples` | Seen in the blanks of 3 or more labs, without meeting that rule. Common real fungi land here |
| `in blanks, too few labs` | Seen in the blanks of 1 or 2 labs. Cannot be judged yet |

A sequence missing from the table was not in any blank compared. That is not proof that it is real.

The flag is about a sequence, but contamination happens to a sample. *Malassezia* from skin is a contaminant in soil and a real
find on skin. Show `contaminant_studies` with it: the blanks and samples that held it in each study.

## First run, 2026-12-23

601 blanks and 2,410 samples from 97 North American studies and 70 labs, first 10,000 reads of each run. 5 sequences were flagged, 110
were in the blanks of 3 or more labs and not flagged, and 4,297 were in the blanks of too few labs. With the blank labels shuffled inside
each study, 1.55 sequences are flagged on average, so one or two of the 5 could be chance.

## Limits

- The cutoffs were picked after looking at all the labs, so the shuffled figure is the only fair check so far. Test them on new studies.
- Only 150 of 2,286 ready North American studies have a labelled blank. More studies will flag more sequences.
- It cannot tell reagents, skin and dust from a mock community that spilled into the blanks. Both happen: two flagged sequences are also
  in labelled mocks.
- Exact sequences only: variants of one contaminant are judged one by one.
- Labs are told apart by the submitting center's name, so one lab under two names counts twice.
- Blanks that submitters did not label are counted as samples, which hides contaminants.

## Run it

```
pip install -r requirements.txt
python flag_contaminants.py --observations 'OBS/*.parquet' --runs runs.csv --out DIR
python -m pytest tests
```

`runs.csv` needs run, study, center and control_role, for the studies with blanks.
