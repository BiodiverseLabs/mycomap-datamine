# Catalog of public fungal ITS runs

Finds fungal ITS amplicon runs in the Sequence Read Archive from public metadata, places them on
the map, and checks the labels against real reads. The first scope is North America. No sequences
are stored here; the output is a list of what exists and how well it is described.

## Run it

Needs Python 3.11+, `curl`, about 16 GB of memory, 25 GB of disk, and `fastq-dump` from sra-tools.
No accounts or keys.

```bash
cd catalog
pip install -r requirements.txt
bash fetch.sh raw                                             # about 15 GB, metadata only
python build.py --raw raw --out out                           # first pass, from labels
python screen.py out/to_open.csv calls.csv --jobs 8           # opens one run per group, then deletes it
python build.py --raw raw --out out --calls calls.csv --from-step catalog
python -m pytest tests
```

`fetch.sh` skips files it already has. To refresh, remove the newest ENA files and the `ncbi` folder first.

## Output

| File | One row per |
| --- | --- |
| `runs.parquet` | sequencing run: accessions, evidence, status, place, date, habitat, platform, sizes, FASTQ links |
| `samples.parquet` | BioSample |
| `studies.parquet` | study: title, abstract, counts, states, regions, share with coordinates and dates |
| `unscreened.parquet` | study whose metadata names neither ITS nor fungi, with the result if a run was opened |
| `to_open.csv` | run that `screen.py` should open |

## How a run gets in

`evidence` records the most specific place that names the marker. Library name and title come first,
then sample fields, then the protocol, because sample fields are often shared by the 16S and ITS runs
of one sample. If that place names only another marker, the run is left out.

1. `1_run_names_its`
2. `2_run_names_its_and_other_marker`
3. `3_run_names_fungi`: fungi, but no marker
4. `4_study_names_its`: only the study title or abstract says so, and it names no other marker
5. `5_study_names_its_or_fungi_among_others`
6. `6_only_the_reads_show_its`: nothing says ITS, but the opened run is fungal ITS

`status` says what to do next: `ready`, `check each run`, `other organisms` (plant, coral algae,
parasite or oomycete ITS), or `probably not ITS` (no run names ITS and the opened run shows neither
ITS nor 16S; often 18S, LSU or another gene).

## Limits

- `ready` rests on one opened run per study and evidence group, not on every run.
- The motif check is conservative. Short reads that stop before 5.8S or LSU can be fungal and still be
  called "ITS, not clearly fungal" or "unclear".
- One opened run cannot rule a mixed study out. Unscreened never means "not fungal".
- Runs filed under a strategy other than AMPLICON are found only when their own labels name ITS.
- Places come from NCBI's country, then the submitter's text, then coordinates (`country_source`).
  `location_flag` marks coordinates that disagree with the country, often a missing minus sign. They
  are flagged, not corrected.
- Submitter email addresses in the metadata are dropped.
