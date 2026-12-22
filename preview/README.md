# MycoMap DataMine preview, December 22, 2026

A preview of the file layout, made from the 318 pilot runs (205 studies). **Not for citation or analysis.** The runs were picked for variety and include control runs, and columns may still change.
Data license: [CC BY 4.0](../DATA_LICENSE.md). Please also credit the original studies in `credits.csv`. Reads come from the public Sequence Read Archive.

| File | One row per |
| --- | --- |
| repeated_sequences.parquet (76,221 rows) | complete ITS1, ITS2 or whole-ITS sequence found in 2 or more samples |
| repeated_counts.parquet (238,452) | one of those sequences in one run |
| runs.csv (318) | run, with its place, habitat and platform as the submitter gave them |
| credits.csv (196) | study that supplied any of the sequences, with its paper where known |

## repeated_sequences.parquet
| Column | Meaning |
| --- | --- |
| sequence_key | First 128 bits of the SHA-256 of the bases. Joins the tables, together with region |
| region | ITS1, ITS2 or ITS (ITS1, 5.8S and ITS2 together). Never add counts across regions |
| sequence, length | Exact bases, cut at the ITS boundaries. One base apart is two sequences |
| reads, runs | Read pairs or single reads, and runs, in ordinary samples |
| samples, studies | Separate BioSamples and studies. These are the measure of replication |
| control_reads, control_runs | The same in mock communities and negative controls, never added to the columns above |

## Other files
- repeated_counts: sequence_key, region, run, reads. Includes control runs; their role is in runs.csv.
- runs: `role` is sample, mock or negative. A collection_date on the first of a month or year may mean only that month or year.
- credits: `paper_match` is matched, probable (wording only), possible or unmatched. A paper is given only for the first two. sequences_supplied counts repeated sequences seen in that study, controls included.

## Limits
- Repeated does not mean real. In the pilot's mock communities, about half of the variants one base away from a true member also turned up in 2 or more studies. No error or chimera filter has been applied.
- Boundaries: of 286 cuts that could be judged by eye, 250 were right. Most misses were 1 to 3 bases.
- Sequences seen once, partial reads and voucher matches are left out of this preview.

## Example (DuckDB)
```sql
select s.region, r.state, count(distinct s.sequence_key) as sequences
from 'repeated_sequences.parquet' s
join 'repeated_counts.parquet' c using (sequence_key, region)
join 'runs.csv' r using (run)
where s.studies >= 2 and r.role = 'sample' group by all order by sequences desc;
```
