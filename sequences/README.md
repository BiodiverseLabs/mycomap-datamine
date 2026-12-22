# How DataMine stores sequences

Draft format 1. `schema.sql` holds the exact tables. The Python files are a reference writer: slow, but they define
what each column means.

## Layers

| Layer | Tables | Rule |
| --- | --- | --- |
| Reads | `reads`, `read_quality`, `pairs`, `run_reports` | Written once per run, never changed. Everything below can be rebuilt from here without downloading again |
| Evidence | `placements`, `observations` | One set per run and flank list. Rebuilt when the boundary rules improve |
| Shared | `sequence_study`, `sequences`, `partial_links`, `seeds`, `voucher_matches`, `flags`, `effort` | Built from the evidence, one segment per study, then merged into dated releases |
| Context | catalog, `papers`, `study_papers`, `recovered_values` | The archive's value and each paper's value sit side by side |

## Rules

- A sequence is its exact bases, 5'->3', cut at the ITS boundaries. One base apart is two sequences.
- A full-length read gives an ITS1, an ITS2 and a whole-ITS observation, so its ITS2 meets short-read ITS2. Never add
  counts across regions.
- Complete or partial is a property of the observation, not of the sequence.
- A count is one read pair or one single read. When both reads of an unjoined pair cover a region, the pair counts once.
- Support is a set of separate counts (samples, studies, centers, primers, platforms), never one score. Full, partial and
  shared partial support stay apart, and unknown values are counted as unknown.
- Nothing is deleted. Flags mark suspected chimeras, contaminants and controls.

## Boundaries

`flanks-*.tsv` lists the exact 16 bases seen beside each boundary. The cut depends only on those bases, so the same DNA is
always cut at the same place, which pyitsx does not guarantee. pyitsx is used to extend the list, not to cut:

1. `derive.py` places what it can and writes the repeated reads it could not finish to `RUN.todo.fa`.
2. Run pyitsx on those, then `learn_flanks.py` over the old and new training sets to make the next list.
3. Rerun `derive.py`. Reads seen once that cannot be placed are `deferred` and cost nothing until something matches them.

`flanks-2026-12-22.tsv` was learned from 49 runs outside the pilot set and 2,997 MycoMap specimen sequences. It agrees with
pyitsx because it learned from it. Agreement with hand-checked boundaries has not been measured.

## Run it

Python 3.11+, `duckdb` and `numpy`. Join pairs first with `vsearch --fastq_mergepairs`, keeping both unjoined files.

```bash
python write_run.py RUN out --joined m.fastq --r1 n1.fastq --r2 n2.fastq
python derive.py RUN out --flanks flanks-2026-12-22.tsv
python -m pytest tests
```

## Keep in mind

- Parquet has no 128-bit integer. DuckDB writes `HUGEINT` as `DOUBLE` and silently loses digits, so keys are `UUID`.
- One file per run is for processing. Pack finished runs into files of about 50 million rows before querying them.
- 7-level quality rebuilds a region's mean expected errors to within the rounding. It cannot rebuild the best copy's.
