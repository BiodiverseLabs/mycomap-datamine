# Consistent terms for the catalog's samples

Submitters describe samples in thousands of ways: "Bulk Soil", `ENVO:00001998`, "soils (organic H horizon)".
This step gives every sample one term for what was sampled, one for habitat, a host matched to the NCBI taxonomy,
and a checked location, so that forest soil can be told from gut samples. The submitter's words always stay beside the term.

## Run it

```bash
cd terms
pip install -r requirements.txt
python fetch.py --runs runs.parquet --raw raw                 # about 5 minutes the first time for North America, longer for the world; asks only for new samples after that
python clean.py --catalog catalog_dir --raw raw --out out \
    --recovered recovered_values.parquet --globalfungi GlobalFungi_6_sample_metadata.txt.gz --links samples.csv.gz   # last three optional
python fill_globalfungi.py out/sample_terms.parquet filled.parquet --values globalfungi_samples.parquet --raw raw   # optional, see below
python check.py out/sample_terms.parquet                      # compares with GlobalFungi
python -m pytest tests
```

`catalog_dir` holds `runs.parquet` and `studies.parquet` from `catalog/`. `recovered_values.parquet` comes from `papers/`.
To change a term or a rule, edit `vocab.py`, change `TERMS_VERSION` in `clean.py`, and run again.

## Output

| File | One row per |
| --- | --- |
| `sample_terms.parquet` | sample: the BioSample, or the run where a run has none |
| `run_roles.parquet` | run whose own name or title marks it as a negative control or mock community. Runs not listed are not marked |
| `vocabulary.csv` | term, with what it covers and the nearest ontology term |
| `summary.json` | counts for samples with a ready run in USA, Canada or Mexico, or for all samples with a ready run when the catalog is the rest of the world; `by_region` splits them |

Columns of `sample_terms`:

- `material` (35 terms) and `material_group` (9): what was sampled. `habitat` (16 terms): where. `setting`: outdoor, indoor, or greenhouse or laboratory.
- For material, habitat and host, `_basis` says how good the evidence is, `_from` names the field, and `_original` holds the words the term came from.
  `material_note` and `habitat_note` list other terms that the record also suggests.
  - `sample record`: the submitter's own fields for that sample.
  - `sample type label`: only the archive's label, such as "leaf metagenome".
  - `study`: only the study's title or abstract, which may not fit every sample in it.
  - `GlobalFungi Release 6`: GlobalFungi's reading of the paper, used where the sample record says nothing.
  - `from material and host`: used for "human or animal body".
- `host`, `host_taxid`, `host_rank`, `host_species`, `host_family`, `host_group`, `host_kingdom`, `host_common_name`; `host_submitted` is the submitter's host field.
  `host_relation` is `sampled` when the material is part of the host and `associated` when it is not, as with soil under an oak.
- `sample_role`: sample, negative, mock, or mixed when runs of one BioSample differ. `sample_role_basis` is `assumed` when nothing marks a control.
  Negative controls and mocks get no material, habitat or host.
- `country`, `state`, `lat`, `lon`: from the catalog. Missing coordinates are filled from papers and GlobalFungi only where they are tied to that sample
  (`coordinates_basis`, `coordinates_paper`). `coordinates_differ` marks samples whose archive coordinates disagree with those sources.
  `location_quality` says what a map can trust: plot `submitter's coordinates` and `recovered coordinates`.
- `ecoregion` and `biome`: from the coordinates. Empty when the coordinates are in doubt. They describe the region, not the spot: a corn field in Iowa has a grassland biome.
- `collected_from`, `collected_to`, `collected_precision` (day, month, year, range) and `collected_original`. Never more exact than the submitter was.
- `terms_version`: which rules made the row.

### Values filled from GlobalFungi

`fill_globalfungi.py` takes the table made by [`recover/globalfungi.py`](../recover/README.md) and fills only what is empty: country, coordinates,
collection date (years), habitat and material. The weekly update does not run it. Run it again after `clean.py` makes the table anew.

- `globalfungi_filled` lists what was filled in a row, and `globalfungi_paper` is the DOI of the study that GlobalFungi read. Credit both.
- `country_basis`, `coordinates_basis`, `collected_basis`, `habitat_basis` and `material_basis` say `GlobalFungi Release 6` for a filled value.
  `country_basis` is `catalog` for the others. `region_group` is not changed.
- `globalfungi_ph` is the pH that the study measured, never GlobalFungi's modelled value.
- Not filled: coordinates of studies where GlobalFungi usually differs from the archive by more than 50 km, points in another country or at sea,
  dates where the submitter wrote one that we cannot read, and values that differ among the samples registered under one BioSample.
- To take all of it out again: `python fill_globalfungi.py filled.parquet out.parquet --remove`.

## How a term is chosen

1. Ontology codes standing alone are replaced by their names. Runs of consecutive codes made by dragging a spreadsheet cell down are ignored.
2. Rules in `vocab.py` run from specific to general, and each word counts once, so "leaf litter" is litter and not leaf.
3. Fields are read in a fixed order. A later field may make a term more exact (soil to rhizosphere soil) but cannot overrule it.
4. When one text names several things that do not fit together, no term is given and the note lists them.
5. Names of places are ignored for habitat: "Baskins Creek" is not water and "Yosemite National Park" is not a town park.

## Limits

- Errors by submitters stay. If a leaf sample is recorded as soil, it is soil here, though the note often shows the conflict.
- "Control" alone usually means an untreated plot, so it does not mark a control sample. Some real controls are missed.
- Agreement with GlobalFungi, where the term came from the sample's own record: 93% for North America, 96% (material) and 95% (habitat) for the rest of the world. Part of the difference is definition: we call Antarctic soil tundra or alpine, not desert.
- Habitat is known for fewer of Asia's samples than of other regions', since many records there name only the soil or the crop.
- `setting` is empty unless the sample's own fields, or the study title for greenhouses, say so. Potted plants described only in a paper look like any other.

## Sources to credit

ENA and NCBI BioSample; NCBI Taxonomy through ENA; the Ontology Lookup Service; RESOLVE Ecoregions 2017 (Dinerstein et al. 2017,
doi:10.1093/biosci/bix014, CC BY 4.0); GlobalFungi (Vetrovsky et al. 2020, doi:10.1038/s41597-020-0567-7) and the original study.
