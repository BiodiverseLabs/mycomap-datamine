# The DataMine website

The site at datamine.mycomap.org: sequence pages, search, places, studies, downloads and an API, over one dated **edition** of the
data. It starts as a preview that needs a MycoMap account to open.

| Folder | What it is |
| --- | --- |
| `edition/` | Python that makes an edition: a numbered folder with everything the site reads, never changed once made |
| `server/` | One Rust program that serves the pages, the search and the API from an edition. The search itself is [`../search`](../search/README.md) |
| `web/` | The pages: plain HTML, CSS and JavaScript, with nothing to build. The server joins the styles and the scripts that a page names into one file each when it starts |
| `deploy/` | The server: setup, deploys, editions, the weekly catalog and daily specimens, the daily request to Library, checks |

## Run it here

```bash
(cd search && cargo build --release)
python site/edition/build.py --help          # what goes into an edition; use seed/ for --papers
cd site/server
cargo run --release -- check EDITION
DATAMINE_ACCESS=open cargo run --release -- serve EDITION ../web   # http://127.0.0.1:5200
```

18S, 28S and the other loci are added to a finished ITS edition, which makes a new one beside it (`edition/loci.py --help`; its tables come from
`loci/details.py`, `edition/public.py`, `terms/clean.py` and `sequences/fungal_marks.py`):

```bash
python site/edition/loci.py ITS_EDITION NEW_EDITION --counted COUNTED --runs LOCI_RUNS.csv --its-runs ITS_RUNS.csv \
  --catalog LOCI_TABLES --its-catalog ITS_TABLES --windows sequences/windows-2026-12-23b.tsv --fungal MARKS
```

The sequences read twice or more in one sample, and found in no other, are added last, so that search leaves out only true singletons. They
come from `edition/public.py --one-sample`, run like the main count (`edition/one_sample.py --help`):

```bash
python site/edition/one_sample.py make EDITION FOLDER --counted ITS_COUNTED ITS_RUNS.csv --counted LOCI_COUNTED LOCI_RUNS.csv \
  --fungal MARKS --likely-errors likely_errors.parquet
python site/edition/one_sample.py add EDITION FOLDER NEW_EDITION
```

Tests: `cargo test` in `site/server`, `python -m pytest site/edition/tests`, and `bash site/deploy/test-box.sh EDITION TABLES`, which sets
up a whole server in a container and uses it.

## Rules

- **Results holds dated reports.** `/results` lists them (`web/pages/results.html`). A report is a page of its own with a script and a data file, styled by
  `web/assets/results.css`, and needs a route in `server/src/site.rs`. Its numbers are fixed when it is made and don't follow the edition, so its header says when it was
  made and from which samples.
- **An edition never changes.** New data makes a new edition beside the old one. It is checked in full (checksums, row counts, test
  questions with known answers) before the site switches to it, and the one before it stays for going back.
- **Measured ecology and predicted lifestyle stay apart.** `edition/ecology.py` puts both in a file of an edition's own, `ecology.sqlite`, for sequences found by five or more
  studies, and the sequence page then shows them in place of "Where it turns up most". `ecology.py add` makes a new edition with it, and the daily editions keep it. Without a readable file the page looks as before. Where a sequence stands out is
  counted from its samples. Its lifestyle is a prediction from the genus of its closest relatives, with FungalTraits 1.2 and FUNGuild each named. Say where DNA was found, never that a fungus lives there.
- **The chimera flag hides nothing.** `../chimeras/flag_all.py` looks for sequences that two commoner ones of the same run could have been joined to make, and
  `edition/chimeras.py` puts what it found in a file of an edition's own, `chimeras.sqlite`, with `add` as for the ecology. The server works out the label, because specimens clear a
  sequence and they change daily. Counts, searches and lists stay the same. Make the file again whenever the public sequences are counted again: `add` refuses one from other runs. Without
  a readable file the page says that chimeras were not checked.
- **Closest names are not identifications.** "Species names of a genus in a place" on the Places page counts the species on MycoMap's specimens, and adds those whose DNA is
  99.2% or more like a named reference: MycoMap's specimens first, then GenBank's types, then UNITE. The page shows which. One name is one species, and a sequence just as
  close to several names counts once. Only names to species and provisional names count; the rest opens in a window of its own. `../sequences/closest_names.py` does the
  matching and `edition/place_names.py add` makes a new edition with the lists. An edition without them shows the specimens alone.
- **Raw data and sources.** The home page says how large the original files are and what each source brought. `edition/catalog.py` works both out; a column `source` in runs.parquet names
  the source, and without it a run is from the SRA. The totals leave out data deposited twice, also
  under another study (`edition/copies.csv`, to be made again from the confirmed copies with each count). `edition/catalog_data.py` puts a newly made catalog in a finished edition, if it lists the same studies. The weekly refresh takes
  its tables from the catalog release, so a source that isn't in there drops out of the totals.
- **The data of the Places page can change alone.** `edition/place_data.py` makes a new edition with another places.json and accumulation.json. The curve there counts exact sequences, not
  species: say so, and never that a place is well sampled. The USA, Canada and Mexico are listed by state or province. Any other country is one
  place: in places.json its name stands for the country and the state, and in genera.json it follows the two-letter code. The maps by state and the biomes leave it out.
