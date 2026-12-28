# Catalog of public fungal ITS runs

Finds fungal ITS amplicon runs in the Sequence Read Archive from public metadata, places them on
the map, and checks the labels against real reads. The first scope is North America. No sequences
are stored here; the output is a list of what exists and how well it is described.

## Run it

Needs Python 3.11+, `curl`, about 16 GB of memory, 40 GB of disk, and `fastq-dump` from sra-tools.
No accounts or keys.

```bash
cd catalog
pip install -r requirements.txt
bash fetch.sh raw                                             # about 15 GB, metadata only
python build.py --raw raw --out out                           # first pass, from labels
python screen.py out/to_open.csv calls.csv --jobs 40          # reads 300 spots of the first runs to open
python build.py --raw raw --out out --calls calls.csv --from-step catalog
python screen.py out/to_sort.csv calls.csv --jobs 40          # then the mixed studies; build and repeat until to_sort.csv lists nothing new
python build.py --raw raw --out out --calls calls.csv --from-step catalog
python -m pytest tests
```

For everywhere else, add `--scope world --db world.duckdb --out out-world` to each `build.py` line. It uses the same
downloads and the same rules, and leaves out every run that the North America catalog holds.

`fetch.sh` skips files it already has. To refresh, remove the newest ENA files and the `ncbi` folder first.

## Output

| File | One row per |
| --- | --- |
| `runs.parquet` | sequencing run: accessions, evidence, status, place, date, habitat, platform, sizes, FASTQ links |
| `samples.parquet` | BioSample |
| `studies.parquet` | study: title, abstract, counts, states, regions, share with coordinates and dates |
| `unscreened.parquet` | study of environmental samples whose runs do not name ITS or fungi, with the result if a run was opened |
| `to_open.csv` | run to open first: one per labelled group, five per unlabelled study, and five where the study names ITS or fungi but its runs name another marker |
| `to_sort.csv` | run marked `check each run`, to open next: up to 20 per group, then every run where those disagree |

Some submitters file every sample of a study under one BioSample. `real_samples.py runs.parquet
sample_units.parquet` gives each run the sample it really belongs to (`sample_unit`), judged from its
library name, marks runs that hold the same data as an earlier one (`repeat_of`), and gives the number of reads
(`read_count`), asking ENA for the ones the catalog lacks. Count samples by
`sample_unit`, not by BioSample, and leave out runs with a `repeat_of` when adding up reads.

The same reads are sometimes deposited again under another study. `copied_studies.py CATALOG [CATALOG ...]
--out copy_candidates.parquet --reads first_reads.tsv --fastq-dump PATH [--papers study_status.parquet]` lists them: it finds pairs of studies that share more run
read counts than chance gives, then opens the first 40 spots of up to three run pairs from each (all of them where those three disagree) and
compares the reads. Trimmed copies are caught; copies whose reads were put in another order are not. The table has a row for each run
of the later study, with `copy_of`, `verdict` for the two studies and `likely_copy`. With `--pairs` and `--groups` it
also gives each study a `study_group`, so that one dataset filed as two studies counts once. It only marks candidates: nothing is
taken out of the catalog or its totals, because the first 40 spots are not all the reads.

`screen.py` reads runs in place from the public bucket, about 1 MB each. It starts much faster with
the `fastq-dump-orig` binary that sra-tools installs beside `fastq-dump`. It looks for conserved motifs at the ends of ITS. Some
submitters trim those ends off, so runs without them are also compared with the ITS1 and ITS2 of 20,000 named fungi
(`seed/its_references.fa.gz`). That finds fungi with a relative among them, not every fungus.

## How a run gets in

`evidence` records the most specific place that names the marker. Library name and title come first,
then sample fields, then the protocol, because sample fields are often shared by the 16S and ITS runs
of one sample. If that place names only another marker, the run is left out, unless rule 2 or 8 applies.

The name of the submitted file (`ena/file_names_*.tsv`) is used only where the labels fail: when they name another marker or
none. In one large study 99% of 8,569 opened files named for ITS were fungal ITS. Over all studies whose labels had kept
them out of the catalog it was 70% of 6,389, so these runs are opened as well.

1. `1_run_names_its`
2. `2_run_names_its_and_other_marker`, or the labels name another marker and the file name ITS
3. `3_run_names_fungi`: fungi, but no marker
4. `4_study_names_its`: only the study title or abstract says so, and it names no other marker
5. `5_study_names_its_or_fungi_among_others`
6. `6_only_the_reads_show_its`: no run says ITS, or all name another marker, but an opened run is fungal ITS
7. `7_filed_as_another_strategy`: filed as WGS, RNA-Seq, OTHER and the like, but amplicon-sized (500 megabases or
   less), environmental, and in a study that names ITS or fungi, or a file named for ITS. About 6 in 10 such studies
   hold fungal ITS. Also runs up to 1,000 megabases whose organism is just "Fungi" or an uncultured fungus, or an
   environmental sample named for fungi, and the runs of `found_runs.csv`, which no label gives away. Add runs found by
   opening them there, and what their reads show to `calls.csv`.
8. `8_reads_show_its_labels_another_marker`: an opened run is fungal ITS although its labels say 16S, 18S, COI or another
   marker. The rest of its study's runs with such labels join it when a tenth or more of those opened are ITS.

`status` says what to do next. A run's own reads decide when it has been opened (`own_read_call`).

- `ready`: fungal ITS, by its own reads or by its labels plus an opened run from the same group.
  In a mixed study it takes 15 or more opened runs, at least 95% of them ITS.
