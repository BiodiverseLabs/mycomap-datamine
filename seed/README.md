Starting point for the first weekly update: `calls.csv`, what the reads of runs opened so far show (see `catalog/`), and the
first paper tables (see `papers/`). Once a catalog release exists, updates start from the newest release and this folder is not used.

`world/` is the same for the world outside North America, with `recovery.parquet`, the first search for missing places (see `recover/`), instead of paper tables.

`loci_calls.csv.gz` is what the reads of runs opened for the other fungal loci show (see `loci/`).

`loci_references.fa.gz` holds the named sequences from ENA that those reads are compared with, made by `loci/references.py`.

`its_references.fa.gz` holds NCBI's ITS sequences of named fungi, from type material (BioProject 177353, fetched 2026-12-23).
`catalog/screen.py` compares runs with them when the conserved ends of ITS were trimmed off the reads.

`ncbi_recent.parquet` holds NCBI's rows for runs released from 2026-12-08 to 2026-12-22, from its copy of 2026-12-22, because the copy of the next day
left them out. The first update uses those that NCBI's copy does not reach (`carry_over` in `catalog/update.py`). Email addresses are taken out.
