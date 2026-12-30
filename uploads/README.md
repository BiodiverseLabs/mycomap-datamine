# Private eDNA uploads

A pool of demultiplexed Nanopore reads, one FASTQ file for each well, is cut, cleaned and compared with DataMine before it is made public.
Every read gets one outcome, so the outcomes add up to the reads in the files. No pool data belongs in this repository.

| File | What it does |
| --- | --- |
| `sheet.py` | Reads and checks the sample sheet. Its first lines list the columns |
| `process.py` | `cut` cuts and cleans each well with the code of `../sequences` and `../chimeras`. `count` gives every read its outcome. Its first lines list the outcomes |
| `genbank.py` | Fetches the GenBank records of plants, animals and other non-fungi, used to learn cuts (`../sequences/learn_records.py`) and to name matches |
| `references.py` | Makes the reference files of plants, animals and other non-fungi from those records |
| `voucher_references.py` | Makes the reference files of MycoMap's validated specimens, whose votes name fungi |
| `ordinary.py` | Makes the reference files of ordinary GenBank records of fungi, and leaves out those with a doubtful name. Its first lines say which |
| `names.py` | Gives each sequence a tentative name and a likely group, with the matches they rest on. Its first lines have the limits, and how often names were right |
| `listed.py` | `make` lists every ITS sequence of DataMine once for each edition. `find` looks a pool's sequences up in it |
| `pools.py` | `write` leaves a pool's counts in private storage. `gather` adds up what the other pools hold of its sequences |
| `neighbours.py` | Finds the nearest other sequences in DataMine |
| `report.py`, `report.html` | Write the report: a page, JSON and tables, with every read that was dropped |
| `again.py` | Gives finished reports new names and groups, after a change to `names.py` or its references, without checking the pools again |
| `renew.py` | Makes the references of `voucher_references.py` and `ordinary.py` again when their data is newer, and checks each new set before it is used |
| `weak.py` | Sets finds that are probably contamination in the lab apart in finished reports, in a category that is hidden until someone asks for it |
| `names.sh` | Runs `again.py` for all finished reports, on a machine that the site's server starts once a month, and changes none of them |
| `get_references.sh` | Gets the newest references, on the machine |
| `pool.sh` | Runs all of this for one pool, on the machine that the site's server starts |
| `worker.sh` | Puts the programs and the data they need where that machine finds them |

```
python process.py cut POOL sheet.tsv FASTQ_DIR --flanks ../sequences/flanks-2026-12-30.tsv
python process.py count POOL --known known.parquet --flanks ../sequences/flanks-2026-12-30.tsv
```

`known.parquet` holds the pool's sequences that DataMine already has: region, sequence, and `neighbour_copies`, which is empty unless DataMine
flags the sequence as a likely error.

The site's side is `../site/server/src/uploads.rs`, and `../site/deploy/uploads-setup.sh` makes the storage, the rights and the key. The API is described at
https://datamine.mycomap.org/downloads#uploads.

MycoMap.org sends its own runs with the key that `DATAMINE_UPLOADS_SERVER` names. It sees only its own pools. It gives each a `reference`, the run and the version of its
reads, so that a request sent twice makes one pool. A pool that `replaces` another marks that one as replaced once it is done. Only an administrator releases a pool:
MycoMap.org may pass that on, with the account number and the name of who asked.

## Pools count before they are released

Only for pools that MycoMap.org sends (`joins` in `job.json`). Each leaves its counts for the others, and its report says what other private projects hold, never which
ones. A read that is single here counts when another pool holds the same sequence and doesn't call it a likely error. A pool never supports itself: neither its own file nor that of a pool
it replaces counts, nor do samples of the same name in another pool, which are the same DNA sequenced again. Wells of one sample are one sample, blanks and mocks are left out, and removing a pool removes its counts. Other people's pools neither give nor get
these counts. So far only the reports use them, not the public pages.

## References that renew themselves

`renew.py` runs on the site's server every day (`../site/deploy/refresh.sh naming`): with last night's specimens, and with GenBank's records when a new release of them came. It keeps the last 14
sets. A set that is much smaller than the one before, or names known sequences worse, is not used, and the site emails why. The server sends each new set to `references/` in the private storage, where the
machines find it. The other references (plants, animals, UNITE and GenBank's types) are renewed by hand.

A finished report keeps its names. Once a month a machine works out what each would say with the references in use, and `new_names` of a pool tells how many names would change.
Its owner can look at the list and take them (`POST /api/v1/uploads/ID/names`); the report as it was stays in the storage, in `report/before/`. Released pools are left alone.

All names are tentative. A later way of naming can take the place of `names.py` without touching anything else: DM numbers, reads and counts don't depend on names.

## Weak finds

In two pools that were handled together, one strong sample often left thin traces of its DNA in others. `weak.py` sets such finds apart, for the pools it is asked to. The mark is on a DM number in one
sample, never on the DM number itself. `samples`, `wells` and `in_wells` leave weak finds out; `weak_samples`, `weak_reads` and `weak_wells` hold them, with the reason, and `reads` holds both. Its first lines have the rule.

## Rules

- A sequence that cleaning drops still counts when DataMine lists exactly that sequence without a likely-error flag. The same goes for single reads.
- A sequence read twice or more in the pool, but not in DataMine, is reported apart from the kept ones, with a note when it is one base from a much
  commoner sequence of the same well.
- A single read that matches nothing is counted as a singleton and not reported as a new sequence.
- A GenBank record of something nobody saw, such as "uncultured Chlorophyta" or a killifish "environmental sample" from soil, gives neither a name nor a
  group. Records that GenBank marks as filed under a doubtful organism are left out, and so is one large submission from soil (`references.py`).
- Sequences get a DM number whether or not they are fungal. The number depends only on the bases, so names and groups can change and it can't.

- MycoMap's validated specimens name a fungus first: at 99.5%, then at 99.2%. GenBank, its ordinary records too, and UNITE are asked only where no validated specimen is that close, and
  70% of their records have to agree. Plants, animals and algae get their species from GenBank in the same way. A species that one record of GenBank or UNITE
  alone gave is marked with `one_sequence` in report.json, whatever its group. So is a plant's when all its records have one sequence, because plants often share their ITS.
  `one_record` says besides that this one record is an ordinary one of GenBank, neither a type nor in UNITE: some of those have a wrong name. How many
  specimens have to agree, and whether MycoMap goes first, are settings at the top of `names.py`.
- Older names, of MycoMap's specimens too, are replaced with those MycoMap.org uses before anything is counted. They are looked up as written, apart from capitals. The site's server asks for its list when a pool
  starts, and leaves it beside the pool; `taxonomy_of` in report.json is its date.
- A finished report can get new names. `report_version` of a pool then changes, and `named_with`, there and in report.json, says which rule gave the names.
  A pool without `named_with` was named by the older rule.
- A name is tentative, and says what it rests on, and `cannot_tell_from` lists the species with a
  reference as close as its own, or closer, because ITS can't tell them apart. When the closest references disagree, the genus or family they agree on is given instead of a species.

Tests: `python3 -m pytest -q uploads/tests`