- `ITS, organism unclear`: its reads are ITS, but neither they nor the labels point to fungi.
- `other organisms`: ITS of plants, coral algae, parasites or oomycetes.
  `not_fungal.csv` lists studies put here (or under `not ITS by its reads`) by hand, with the reason: made to study something else, and under a tenth
  of the reads match fungi. Studies that looked for fungi and mostly found their host stay `ready`.
- `labelled ITS, reads unclear`: opened, or 15 or more of its group were, but neither the motifs nor the spacers of named
  fungi were found.
- `not ITS by its reads`: opened, and it is 16S or something else.
- `probably not ITS`: not opened. Either no label names ITS and the group's opened run shows neither ITS
  nor 16S, or 15 or more of the group's runs were opened and none is ITS.
- `check each run`: not opened yet, in a study where the labels cannot tell.

`wrong_coordinates.csv` lists studies whose coordinates mean nothing, such as a longitude that counts up from sample to
sample because a spreadsheet filled it in. They place no run.

## Limits

- For most `ready` runs the evidence is their labels plus one opened run from the same group.
- The motif check is conservative. Short reads that stop before 5.8S or LSU can be fungal and still be
  called "ITS, not clearly fungal" or "unclear".
- Five opened runs cannot rule a mixed study out. Unscreened never means "not fungal".
- Runs labelled as another marker, in a study that mentions neither ITS nor fungi, are not opened. One of 672 such studies
  held fungal ITS in the file opened (2026-12-23).
- Runs filed under a strategy other than AMPLICON are found only when their own labels or file names say ITS or fungi, or by rule 7.
  Their titles and FASTQ links are missing, because only amplicon records are downloaded from ENA.
- Places come from NCBI's country, then the submitter's text, then coordinates, then a place named in the
  study's title or abstract (`country_source`). The last is used only when the text names one country in
  scope and no other, and it can still be wrong.
- `geo_world.py` then reads "City, Country" text, states named alone, oceans and Antarctica. North America takes
  what this puts there by place text or coordinates. In the world scope a run that nothing places has no country and
  the region `Location unknown`, and a run is `North America` only when a study's title is the only sign of it.
  Regions follow NCBI, so Russia is in Europe and Turkey in Asia.
- New runs reach ENA some weeks before NCBI's public bucket. Until then `screen.py` can't read them, and they stay
  `check each run`. Their `sra_mb` is the size of ENA's FASTQ files.
- `location_flag` marks coordinates that disagree with the country, often a missing minus sign. They are
  corrected only when the run has no country, the study's text names the country, and flipping the
  longitude lands there.
- Submitter email addresses in the metadata are dropped.

## Weekly update

```bash
python update.py --state state --work work
```

`state` holds what one update hands to the next: ENA's records, `calls.csv` and the last tables. It is replaced only when the whole
update has succeeded. Without it, everything is downloaded and built from the start.

1. ENA is asked for records that changed since the last update, and again for those released in the last 60 days.
2. NCBI offers its run metadata only as one full copy, so its files are downloaded one by one and reduced to the rows `build.py` uses.
3. `build.py` runs, `screen.py` opens runs in new groups, then runs `build.py` lists in `to_sort.csv`, up to `--max-open`.
   Runs opened before are not opened again. Recent runs whose reads could not be opened are tried again for 60 days.
   A copy can be older than the last one, or lack runs that are public: that of 2026-12-23 ended on December 8 and lacked about 1 in 200
   older runs. The rows of all runs in the catalog, and of recent ones, are therefore kept from update to update (`raw/ncbi_kept.parquet`).
   A run missing from the copy stays if it is later than the copy reaches or ENA still lists it. The notes say when the copy is more
   than a week behind.
4. The new tables are compared with the last ones.

An update stops without replacing anything if NCBI changes its files during the download, or if more than 2% of the runs seem to have gone.

A release holds the tables above and:

| File | Holds |
| --- | --- |
| `changes.md`, `update.json` | what changed, for people and for programs, counted in samples as on the catalog page |
| `added_runs.parquet` | runs that were not in the last catalog |
| `changed_fields.parquet` | run, field, old value, new value |
| `sample_units.parquet` | run, and the real sample it belongs to (`sample_unit`, from `real_samples.py`). Count samples by it, because some studies are filed under one BioSample |
| `withdrawn.parquet` | every run that has left the catalog, with the date we noticed and why: withdrawn, no longer public, or its record changed and no longer matches |
| `sample_terms`, `run_roles`, `vocabulary.csv` | cleaned habitat, host and location, described in [`terms/`](../terms/README.md) |
| `papers`, `study_papers`, `recovered_values`, `study_status` | the tables described in [`papers/`](../papers/README.md) |

North America (the USA, Canada and Mexico) is released as `north-america-DATE`, and everywhere else as `world-DATE`, without paper tables or sample terms so far. No run is in both.
The live site takes its studies only from a release called `catalog-DATE`, which needs every study that the site lists. The workflow doesn't make one yet.
The workflow starts on Mondays at 11:17 UTC and again on Monday at 16:43 and Tuesday at 11:17, because GitHub can skip a start. The later
starts leave out a catalog that was released in the last few days (`due.py`). Starting it by hand updates both.
The releases `catalog-ena-copy` and `world-ena-copy` are the workflow's own copies of ENA's records.

The other fungal loci ([`loci/`](../loci/README.md)) have their own update, `update_loci.py`, as a third job in the same workflow. **It is
switched off**: the scheduled run skips it. The comment `OTHER LOCI` in `.github/workflows/weekly-catalog.yml` says which line switches it on. It reads
the ITS catalogs' newest releases and releases its own tables as `loci-DATE`, with `added_run_loci` and `gone_run_loci` for what changed.

The data is under [CC BY 4.0](../DATA_LICENSE.md).
