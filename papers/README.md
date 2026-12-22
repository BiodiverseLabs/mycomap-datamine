# Papers behind the catalog

Links each study in the catalog to the papers that made its data, then reads those papers for what the archive record
leaves out: primers, PCR details, coordinates, sampling dates and places.

Nothing is merged. Every found value sits beside the archive's own value, with the paper, the section or file, and the words it came from.

## Run it

```bash
cd papers
pip install -r requirements.txt
python search.py  --studies studies.parquet --out candidates.parquet --cache cache        # about 30 minutes the first time
python match.py   --studies studies.parquet --candidates candidates.parquet --cache cache --out out
python extract.py --runs runs.parquet --judged out/judged.parquet --papers out/papers_seen.parquet --cache cache --out out
python globalfungi.py --samples GlobalFungi_6_sample_metadata.txt.gz --links samples.csv.gz --runs runs.parquet --out out   # optional
python tables.py  --runs runs.parquet --studies studies.parquet --work out --out release --searched 2026-12-22 --gf-papers papers.csv
python -m pytest tests
```

`studies.parquet` and `runs.parquet` come from `catalog/`. `samples.csv.gz` and `papers.csv` are the GlobalFungi overlap results.
`update.py` does all of this each week for studies new to the catalog, and every 90 days for studies still without a paper.
The tables it publishes leave out `quote` and `evidence`, the sentences copied from papers, and replace places given as a whole sentence with the place name, if there is one.

Answers are cached, so to look again for studies that had no paper, delete `cache/epmc` and `cache/openalex` and rerun.

## Output

| File | One row per |
| --- | --- |
| `papers` | paper. `paper_key` is the DOI in lower case, or `pmid:`, `openalex:` or `europepmc:` and a number when there is no DOI. `library_id` is empty, for the link to MycoMap Library |
| `study_papers` | study and paper: relation, confidence, how it was found, and the sentence or reason |
| `recovered_values` | value found: study, sample when known, field, value as written, archive value, whether they agree, source, quote |
| `study_status` | study: matched, probable, possible or unmatched, date last searched, and which gaps were filled |
| `disagreements.csv` | sample whose coordinates or date differ from the archive |

## How a paper is matched

Searches Europe PMC and OpenAlex for the study's BioProject, study and submission numbers, its title, and its most telling words,
and reads the publications submitters listed on their records.

- **made the data, high**: listed by the submitter, same title, or the paper says it deposited the data and resembles the study.
- **made the data, medium**: the paper names the number, but the text is not open to check or resembles the study less.
  Some are companion papers by the same group.
- **probably made the data**: wording only. Not used for reading values.
- **reused the data**: the sentence says the data came from elsewhere, or the paper names many unrelated projects.

## Reading the values

- `level` is `sample` when a table row carries the study's own sample name, `site in paper` when a table gives places or dates we could not
  tie to samples, and `study` when it comes from running text. The last two may describe places outside this study.
- `agrees` is `same`, `differs` (samples only), `not in archive`, `archive empty`, `not compared` or `not in archive form`.
  Coordinates within 5 km count as the same. Dates are compared as far as both go. The catalog writes a bare month or year as its first day, so a
  first day is read as that month or year.
- Primers around the marker are not always fungal ITS primers for these runs: a paper may use several sets. `primers_fit_reads` in `study_status` checks
  them against the region seen in the opened reads.
- `pcr_cycles`, `polymerase` and `read_length` are what the paper says anywhere in its methods, so a paper with several markers or a second PCR gives several.

## Limits

- Only open-access papers in the PMC open data bucket can be read. Supplements in PDF are not read.
- A wrong archive value is not corrected here, only shown beside the paper's.

## Sources to credit

Europe PMC, OpenAlex, NCBI, ENA and the PMC open access subset. GlobalFungi values are credited row by row:
Vetrovsky et al. 2020, doi:10.1038/s41597-020-0567-7, and the original study.
