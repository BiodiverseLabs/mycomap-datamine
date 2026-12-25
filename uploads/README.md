# Private eDNA uploads

A pool of demultiplexed Nanopore reads, one FASTQ file for each well, is cut, cleaned and compared with DataMine before it is made public.
Every read gets one outcome, so the outcomes add up to the reads in the files. No pool data belongs in this repository.

| File | What it does |
| --- | --- |
| `sheet.py` | Reads and checks the sample sheet. Its first lines list the columns |
| `process.py` | `cut` cuts and cleans each well with the code of `../sequences` and `../chimeras`. `count` gives every read its outcome. Its first lines list the outcomes |
| `genbank.py` | Fetches the GenBank records of plants, animals and other non-fungi, used to learn cuts (`../sequences/learn_records.py`) and to name matches |

```
python process.py cut POOL sheet.tsv FASTQ_DIR --flanks ../sequences/flanks-2026-12-26.tsv
python process.py count POOL --known known.parquet --flanks ../sequences/flanks-2026-12-26.tsv
```

`known.parquet` holds the pool's sequences that DataMine already has: region, sequence, and `neighbour_copies`, which is empty unless DataMine
flags the sequence as a likely error.

## Rules

- A sequence that cleaning drops still counts when DataMine lists exactly that sequence without a likely-error flag. The same goes for single reads.
- A sequence read twice or more in the pool, but not in DataMine, is reported apart from the kept ones, with a note when it is one base from a much
  commoner sequence of the same well.
- A single read that matches nothing is counted as a singleton and not reported as a new sequence.
- Sequences get a DM number whether or not they are fungal. The number depends only on the bases, so names and groups can change and it can't.

Tests: `python3 -m pytest -q uploads/tests`
