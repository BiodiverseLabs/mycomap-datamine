# GenBank

DataMine's copy of what GenBank holds of fungal ITS, 18S (SSU) and 28S (LSU). It is a source of its own beside the public samples: a record is never counted as a sample, a study or reads.

| File | What it does |
| --- | --- |
| `fetch.py` | Keeps `records.sqlite`, one row for each record with everything it says about its specimen and paper. The first run takes hours, because NCBI is slow with old records; later ones fetch what is new or changed and take out what was withdrawn. With `--of genes` it keeps another copy, of the LSU and SSU records that don't mention ITS |
| `fetch_sets.py` | Fetches the bulk amplicon sets (Targeted Locus Studies) of ITS and of fungal 18S and 28S, which a search of GenBank does not find. Sets of the 18S of all eukaryotes are left out. With `--again` it looks for new, changed and withdrawn sets |
| `update_due.py` | Tells the weekly job whether this week's update is already out, and whether NCBI wants large jobs at this hour |

`../site/edition/from_genbank.py` cuts all of it into ITS1, ITS2 and the windows of 18S and 28S that the reads are cut into (`../sequences/windows.py`), gives the pieces their DM numbers and makes the files that the site reads.

## Every week

`.github/workflows/weekly-genbank.yml` brings the copy up to date on Wednesdays (or later in the week if GitHub starts it late, always at night in the United States or on a weekend, as NCBI asks), joins it with MycoMap's specimens of that day and publishes the site's files as a release `genbank-YEAR-MONTH-DAY`.
The copy itself is in the release `genbank-copy`. The server looks once a day for a newer release (`site/deploy/refresh.sh genbank`), makes a new edition with it, checks that and switches. A release
that lost more than 5% of the records or of the sets' sequences is not used.

## Rules

- **Names are the submitter's.** They are shown as such. They name no DM number and change no name. Beside one stands what MycoMap calls it today, if that differs, and a search by either name finds the record.
- **One specimen counts once.** A record goes with a specimen of MycoMap if it has the same accession, or names the same iNaturalist or Mushroom Observer observation. In links between ITS1 and ITS2,
  records with the same number of a voucher, culture or strain and the same genus are one find too, and specimens and types are counted beside all others. A number that two people both use for one genus joins their records.
- **Uncultured and environmental records are marked,** and kept apart from specimens and cultures.
- **18S and 28S are counted apart from ITS,** and each window apart from the others. A record in both copies counts once.
- **Only whole pieces make links** between ITS1 and ITS2. Many records stop inside one of them.
- **Sets are counted apart from records.** A set lists the different sequences that a study reports, without samples or reads.
- **Coordinates stay out of what the site shows,** because a place may be private where the specimen was first posted.

Tests: `python3 -m pytest -q genbank/tests site/edition/tests/test_from_genbank.py site/edition/tests/test_genbank_release.py`