- **A new place for a species is a lead, not a record.** The lists at the top of Places (`web/assets/leads.js`) show species whose DNA was found where MycoMap has no specimen
  of them. The data, `leads.json` and `lead-studies.json`, comes in with `edition/place_data.py`; the scripts that make it are not in this repository yet. MycoMap's specimens in
  it are those of the date the page gives: the daily update of specimens does not change it.
- **The catalog refreshes itself.** Once a day the server looks for a newer
  [weekly catalog](https://github.com/BiodiverseLabs/mycomap-datamine/releases). If there is one, `edition/refresh.py` makes a new edition with it. It
  takes only a release called `catalog-DATE`, and refuses one that lacks over 1% of the ready studies the site lists. The weekly workflow makes none so far: its two are
  `north-america-DATE` and `world-DATE`, and neither has all of the site's studies (NEON, other sources, the rest of the Americas). The
  public sequences change only when `build.py` is run again.
- **The specimens are renewed every day** from [MycoMap.org's nightly files](https://mycomap.org/data-downloads), so new ones can be found
  (`edition/update_specimens.py`, about 2 minutes on 4 cores). They go in `specimens.sqlite`, which the program reads in place of the specimens in `datamine.sqlite`;
  so a day's edition adds about 0.3 GB and shares the rest. It starts from the edition's `vouchers/` folder, which is never served, and refuses files that lost
  over 2% of their sequences or named specimens. GenBank's types, the list of records to leave out and the species counts on Places stay until a build.
  It runs beside the site, so it should stay near 2 GB, as much as the check of an edition takes (`MEMORY`): never hold all rows of a large query in Python at once, because the samples of the commonest sequences alone took 8.7 GB. Between updates, the pages
  ask MycoMap.org for names, validation, flags and places as they are now (`server/src/current.rs`).
- **MycoMap is a source of its own.** `edition/mycomap_source.py` counts its specimens, sequences and DM numbers in every daily update (`pages/mycomap.json`), and writes two lists
  to download. They are never added to the counts of public samples. A specimen's sequences are one find. Which DM numbers a public sample has is kept in `specimens.sqlite`, because
  looking them all up reads much of the samples' file; the next day only new ones are looked up.
- **A link between an ITS1 and an ITS2 needs one molecule or one consensus.** `server/src/edition/linked.rs` works them out when a page asks, from the records that hold a whole one
  of each. Only validated records count, without those flagged as non-target or as on the wrong specimen. Links are never chained, each source keeps its own counts, and a rare link is
  shown as weak, not hidden.
- **What MycoMap set aside stays apart.** `edition/set_aside.py` gives its Trash DM numbers, in files of an edition's own (`aside.*`). None of it is in a count, name, map or link.
  A search finds what was read more than once (`read_again` in `server/src/edition/linked.rs`), marked as set aside, and single reads only when asked (`set_aside=show`). DNA on the wrong specimen never gets that specimen's name, place or date. A day without a usable Trash keeps the one before.
- **GenBank is a source of its own.** `edition/from_genbank.py` puts its records and bulk amplicon sets in files of their own (`genbank.*`, `genbank-sets.*`). They are never added to samples,
  studies, reads or specimens, and a search has a list of its own for them (`genbank=show`). A record's name is its submitter's: it names no sequence. MycoMap's current name stands beside it, from the
  specimen if MycoMap has it, or else from MycoMap.org's list of earlier names (`edition/synonymy.py`, read again every day), or from its longer list, which is private: the server asks for it itself, keeps it beside the accounts and shows single names of it, never the list (`use_names` in `server/src/edition/genbank.rs`). The file of records to download has only names of the first. A link that only one record or specimen has is weak, and bulk sets make none.
- **What raw reads hold is shown apart.** `edition/specimen_reads.py` puts the runs that `../specimens/wells.py` finished into an edition (`reads.*`): each specimen's own variants, the
  other organisms found with it, and likely errors, flagged. What was read only once or twice stays in the run's files. A DM page shows them in a section of their own, and
  `/api/v1/vouchers/{id}/reads` lists all of a well. They are in no other count, name, map, link or search. A well has no name or place of its own: it lists its MycoMap sequences, and shows
  the specimen as it is now, or nothing when none of them is public any more. The daily update carries the files on and writes the list to download anew.
- **What repeats among specimens is verified.** `edition/verified.py` marks each specimen's dominant variant, its other variants that another specimen or run has too, and the DNA of other
  organisms that is in two or more specimens of a species. Matches are exact; a secondary variant is also `distinct` if it is 1.5% or more, by adjusted identity, from the dominant one and those close to it. Wells that share a plate or place of a run don't confirm each other. `/api/v1/vouchers/tags` gives the tags by MM number.
  What a species' specimens hold is counted for the sequences asked about (`server/src/edition/verified.rs`), because names change during the day. The marks are made again with the daily update only.
- **New and changed specimens show within minutes.** Every minute `edition/follow_changes.py` asks MycoMap.org's list of changed sequences what came after the edition's
  files (`changes_after` in the manifest), cuts and numbers those records, and writes them to `/srv/datamine/changes`. The program looks there every 10 seconds and puts them in
  front of the edition, without a restart. `specimens_read` in `/healthz` says when something last changed. The next day's edition starts it over. Only the daily update brings newly
  linked observations, which new sequences are of types, and the counts on the home page. More than 100,000 changes in a day wait for it too. If the list doesn't answer, what was read last stays.
- **Papers open in MycoMap Library when it holds them.** Once a day `edition/library.py` asks Library about the live edition's papers, those of the studies and those
  that GenBank's records name (by DOI and by PubMed number), and saves the answers beside the editions. It only asks, and never writes to Library. If Library doesn't answer,
  or holds less than half of either kind that it held before, the last answers stay; a paper it doesn't hold opens at its publisher or on PubMed.
- **Library can show the data behind its papers.** The same step writes `library-studies.json` beside the answers: for each of Library's works, the studies whose confirmed
  paper it is. Anyone can read it at `/data/library-studies.json`, signed in or not.
- **The species box of a sequence page leads to MycoMap's other sites.** MycoMap.org says whether a species has a map in Atlas and an original description in Library
  (`/api/species-links`). This server asks, with only the name, and keeps the answer for a day (`server/src/species.rs`). Without an answer the links are not there.
- **Search files have a packed index** (`search/src/packed.rs`), which halves the memory they take. An edition built before that still works.
  `edition/pack.py EDITION NEW` makes a new one with its search files packed and everything else shared. A server from before cannot open
  packed files, so install the program first.
- **Public sequences can span several search files.** `edition/build.py` puts up to 16.8 million in each (`--segment-size`; a file can hold
  67 million, but building it would take about 40 GB of memory). The rest go on in `samples.ITS2.1.seg` and so on, and all are searched at the
  same time. A search lines up every match, to work out its adjusted identity, and lists 1,000.
  Fewer files are faster: 2 million sequences in 8 files instead of 1 took 11 to 14 instead of 3 to 4 ms for a typical search, so raise
  `--segment-size` on a machine with the memory for it.
- **What is rarely wanted stays on the disk.** `edition/shelves.py EDITION NEW` is the last step of a build. It splits each ITS search file over shelves: `main`,
  `likely_errors` and, where `edition/groups.py` has said the likely groups, `other` for plants, animals and other life that isn't a fungus. Every sequence is on one shelf and keeps its number (`search/src/shelves.rs`). `DATAMINE_ON_DISK` names the shelves that are not loaded into memory and are searched only
  when someone asks, with `likely_errors=show` or the button on the search page. `loci` there does the same for the memory of 18S and 28S, which are still always searched. With `none` everything is loaded
  and searched, without a new edition. A search that leaves a shelf out still includes the pasted sequence and those of the specimens it found.
- **Regions have fixed numbers,** in `edition/regions.py` and `server/src/edition.rs`. `18S_V5S` lies inside `18S_V5` and `28S_AGF` inside `28S_D2`: never add those up.
  An edition without 18S and 28S still opens, and its pages don't mention them (`data-loci` in the HTML, `web/assets/with-loci.js`).
- **A search of 18S or 28S goes by plain differences first,** and only the closest 1,000 are lined up for their adjusted identity. One window can have tens
  of thousands of matches within 5%: lining up all of them took 5.7 seconds for a whole 18S gene in a copy with 1/32 of the sequences, and this takes 0.2.
- **A search answer counts samples and doesn't name them.** The page asks for a match's samples when someone opens it. With the pilot's 252
  samples copied to 299,880, a search for the commonest species took 1.0 to 1.7 seconds and its answer was under 1 MB.
- **The build keeps the public sequences on disk,** so there can be more of them than fit in memory. With 8 million
  made-up sequences beside the pilot's and `--memory 1500MB --segment-size 2097152`, it took 6.5 minutes on 4 cores and no program used more than 1.8 GB.
- **A sequence's page gets its samples in columns,** with the first 100 in full and the rest of a sample's facts when someone opens it or copies the list
  (`web/assets/samples.js`). In the same test the commonest species' page opened in 2 seconds with 6 MB; sending every sample in full took 6 seconds and 64 MB.
  On a map of more than 2,000 samples, dots hidden under others of the same size and place are left out. The first step, 0.7 to 1.5 seconds, still grows with the samples.
- **A sequence's page counts institutions beside studies,** worked out when the edition is opened, from each study's submitter. `edition/institutions.csv` joins the spellings of one institution, as `edition/names.py` writes them;
  an empty institution means that the name says nothing about who made the data. It is part of the program, so a new line needs a new program and no new edition. A spelling that isn't listed counts as an institution of its own.
- **A study's list of sequences comes from the table `studied`,** made by the build: 0.05 seconds at 19 million rows. An edition made without that table still opens; its lists read the whole `found` table, 1 second in that test.
- **Filters, sorting and page numbers on a study's page read columns,** the folder `studied/` of an edition: one file for each fact, with every study's rows together (`server/src/edition/lists.rs`).
  SQLite would take seconds for a filter on a study with 9 million sequences. `edition/study_lists.py make` writes them from a finished edition, on a machine of its own, with the names that
  [`../sequences/closest_names.py`](../sequences/README.md) found, and `add` makes a new edition with them, which the daily and weekly editions keep. They only fit the very `datamine.sqlite` they were made from. Without them the
  page filters by region and likely errors. The page filters the samples itself, because it has them all.
- The page about NEON (`/neon`) reads the folder `neon/` of an edition, which holds what each NEON sample has in it. `edition/neon.py make` writes it from the counted samples and the closest names in
  about two minutes, and `edition/neon.py add` makes a new edition with it, after checking that both hold the same samples. An edition without it has no link to the page on its home page, and the page says
  that the numbers are missing. Make it again whenever NEON samples or names change. `server/src/edition/neon.rs` says how two groups of samples are compared and what counts as a clear difference.
- **Closest specimens, in order** (Stephen, 2026-12-28; `specimenBand` in `web/assets/sequence.js`): types with exactly these bases, then MycoMap specimens with them, named before unnamed, then the nearest names. A type's
  name is a confirmed one, also where MycoMap has no specimen of it. When types of several names tie, all are at the top, because the sequence can't tell them apart. A type that is the same wherever its bases could be read
  clearly counts as identical too, and the page says so.
- **A study page says why some samples can't be searched.** `edition/not_searched.py` counts the reasons (deposited twice, controls, unclear labels, empty files, other genes) from the catalog and the lists of counted runs and
  confirmed copies. What no reason covers has not been collected yet; the program works that out from the catalog as it is now, so a weekly catalog needs no new count. If the reasons no longer add up, the page says nothing.
- **Closed unless told otherwise.** Without a setting, or with a misspelled one, visitors must sign in. Sign-in uses MycoMap.org's bridge;
  this site holds only its public key and a session cookie of its own, and cannot write to MycoMap.org.
- **With `DATAMINE_ACCESS=browse` anyone can read the pages, and the rest needs an account:** searches, saved searches, a sequence's closest relatives, distances, trees, MycoBLAST,
  jobs, `/files` and every API address that no page needs. `for_visitors` in `server/src/site.rs` lists what opens, and a test tries every address signed out, so a new one stays closed until it
  is added to both. Visitors have at most half of the turns for look-ups (`visitors`), and a limit for each address: 900 requests a minute from the site's own pages, 60 from elsewhere. Search engines may
  list the pages, but not sequences, searches or files. Visitors see the edition's copy of specimen records, with the changes that `datamine-changes` brings, and not the live check.
- **Searches wait in lines of their own.** A search of all sequences uses every core for seconds. So searches (`searching`) and what follows one or takes many, such as the distance chart, the
  sequences of a tree, lists and jobs (`after`), don't take the turns of look-ups (`turns`), and pages stay quick while people wait for a search. The chart uses again what its search just found
  (`Recent` in `server/src/edition/distances.rs`), and the large files under `/data` are packed once for each edition (`packed`).
- **What MycoMap.org knows about the main name comes from its own public addresses** (`server/src/species.rs`): totals, author and
  DNA name check. Only the name is sent, each answer is kept for a day, and the page works without it.
- **The search page has a modern and a classic view.** The modern view, shown first, leaves out MycoMap records that are not
  validated, or are flagged as non-targets or as from the wrong specimen, and says how many. The classic view lists every match. Every new search opens in
  the modern view; a link, a reload or going back keeps the one that was chosen. The server sends everything either
  way; the page does the leaving out (`seen()` and `listOf()` in `web/assets/search.js`).
  The modern view names specimens by their iNaturalist, Mushroom Observer or MyCoPortal number, never by a sequence's MM number (Stephen, 2026-12-30). In the
  MycoMap tab the sequences of one observation make one line (`unitsOf()`). The classic view keeps the MM numbers.
- **In the classic view, a finished MycoBLAST search shows MycoMap.org's own table** in a frame, `/embed/mycoblast/<job>?db=…` there
  (`web/assets/theirs.js`). If it doesn't say it is shown within 8 seconds, the page shows DataMine's table of the same matches, and doesn't
  wait again until it is reloaded. The frame says how high its content is (`{ type: 'size', height }`) and is made that high, so that only the
  page scrolls; until it says so, the frame is as high as the window and scrolls inside.
- **ITS1 and ITS2 are combined through specimens.** When a pasted sequence holds both regions, the list opens with both: records that hold a
  listed ITS1 and a listed ITS2 make one line, compared over both. A public read holds one region, so a sequence that no listed record ties
  to the other region stands alone. The page does this (`join()` in `web/assets/search.js`); samples are added up by the server.
- **Close matches are merged on the page, not in the data.** The DataMine tab, in either view, shows everything at least 99.2% identical to
  the pasted region as one result; people can change that or turn it off. `/api/v1/sequences/together` counts each sample once.
  In the modern view the merged result opens as a summary (studies, samples, reads, specimens, ecology, places) with a full map of
  every find, both drawn by `web/assets/finds.js` from `/api/v1/sequences/finds`.
- **Identity in the DataMine tab is MycoBLAST's adjusted identity** (Stephen, 2026-12-23), worked out by `../search/src/adjusted.rs`: runs of one base
  and repeated pairs are free, and a gap counts once. `differences` and `compared` in a search answer are by it; `all_differences` has the plain count.
  "Identical" is still only for the same bases. The tree and a sequence's own page still count every base.
- **The distance chart looks past the list, out to the next cluster.** `/api/v1/distances` only counts, so it can go to 10% and count every match. Each bar sets how much is merged (`mergeFor` in `distances.js`).
  Bars past the closest 1,000 can be chosen too: `/api/v1/merged` then adds up all matches that close, by the same rules as the chart. A saved result holds only its list, so there they can't.
  `next_cluster()` in `server/src/edition/distances.rs` has the rule, and `web/assets/distances.js` draws it. For ITS1 and ITS2 together, past the list only
  what specimens have counts. Comparing is much slower past 31 bases, so both regions first look as far as that allows and go on only if no cluster shows.
- **MycoBLAST runs only when a person chooses its tab.** The server then sends that one sequence to MycoMap.org with
  `DATAMINE_MYCOBLAST_KEY` and the person's MycoMap.org account number, and reads the matches back (`server/src/mycoblast.rs`). GenBank is
  searched only for the GenBank tab. The search runs under that person's own account and is in their MycoBLAST history, titled "DataMine
  search". Their account must be linked to MycoMap.com; if it isn't, the tab says how to link it. A person can start 15 in 10 minutes.
  Someone who is not signed in can't run one, also once the site is open to everyone.
- **A tree comes with every search,** when `DATAMINE_DIKARYA_TOKEN` is set. The server picks up to 200 sequences (`server/src/edition/tree.rs`,
  also at `/api/v1/tree-sequences`), has [Dikarya](https://dikarya.us) build the tree (`server/src/trees.rs`), and the page draws it (`web/assets/tree.js`).
  Dikarya gets the bases and the labels, never the name someone gave a sequence or who they are. Only the sequence that is on the page gets a tree, not
  all of a pasted list. The same tree is built once and kept for 12 hours. At most 6 are built at once, and a person can start 30 in 10 minutes. `DATAMINE_TREES=tab` builds one only when its tab is opened.
- **ITS1 and ITS2 have a tree each.** Nothing lines up an ITS1 read with an ITS2 read. In tests on 2026-12-23 with MAFFT, trimAl and IQ-TREE, trees with
  both put some sequences more than 100% change away that differ by a few bases, and trimAl's gappyout cut away most of the region that fewer sequences
  had. The same sequences in a tree of one region were all in place.
- **MycoMap.org can show the results inside MycoBLAST,** from `/embed/search`: the results alone, in `web/bare.html`. It is the only page
  another site can frame, and only MycoMap.org can. It opens without a sign-in and holds no data; its searches need one like all others.
  The two pages talk by `postMessage`, as `web/assets/search.js` describes at `shownBy`.
  It tells MycoMap.org how high its results are, so that only that page scrolls, and when the full map opens, which takes the whole window. It opens in the view it is
  sent (`view`), never the one kept in the browser. There the views are named "Charts and map" and "Full table", because MycoBLAST has a Modern and a Classic of its own.
- **FungAI on the home page is MycoMap.org's own chat, in a frame** (`https://mycomap.org/embed/fungai`, opened by `web/assets/fungai.js`; described in `docs/fungai-embed.md`
  of MycoMap.org's private code). A change to the chat there shows here without an install. Anyone can ask, by MycoMap.org's rules and limits for guests, and someone signed in at
  mycomap.org in the same browser is asked for as themselves: signing in to DataMine is not needed and makes no difference. Signing out of DataMine doesn't end that sign-in or clear the chat, so the page after it says to sign out there too. The page learns only how high the chat is. If the chat doesn't
  answer within 12 seconds, a link to MycoMap.org's FungAI shows in its place.
- **MycoMap.org's species pages get their DataMine tab from one address,** `POST /api/v1/species/dna` (`server/src/edition/species_dna.rs`), with the key for the run reports, which also opens `/api/v1/vouchers/tags`. MycoMap.org sends the sequence
  numbers of a page, because which records belong to a species is its rule. Here only whole ITS1 and ITS2 of unflagged sequences count whose validated record has one of the species' names (the sequence itself can carry an older one), and only those within 10% of the species' main sequence.
  A page also gathers other DNA of the same wells, and one yeast would add thousands of places. What is left out is listed with the reason. A public sample or study counts once, whichever of the species' sequences it holds. With `without_shared`, samples that show only DNA another species has too are left out.
  The ecology is measured for each sequence and is never added up. MycoMap.org depends on the answer's shape, so tell that project before changing it.
- **FungAI reads DataMine through the API, with a key of its own** in `DATAMINE_API_KEYS`. `server/src/edition/questions.rs` answers whole questions for it:
  `/api/v1/samples/totals`, `/api/v1/names/{name}`, `/api/v1/genera` and `/api/v1/widespread`. MycoMap.org's tools depend on their shape, so tell that project before changing it.
- **The Feedback panel needs no account.** It is on every page with the beta line, also the sign-in page (`web/assets/feedback.js`). `server/src/feedback.rs` saves each message in the
  file that `DATAMINE_FEEDBACK` names and then emails it to info@mycomap.org. While email is not set up or fails, messages wait and are tried again every 10 minutes. Limits: 10 an hour from one network, 300 a day in all, 50
  emails a day (the rest go the next day). A message from a program that fills in the field people don't see is kept with `spam` and not emailed. Only what someone typed and the page they
  were on is kept, never their network address or account. Messages have no end date: to remove one, delete its row.
- **Members' API keys are managed on MycoMap.org,** like those of Atlas and Vision: people ask for them at `mycomap.org/profile?tab=api-keys` and administrators approve them. `server/src/members.rs` asks
  MycoMap.org whether a key is good, with `DATAMINE_MYCOBLAST_KEY`, and gets its owner's account number. It keeps a yes for 60 seconds and a no for 10. While MycoMap.org can't be reached, a key that was good in the last 10
  minutes goes on working. The two sides are described in `docs/datamine-keys.md` of MycoMap.org's code.
  A key opens what the keys below open, for its owner: 120 requests a minute for all of one person's keys together. Once the site is open, a script without a key has 60 a
  minute for each address; the pages are told apart by `Sec-Fetch-Site` and have only nginx's limit.
- **People made keys here until December 2026.** At its start the program sends their SHA-256s (`DATAMINE_ACCOUNT`) to MycoMap.org, until it takes them, and then checks them there and never here again. A key whose
  owner has no account there stays here and goes on working. The table `carried` holds the ones that were taken. A program from before this change ignores that table, so it would accept a key again that was revoked on MycoMap.org.
- **Background jobs make files** (`server/src/jobs.rs`): every sequence that fits some filters, or the matches of up to 2,000 sequences, with the studies to credit. One runs at a time, and it gives its turn
  back at every step, so people waiting for a search go first. It keeps the edition it started with. Someone can start 5 a day; results stay 30 days, up to 5 GB in all. A job that was running when the server
  stopped starts again once.
- **The filters of searches and jobs are in `server/src/edition/narrow.rs`.** A name that no sample has is refused, so a typing mistake never reads as "not found".
- **The API's addresses are described in `web/openapi.json`,** which a test compares with the program and the Downloads page. Addresses it leaves out are the pages' own.
- **Another server can read the API with a key,** set in `DATAMINE_API_KEYS` (`server/src/keys.rs`). It opens the data only: trees and MycoBLAST need a person.
- **No coordinates of specimens.** An edition holds their state or country, and a spot on the map rounded to about 10 km. The spot comes from the location their source shows the public, which is already obscured where the true one is private.
- **A view lives in its address, a pasted sequence never does.** Filters, places and a genus are kept there, so a view can be shared and reloaded. A search's address has a random ID instead, and its results are kept in the browser tab only, until it is cleared or the person signs out.
- **Every finished search is saved and has its own address,** `/search/<id>`, with a random ID of 96 bits. The same text in the same edition has one ID. How the page is set
  follows in the address, so changing it saves nothing. `server/src/searches.rs` keeps the pasted text with its names and the edition, in the file that `DATAMINE_SEARCHES` names. On `/embed/search` a search is saved only when someone asks for a link. A search whose link nobody copied or opened
  is deleted 90 days after it was last made; the others have no end date. To remove one, delete its row, and its rows in `version` (below).
- **A link keeps its results, as versions (Stephen, 2026-12-30).** Once a link is copied or first opened, the server searches by itself and keeps every result of the search, made as for a citation, as version 1: in the table
  `version` of `results-cited.sqlite`, so in the daily copies. From then on the link opens it without a search. "Search again" adds a version and changes none. An address without a version opens the first one with the same
  "Show matches" and the same likely errors and non-fungi, so what a link opens never changes; a later one has `version=` in its address. A search of the same edition with the same settings is not kept twice. The work is done one search at a time, on
  the turns of charts and trees, and goes on after the page is closed. A restart forgets what was waiting; the next person to open the link has it kept. Limits: the results of 300 sequences a day for one person and 50 versions of a search.
- **Who can open a link.** Making one and searching again need a sign-in. Kept results open for anyone with the link (Stephen, 2026-12-30), older links included (2026-12-31).
  If nobody has opened such a link before, its first reader has the results kept without a sign-in,
  once and as the page of whoever made the search asked for (`to_keep`); it counts as theirs. Readers can't add versions.
- **A result can be saved whole, to be cited.** MycoBLAST on mycomap.org keeps numbered versions of its results, and DataMine's part of one is a file that `server/src/edition/whole.rs` makes and
  `server/src/results.rs` keeps, in the file that `DATAMINE_RESULTS` names. [saved-results.md](saved-results.md) is the agreement with mycomap.org: ask that project before changing it. A saved result needs no edition, and `web/assets/saved.js`
  has to go on reading every `format` there ever was. When the search page asks the server something new, add the answer to the file and to `saved.js`, or it will be missing there. Saving
  one needs a sign-in; anyone who has its ID can open it, whatever `DATAMINE_ACCESS` says (Stephen, 2026-12-24). They are not in the daily copies, because they can be many gigabytes: mycomap.org keeps a copy of each.
- **A search can be cited (Stephen, 2026-12-28).** "Cite this result" on the search page saves the matches of one sequence as above, but for good: they go to a file of their own beside `DATAMINE_RESULTS`,
  `results-cited.sqlite`, which is in the daily copies, and `/cited/<id>` shows them to anyone without a sign-in. The name that was pasted is not part of it. A person can cite 50 a day, and there is room
  for 4 GB in all, together with the versions of links. To remove one, delete its row from `citation`.
- **What a page says about a MycoMap record is live.** Search results and sequence pages show the edition's copy at once, then `web/assets/live.js` asks `/api/v1/current`
  for the records they list, and corrects name, validation, flags and place. `server/src/current.rs` gets them from MycoMap.org's `/api/mycomap/sequences/batch`, 200 observations at a
  time, keeps them for a minute, and sends at most 400 requests in 15 minutes. Without an answer the copy stays and the page says so. Everything else
  comes from the edition and the changes in front of it, so it can be a minute or two behind; genus totals and downloads are the edition's own.
- **Studies has a file of its own for counting.** `pages/groups.json` says how many samples of each study share the same place, platform, region and terms, so that the page can count the samples that fit its filters. An edition made before 2026-12-23d or from 2026-12-26 to 28 has none, and the page then shows only each study's total.
- **A study's own controls are in `pages/controls.json`,** made by `edition/controls.py` from [`../controls`](../controls/README.md). Its counts are from the first 10,000 reads of each run, so never add them to the edition's own counts. It follows runs' own names where a record is mixed, so a study page can list more controls than the Studies filter, which counts whole samples. The weekly update keeps the file as it is.
- A sequence is titled by its ID. One base apart is another sequence. A sequence nobody else has found is "not yet replicated", never
  "false", and a missing match is not absence.

## The server

Ubuntu 24.04, 32 GB of memory, behind Cloudflare (proxied, SSL mode Full (strict)). nginx passes everything to the program on 127.0.0.1:5200.

### First setup

```bash
git clone https://github.com/BiodiverseLabs/mycomap-datamine.git && cd mycomap-datamine
sudo bash site/deploy/setup-box.sh
```

1. Put the Cloudflare origin certificate and its key in `/etc/ssl/datamine/origin.pem` and `/etc/ssl/datamine/origin.key`, then
   `sudo systemctl restart nginx`.
2. In `/etc/datamine/datamine.env`, set `DATAMINE_BRIDGE_PUBLIC_KEY`: the public key of MycoMap.org's sign-in bridge, with the quotes. The
   session secret is already made.
3. Add `https://datamine.mycomap.org` to `SIGNIN_BRIDGE_SITES` on MycoMap.org.
4. `sudo /usr/local/lib/datamine/deploy.sh <commit>`: compiles the program, about 5 minutes the first time.
5. `sudo /usr/local/lib/datamine/edition.sh install <address> <sha256>`: downloads, checks and switches on the edition. The site starts.

Open the server's ports 80 and 443 to [Cloudflare's addresses](https://www.cloudflare.com/ips/) only, and 22 for yourself.

To switch on MycoBLAST: make a key with `openssl rand -hex 32`, set it on MycoMap.org as `DATAMINE_API_KEY`, put the same key in
`/etc/datamine/datamine.env` as `DATAMINE_MYCOBLAST_KEY`, and `sudo systemctl restart datamine`. The same key
checks members' API keys. Whoever holds it can start MycoBLAST searches as any MycoMap member, so keep it on the two servers only.

FungAI on the home page needs no setting. To let FungAI read this API: make a key with `openssl rand -hex 32`. It goes on MycoMap.org as `DATAMINE_READ_KEY`, and only its hash goes
here, as `fungai:<hash>` in `DATAMINE_API_KEYS`, after a comma if there are others. Restart both.

To switch on trees: make a token at https://dikarya.us/user/tokens with `jobs:read` and `jobs:write`, put it in `/etc/datamine/datamine.env` as
`DATAMINE_DIKARYA_TOKEN`, and restart.

To have feedback emailed: make an app password for the mailbox that will send it (for Google, https://myaccount.google.com/apppasswords), put the mailbox's address and that password in
`/etc/datamine/datamine.env` as `DATAMINE_MAIL_USER` and `DATAMINE_MAIL_PASSWORD`, and restart. What was sent before then goes out too. Whoever holds the password can send and read that mailbox's mail,
so use a password made for DataMine alone, which can be taken back by itself. If a message can't be emailed, `journalctl -u datamine` says why.

To let another server read the API: make a key with `openssl rand -hex 32`, give it to them, put its SHA-256
(`printf %s KEY | sha256sum`) in `DATAMINE_API_KEYS` as `name:hash`, and restart. To take it back, remove the entry and restart.

To let MycoMap.org show the reports of its sequencing runs: make a key with `openssl rand -hex 32`. It goes on MycoMap.org as `DATAMINE_REPORTS_KEY`, and its SHA-256 here under the
same name. It opens `/api/v1/runs/` and nothing else. The reports are made with `DATAMINE_MYCOBLAST_KEY`. The names of other DNA in the wells, and cleaning all reads of a run,
need the references of [`../uploads`](../uploads/README.md) in `/srv/datamine/references`.
Only the runs in `DATAMINE_READ_RUNS` (their numbers on MycoMap.org or names, with commas) have their reads cleaned, or `all`. `Run171+` stands for Run171 and all later ones, also those still to come. One that fails goes behind the others and is left after 3 tries.
The runs in `DATAMINE_HOLD_RUNS`, written the same way, get no report for now. One that has a report keeps it, and only a change to the run on MycoMap.org makes it again.

### Afterwards

| To | Run |
| --- | --- |
| Deploy, or go back to an earlier commit | `sudo /usr/local/lib/datamine/deploy.sh <commit>` |
| See the editions, or go back to one | `edition.sh list`, `sudo /usr/local/lib/datamine/edition.sh use <name>` |
| Change scripts, units or nginx | `git pull` in the checkout, then `setup-box.sh` again |
| Refresh the catalog now | `sudo systemctl start datamine-refresh` |
| Renew the specimens now | `sudo systemctl start datamine-specimens` |
| Look for newer GenBank files now | `sudo systemctl start datamine-genbank` |
| Renew the references that name private pools now | `sudo systemctl start datamine-naming`, then look at `/srv/datamine/naming/problem.txt`, which is there only when it did not work |
| Go back to the references before | `sudo -u datamine-data ln -sfn <set> /srv/datamine/naming/current`. The next run makes a new set from today's data |
| Ask for changed specimens now | `sudo systemctl start datamine-changes` |
| Make the reports of sequencing runs now | `sudo systemctl start datamine-runs`, and `datamine-reads` to clean the reads of the next run |
| Ask Library about the papers now | `sudo systemctl start datamine-library` |
| Read the feedback on the server | `sudo /srv/datamine/python/bin/python -c "import sqlite3; print(*sqlite3.connect('/var/lib/datamine-feedback/feedback.sqlite').execute('select * from message'), sep='\n')"` |
| Copy the saved searches, cited results, keys and feedback now, or see the copies | `sudo systemctl start datamine-backup`, `sudo /usr/local/lib/datamine/backup.py list` |
| Put a copy back (`searches`, `cited`, `account`, `uploads` or `feedback`) | `sudo systemctl stop datamine`, `sudo /usr/local/lib/datamine/backup.py restore searches <date>`, `sudo systemctl start datamine` |
| Open the pages to everyone, with search and files behind sign-in | `DATAMINE_ACCESS=browse`, then `sudo systemctl restart datamine`. Back: `signin` |

A deploy or a new edition that does not start is taken back by itself. Going back to an older edition makes the daily refreshes fail with a
message, because the newer one is still there: remove that folder, or wait for the next catalog.

### Copies

Saved searches, cited results, keys, the lists of background jobs and of private eDNA pools, and feedback exist only on this server. (The pools' files are in storage of their own.) (Other saved results are not copied: see Rules.) They are copied once a day to `/var/lib/datamine-backups` and kept
14 days, which the search page tells people. An hour later they are also sent to a private bucket on Amazon S3, which keeps them as long, for the day the
server is lost. `offsite-setup.sh` makes the bucket and a key that can only add new files to it; how to run it is in its first lines. Try it with
`sudo systemctl start datamine-offsite`. Without `/etc/datamine/offsite.env` nothing is sent. To use such a copy, download it in the AWS console, put it in
`/var/lib/datamine-backups` and put it back as above. The settings in `/etc/datamine/datamine.env` are not copied. The data itself can be installed again from its edition.

The original files of MycoMap.org's sequencing runs go to private storage too, and stay there for good. `specimens/new_runs.py` leaves them in
`/srv/datamine/reports/originals` when it reads a run, if that folder is there, and `datamine-originals.timer` sends and deletes them (`originals.py`). To switch it on, put a key that can
only add files under one folder of a bucket in `/etc/datamine/originals.env`, and make the folder for `datamine-changes`, with mode 700. Its `.kept.json` lists the runs that were sent:
put those in that are stored already, or they are sent once more when they are read again.

### When something fails

The site is checked every 5 minutes, and the refresh, the request to Library and the daily copies report on themselves. A failure is in the login banner and in
`journalctl -t datamine-alert` until it passes. The server sends no mail about it. `[CONFIG-ALERT]` lines in `journalctl -u datamine` say which setting is
missing.

### The watch from outside

`watch/watch.yaml` is a small AWS function in another region than the server. Every 5 minutes it opens the health address, the home page, the list of studies
and one study's sequences, as a visitor would. It sends one email when three checks in a row have failed, so a restart sends nothing, and one when the site is
back. It also sends one when the edition's date is over 3 days old, which is how a daily update that keeps failing shows. If the watch itself stops,
CloudWatch sends an email. It can't try a search, which needs a sign-in. Its first lines say how to install, change and remove it. Before planned work longer than 10 minutes,
switch off its rule (`Every5Minutes`) in the EventBridge console, but for less than half an hour: longer, and the email that the watch has stopped goes out.
