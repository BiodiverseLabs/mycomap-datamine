# Fungal loci other than ITS

Counts the studies, samples and reads that public archives hold for the other loci used on fungi. It lists and counts runs; it does
not collect their sequences.

| Group | Loci |
| --- | --- |
| Ribosomal | SSU (18S), LSU (28S), IGS, whole rDNA operon |
| Mitochondrial | mtSSU, mtLSU, COX1, CYTB, ATP6 |
| Protein-coding | TEF1, RPB1, RPB2, beta-tubulin, calmodulin, actin, GAPDH, chitin synthase, histone H3, MCM7, TSR1, TOP1, PGK, ApMat, mating type |
| Resistance and function | CYP51 / ERG11, SDH, FKS, trichothecene genes, fungal nirK and P450nor, laccase, cellulase and peroxidase |

To add one, add a line to `rules.py` and, so that reads can be tested, to `references.py`.

## Run it

It reads the folder that [`catalog/fetch.sh`](../catalog/fetch.sh) fills, and needs `fastq-dump` and `vsearch`.

```bash
cd loci
pip install -r ../catalog/requirements.txt
python references.py loci.fa                                   # about 35,000 named sequences from ENA, 10 to 20 minutes
python find.py --raw raw --out out --its-catalog CATALOG WORLD_CATALOG --calls calls.csv
python open_reads.py out/to_open.csv calls.csv --references loci.fa
python find.py --raw raw --out out --its-catalog CATALOG WORLD_CATALOG --calls calls.csv --from-step decide
```

The first build's opened reads are in `../seed/loci_calls.csv.gz`; unpack it as `calls.csv` to start from them. Repeat the last two until `to_open.csv` is empty. `CATALOG` and `WORLD_CATALOG` are folders written by `catalog/build.py`. Runs
opened once are never opened again. On 4 processors and 16 GB the first `find.py` takes about 10 minutes.

## Output

| File | One row per |
| --- | --- |
| `summary.csv` | place (world or North America), locus and target: studies, samples, runs, reads |
| `study_loci.csv` | study and locus |
| `run_loci.parquet` | run and locus, with place, real sample (`sample_unit`), reads and basis |
| `to_open.csv` | run to open next |

North America is the USA, Canada and Mexico, as in the ITS catalog.

`target` says what the locus was aimed at, by its reads:

- `fungi`: at least as many of the locus's reads are fungal as not.
- `mixed`: primers for all eukaryotes, and at least 2 of the opened reads are fungal.
- `other`: no fungi to speak of in the reads opened. Kept so that nobody has to look again.

`basis` says how we know: the run's own `reads`, the opened runs of its `group` (runs of a study whose labels say the same), or only its
`labels`, when the reads could not be opened or match no reference.

## Limits

- 16 reads are looked at in an opened run (24 in the first ones), and 1 to 40 runs in a group, so rare fungi in an 18S study of all eukaryotes are missed.
- Reads are the run's total. A run that holds several loci, or fungi among other eukaryotes, counts whole under each.
- Studies whose labels name neither a marker nor fungi are included only where the ITS catalog had opened a run and could not place it. Those
  whose reads looked like 16S to the ITS catalog's quick test are not
  opened again. In a random 1,487 of those 48,913 studies, 4 held mostly fungal 18S, so roughly 130 more may exist.
- Of 400 random SSU and LSU runs counted through their group (2026-12-23) and then opened, 67% showed mostly fungi at that locus, 9% some fungi, 7% only
  other eukaryotes, 11% nothing recognisable and 6% another locus. Study counts are firmer than sample counts.
- Fungal nirK and P450nor have no references here, so they rest on labels. IGS, mitochondrial SSU and LSU, ATP6 and most genes have
  references from fungi only, so they count only where the labels name them too.
- Runs of baker's yeast are left out for every locus: nearly all are laboratory genetics.
- `not_these.csv` lists studies looked at by hand whose labels name a gene for another reason.
- Datasets deposited twice under different studies are counted twice, as in the ITS catalog.
