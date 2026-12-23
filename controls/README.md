# Labelled controls

Which runs of each study its submitters labelled as controls, and which sequences those controls held. Facts for the reader, with no
judgment: a sequence found in a blank is not called a contaminant, because common fungi reach blanks from the samples beside them, and
skin yeasts or dust molds can be real finds in any sample.

- `control_samples.parquet`: one row per control run, with its kind (`negative` or `positive`), the submitter's own words, the step it
  checks where the words say so, the field that names it, any doubt that it is a control, and its reads.
- `control_sequences.parquet`: one row per study, ITS region and sequence, with its reads and runs in that study's negative and positive controls.

```
pip install -r requirements.txt
python control_tables.py --runs runs.parquet --roles run_roles.parquet --terms sample_terms.parquet --observations 'OBS/*.parquet' --reads-opened opened.csv --doubts doubts.csv --out DIR
python -m pytest tests
```

## Keep in mind

- A study without a row has no control labelled in the archive. That does not mean none was run.
- "In the blanks of 6 studies" needs the right total beside it: the studies that hold the sequence *and* have a labelled blank that was read.
- Empty read counts mean the run was not read. 0 means it was read and held no complete ITS.
- If only part of a run was read, say so. A sequence not seen in a control may be in the rest of it.
- `../terms` decides what counts as a control, from run names and titles and from the sample's own record. A few are really treatments, such as mock-inoculated plants. List them in
  `doubts.csv` (study, control_role, doubt).
