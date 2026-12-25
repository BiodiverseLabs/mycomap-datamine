# Ecological labels

Two things are worked out for each sequence that 5 or more studies found, and they are never joined into one label:

- **Measured:** the materials and habitats where its DNA turns up more often than usual, counted from DataMine's own samples. It says where
  the DNA was found, not that the fungus lives or feeds there.
- **Predicted:** a genus and lifestyle, when the closest named records agree on one. The lifestyles are FungalTraits' and FUNGuild's.

The website shows both on a sequence's page. `../site/edition/ecology.py` puts them into an edition.

## The databases are not in this repository

Neither [FungalTraits](https://doi.org/10.1007/s13225-020-00466-2) nor [FUNGuild](https://github.com/UMNFuN/FUNGuild) states a license that we could find, so
no part of either is copied here. The code reads your own copies. Credit both, with their versions, wherever you show what they say.

| Input | Columns used | Where it comes from |
| --- | --- | --- |
| FungalTraits, the genus table as CSV | `GENUS`, `primary_lifestyle`, `Secondary_lifestyle` | The current table that the paper links to. The labels of December 2026 used version 1.2 |
| FUNGuild as CSV | `taxon`, `taxonomicLevel` (13 is genus), `guild` | FUNGuild itself, or the copy in the R package [microeco](https://github.com/ChiLiubio/microeco), which is GPL-3 and was used in December 2026 |
| [UNITE+INSD 2024](https://zenodo.org/records/13336328), ITS1 and ITS2 | | Zenodo, CC BY 4.0 |
| MycoMap specimens and GenBank types | | The voucher files an edition is built from |
| ITS records of other organisms | | Fetched from GenBank by `nonfungi.py` |

## Recount for a new edition

Recount whenever an edition holds other runs than the one before. Use **the same run list and the same likely errors as the edition**: otherwise a page would show
two different numbers of studies, and `ecology.py add` refuses the file.

```bash
cd ecology
pip install -r requirements.txt        # and vsearch 2.27 or later

# 1. Count. This reads every observation, so run it where they are
python count.py WORK --runs runs.csv --terms TERMS --papers PAPERS --observations 'packed/*.parquet' --likely-errors likely_errors.parquet --memory 24GB

#    or, if the edition is counted already (../site/edition/public.py), from that count. This reads far less
python count.py WORK --runs runs.csv --terms TERMS --papers PAPERS --counted COUNTED --likely-errors likely_errors.parquet --memory 24GB

# 2. The references. Only when UNITE, the vouchers or the types changed
for r in ITS1 ITS2; do python lifestyles.py reference REF $r --unite UNITE --vouchers VOUCHERS --leave-out leave_out.txt; done
python nonfungi.py reference REF

# 3. The labels
for r in ITS1 ITS2; do
  for kind in material habitat host; do python links.py WORK $r $kind; done
  python lifestyles.py predict WORK REF $r --fungaltraits FT.csv --funguild FG.csv
  python nonfungi.py mark WORK REF $r
done
python tables.py WORK OUT --known LAST_OUT

# 4. Checks
for r in ITS1 ITS2; do python lifestyles.py check REF $r --fungaltraits FT.csv --funguild FG.csv; done
python specimens.py fetch WORK OUT --unite UNITE
python specimens.py compare WORK OUT

# 5. Into the edition
python ../site/edition/ecology.py make OUT ecology.sqlite
python ../site/edition/ecology.py add EDITION ecology.sqlite NEW_EDITION
```

Before step 3, look at the new studies: `classes.py` lists studies whose sample type is wrong in the archive, studies that are not about fungi, and air studies that were indoors. New places bring
new ones. After step 3, compare the numbers that `links.py` prints with those below. If links hold up much less often on unseen studies, find out why before
showing them.

On 4 processors with 16 GB, `links.py` takes one or two minutes for each kind and `nonfungi.py mark` under two for each region. `lifestyles.py predict` keeps every match in memory: use a
machine with 128 GB. For 1.74 million sequences, both regions at once took about 3 minutes on 64 processors (a c7g.16xlarge).

`count.py --counted` took about a minute on 64 processors, after copying 43 GB. From the observations `count.py` took 30 minutes for all of North America (260 files, 238 GB) on 16 processors with 32 GB (a c7g.4xlarge) and `--memory 22GB`. The disk needs room for the
observations and about 100 GB more.

## How a link is made

A sequence is linked to a class, such as leaf, when 5 or more studies found it there, at 3 or more times the usual odds, with 5% false discovery.
What is usual comes from sequences that about as many studies found, and is worked out inside strata: biome and primers for materials, material and primers for
habitats. Without that, a sequence of one region or primer looks tied to whatever was sampled there. Primers are known only for the studies whose papers name
them, 488 of 1,669 in December 2026, so that part is incomplete.

One lab can be many studies: each NEON site counts as a study, but one lab reads the samples of them all, with one protocol. So `classes.py` gives the sites a stratum
of their own, and the test on unseen studies keeps them on one side. A stratum that was sampled for one class only can't tell classes apart, so its studies are in the counts that the
page shows, but not in the test. NEON's soils are such a stratum for material, and change no material link.

South America is kept apart in every stratum, so a fungus that lives on one continent does not look tied to whatever was sampled most there. Tropical grasslands and savannas are
a biome group of their own, not joined with temperate grassland. With both continents in one stratum, about as many links hold up on unseen studies, but there are 6% more of them.

Each link is then looked at inside single studies that sampled the class and something else. Samples are compared only with others from the same biome: one study
sampled forests in Panama and grasslands in the USA, and a sequence that is in only one of those may just need the climate.

| Column | Inside single studies | On the site |
| --- | --- | --- |
| `material_within` | The same pattern in most of 3 or more studies | Yes |
| `material_across_only` | Fewer than 3 such studies | Yes |
| `material_mixed` | No clear pattern | Yes |
| `material_conflicting` | The opposite, or a kind of link that failed on unseen studies (below) | No |
| `material_raw_only` | Gone after the correction | No |

`habitat_` and `host_` columns are the same. Almost no link to a host plant survives the correction, so hosts are not shown.

## How well it works

North America with NEON, and South America, December 2026:

| Check | Result |
| --- | --- |
| Links found in half of the studies, tested inside single studies of the other half (50 splits) | Of the kinds shown and testable, materials: 50% agree, 45% unclear, 5% opposite. Habitats: 33%, 62%, 6%. With the classes dealt out at random, 9% and 4% agree. 44% and 74% could not be tested |
| Links against the source on GenBank specimen and culture records with the same sequence | Materials without air: 55% agree, 33% by chance. Habitats: 73%, 59% by chance. Measured before the failing kinds were hidden |
| Lifestyle, species hidden from the reference | About 98% right |
| Lifestyle, whole genus hidden | About 72 to 83% right, however close the match |
| Known fungi marked as maybe not fungi, 1,200 for each region | None with their species hidden from the reference; 1 and 3 with their genus hidden |

Kinds of links that did not agree at least twice as often as they went the opposite way are not shown (`HIDDEN` in `classes.py`): dead wood, flower, fruit or seed, desert, shrubland and wetland in both regions,
grassland in ITS2, and tundra or alpine in ITS1. Asking for support inside single studies did not rescue them. The same tests chose them, so check the list again at each count: `links.py` prints both tests by class.

Weakest of those shown: habitats, more than materials; tundra, which agreed least with specimens; and air, stem or bark, urban places and ITS2 litter, which had fewer than 100 tests or none. The figures depend on how the studies are split: sets of ten splits can differ by 20 points or more for one kind. Water, animal, food and indoor samples are not counted.

## Known limits

- UNITE holds some plant and other DNA under fungal names, so a genus can be wrong even at a close match. `nonfungi.py` looks for that among the linked sequences only.
- That check compares with a sample of GenBank, not all of it. The sample behind the live labels and the one `nonfungi.py` draws now marked quite different
  sequences: of the 108 (ITS1) and 699 (ITS2) marked on the site, the new check finds 7 and 489, and marks 36 and 300 others. An unmarked sequence is not
  proven to be a fungus. `--known` keeps what earlier checks marked.
- The lists of genera count sequences, not species: one species can have many.

## What changed since the labels of December 2026

The links are the same, number for number. Three things differ:

- Every sequence is now compared with the reference itself. Before, most took the result of their 97% group, and about half were never compared. Where both exist they agree
  on the lifestyle for 95% of a sample of 8,778 ITS2 sequences, and name two different ones for 6.
- Sequences whose five studies include materials that are not a class, such as moss, now get a row too.
- The reference of other organisms is larger and cleaned differently, and a mark needs 80% identity instead of 70%, so `may_not_be_a_fungus` changes most.

## Output

`tables.py` writes `ITS1_ecology.parquet` and `ITS2_ecology.parquet`, one row a sequence, and `sampled.csv`, how many studies sampled each class.
`"material: leaf"` is the number of studies that found it on leaves, and `"material log2: leaf"` is log2 of (found + 1) / (usual + 1). It also writes three lists of
genera: `genus_ecology.csv`, `fungaltraits_blank_genera_with_evidence.csv` (genera without a main lifestyle in FungalTraits that have linked sequences) and
`genera_split_between_materials.csv` (found both below and above ground). They hold FungalTraits' lifestyles, so credit it.
