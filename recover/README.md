# Finding the places that records leave out

Many archive records do not say where samples were taken. Those samples stay in the catalog, and this step looks for the place:
first in the full record, then in the papers, then by asking the people who took the samples. Every clue sits beside the record
with its source. Nothing here changes the catalog.

## Run it

```bash
cd recover
pip install -r ../catalog/requirements.txt -r ../papers/requirements.txt
python gaps.py        --catalog catalog_dir --out out/gaps.parquet
python records.py     --runs runs_without_place.parquet --out out --private private --cache cache
python ../papers/search.py ... && python ../papers/match.py ...      # see papers/README.md, for the studies in gaps.parquet
python read_papers.py --judged out/judged.parquet --papers out/papers_seen.parquet --raw raw --cache cache --out out --private private
python globalfungi.py --catalog catalog_dir --terms sample_terms.parquet --out out --cache cache      # once for each GlobalFungi release
python propose.py     --gaps out/gaps.parquet --records out/records.parquet --links out/judged.parquet --papers out/papers_seen.parquet \
                      --places out/paper_places.parquet --globalfungi out/globalfungi_samples.parquet --raw raw --out out --private private --answers answers.csv --searched 2026-12-24
python letters.py     --recovery out/recovery.parquet --gaps out/gaps.parquet --links out/judged.parquet --runs runs.parquet --private private --date 2026-12-24
python -m pytest tests
```

`raw` is the folder `catalog/fetch.sh` fills; only `raw/geo` is read. `update.py` does all but the letters each week, for studies that are new
without a place and every 90 days for those still open.

## Output

`recovery.csv` has one row per study with samples that lack a place.

- `reason`: what the submitter put in the place field. `left blank`, `field absent`, `said not to apply`, `withheld` (on purpose), or `not passed on`,
  when a copy of a record says the place was left behind in the archive it came from.
- `status`: `found`; `check` (the paper names several places, or disagrees with the record); `likely` or `hint` (only the submitter's address is known); `open`.
- `found_in`: `author`, `archive record`, `study text`, `paper`, `GlobalFungi` or `submitter's address`. `doi` is the paper. `detail` holds the words that name the place.
- `country`, and `lat`, `lon` only when the paper gives one point for the whole study. A study with several places gets a country and no point.
- `trust`: how often that kind of clue named the right country in the test below.
- `original_record`: the study's page in China's archive (NGDC), when this record is a copy of it.
- `next_step`: what to do now. `can_ask`: whether there is someone to write to.

`globalfungi_samples.parquet` has one row per sample of ours that GlobalFungi also holds, with its country, coordinates, habitat (`biome`), sampling years and
the soil pH its paper measured (`ph_study`). `fills_country`, `fills_coordinates`, `fills_date` and `fills_habitat` mark what our record lacked.
`globalfungi_links.csv` says how each pair of studies was tied. Credit GlobalFungi with its release, and the original study in `doi`.

## How far to trust it

Tested on 2026-12-24 on 500 random studies outside North America whose place the record does give, without looking at it:

| Clue | Studies it could be tried on | Right country |
| --- | --- | --- |
| Paper, at least 95% of its evidence on one country | 119 | 118 (99%) |
| Paper, less agreement: `check` | 17 | 14 (82%) |
| One country named in the title or abstract | 108 | 106 (98%) |
| Submitter's address in China | 276 | 272 (99%) |
| Submitter's address elsewhere: `hint` | 171 | 125 (73%) |

An address in China is `likely`, not `found`: it says where the submitter works. Do not count or map `likely` and `hint` rows as places.
The test papers were found by accession number. Studies without a place are harder, since more of them are laboratory
work. So 60 of the papers' answers for those were also read by hand: 30 of 30 were right for China and 27 of 30 for other countries, or about 97% of all.
The three errors named a supplier of tubes, a seed stock center and the origin of a mosquito colony; the rules now skip such sentences. The rules were
adjusted after looking at both checks, so expect a little less on new studies.

A point from a paper is good enough for a region, not for a spot. For the test studies it lay within 25 km of every sample in 19 of 37, and within 100 km in 32.

GlobalFungi prints no archive numbers, so its studies are tied to ours by numbers in the papers and by sample names. On 177 pairs whose number is known, names used by few
studies gave the right study 172 times, and the 5 misses matched few names and shared no wording, which is now not accepted. Where both give coordinates, they lie within
5 km for 94% of samples and within 50 km for 98%. Coordinates from the 19 studies that usually differ by more than 50 km are not used.

## Asking authors

`letters.py` drafts one message per person, covering all of their studies, those with the most samples first, with a table to fill in. It never sends.
It asks people first to correct the archive record itself, where everyone will find the answer, and offers to show it here otherwise.
For samples from people it asks only for the country or city.

Names and addresses come from public records and papers. They go to the `--private` folder and must not be committed or published.
`asked.csv` there records who was asked, when, and what came of it, so nobody is asked twice. Write one reminder at most, and none to someone who declined.

Answers go in `answers.csv` here, one row per study, and outrank every other clue. Enter only what the person agreed to have shown.
`credit` is the name they want credited, or empty.

## Limits

- One place per study. When a study has several, sample by sample places come from `papers/` where a table names the samples, or from the author.
- Only open-access papers are read in full. For the rest, only the title and abstract are.
- Copies of records from China's archive (NGDC) lost their places. Its project pages say whom to ask and are read; its sample pages, which may
  hold the place, do not answer programs. `original_record` gives the page for a person to open.
