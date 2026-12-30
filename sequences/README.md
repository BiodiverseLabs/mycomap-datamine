# How DataMine stores sequences

Format 1. `schema.sql` holds the exact tables. The Python files write the tables and define
what each column means.

## Layers

| Layer | Tables | Rule |
| --- | --- | --- |
| Reads | `reads`, `read_quality`, `pairs`, `run_reports` | Written once per run, never changed. Everything below can be rebuilt from here without downloading again, except some error scores where `read_quality` is not kept |
| Evidence | `placements`, `observations` | One set per run and flank list. Rebuilt when the boundary rules improve |
| Inferred | `consensus`, `consensus_reads`, `consensus_runs`, `consensus_support` | Nanopore only. Built from the evidence, never added to it. See Nanopore below |
| Shared | `occurrences`, `neighbours`, `likely_errors`, `sequence_study`, `sequences`, `partial_links`, `voucher_matches`, `flags`, `chimera_candidates`, `read_shapes`, `chimera_results`, `consensus_chimeras`, `consensus_chimera_results`, `effort` | Built from the evidence, one segment per study, then merged into dated releases |
| Context | catalog, `papers`, `study_papers`, `recovered_values`, `study_status` | The archive's value and each paper's value sit side by side |

## Rules

- A sequence is its exact bases, 5'->3', cut at the ITS boundaries. One base apart is two sequences.
- A full-length read gives an ITS1, an ITS2 and a whole-ITS observation, so its ITS2 meets short-read ITS2. Never add
  counts across regions.
- Complete or partial is a property of the observation, not of the sequence.
- A count is one read pair or one single read. When both reads of an unjoined pair cover a region, the pair counts once.
- Support is a set of separate counts (samples, studies, centers, primers, platforms), never one score. Full, partial and
  shared partial support stay apart, and unknown values are counted as unknown.
- Nothing is deleted. Flags mark suspected contaminants and controls.
- Chimeras are judged by DataMine's own method, in `../chimeras`, and not by an existing tool. Each row in
  `chimera_candidates`, `read_shapes` and `chimera_results` names its method and version, so it can be recomputed from the saved reads. A suspected chimera gets a flag beside its raw
  counts, which never change. A join inside 5.8S shows only in the whole read, because its
  ITS1 and its ITS2 are each real, so reads can be assessed as well as sequences.

## What a rebuild means

| Layer | New runs | Better method or bug fix | Withdrawn study |
| --- | --- | --- | --- |
| Reads | Added | Never rebuilt for a better method. A writer bug means fetching the affected runs again as a new version | Marked withdrawn in `run_status`, left out of the next release |
| Evidence | Added | Recomputed from saved reads, with no download. IDs change where a cut moves, and `recuts` links old to new | Left out |
| Consensus | Added | Recomputed from saved reads, with a new method version | Left out |
| Totals | One sealed segment per study, merged on a schedule | Recomputed from the evidence | That study's segment is dropped, and the sequences in it are summed again |
| Search blocks | Added | Recomputed from the totals | Recomputed for those sequences |
| Releases | A frozen, dated copy | Never edited. The previous one stays available | Stay as published |

Adding, replacing and dropping a study must give the same tables as building from nothing. `totals.py` does this, and
`tests/test_totals.py` checks it. On the pilot, dropping 8 of 202 studies and adding them back matched clean builds row for row.

## Boundaries

`flanks-*.tsv` lists the exact 16 bases seen beside each boundary, one-base variants of them, and anchors up to 40 bases
further inside the gene. The cut depends only on those nearby bases, which pyitsx does not guarantee. It also lists pieces from
inside SSU, 5.8S and LSU: an ITS piece that contains one is marked `missed`, so gene DNA is not stored as ITS. pyitsx is used to
extend the list, not to cut:

A read that holds the same boundary twice, more than 50 bases apart, or boundaries on both strands, is two ITS copies joined
together. It is marked `joined`, no ITS is cut from it, and it is not sent to pyitsx. The `rules` label is the flank list plus
the version of this code, such as `flanks-2026-12-22+2`. Files labelled without a version predate the joined check.

1. `derive.py` places what it can and writes the repeated reads it could not finish to `RUN.todo.fa`.
2. Run pyitsx on those and on a sample of the `deferred` reads, then `learn_flanks.py --extend` to add what the list lacks.
3. Rerun `derive.py`. Reads seen once that still cannot be placed are `deferred` and cost nothing until something matches them.

`flanks-2026-12-23.tsv` holds every row of `flanks-2026-12-22.tsv` plus 989 flanks with a date in the `added`
column, learned from pyitsx's results on 532,359 pilot reads (`learn_flanks.py --extend`). Those are tried only on reads the older rows
left `unplaced` or `incomplete`, and only fill in missing boundaries, so no cut moves and no count falls. They matter most for long
reads, whose end of 5.8S was often unknown to the list and which are nearly all seen once, so they were never sent to pyitsx. In
ERR16773363 (Nanopore) and ERR16773459 (PacBio), which the list never saw, complete ITS2 counts rose from 14,976 to 24,385 and from
42,206 to 61,898. Many added flanks come from plants and other
non-fungi. In studies left out while learning, 99.5% of the filled-in cuts were within 6 bases of pyitsx's, but only 13% on the same
base, so treat the exact base as less certain than for the older rows. pyitsx often cuts these lineages in more than one place; the
list always uses one. To bring a run made with the older list up to date, rerun `derive.py`. Nothing is downloaded again.

`recut.py` cuts stored observations again with a longer list, without the reads.

`flanks-2026-12-26.tsv` holds every row of that list plus 3,208 flanks that `learn_records.py` learned from GenBank's plants, animals, algae and other
non-fungi. Most plants had no 5.8S end in the older list, so their ITS2 was never cut. `../uploads` uses it, and so do editions of the
site built since 2026-12-26, from stored reads that `recut.py` cut again. A boundary is learned from a group only when at least 20 test records, and 90% of those that got
an answer, are cut at the same base as by the older list. In plants that was 98 to 99%. The weakest ones used are the 5.8S ends of red algae and animals, at 93 and 94%. The new date
ends in `+`, which lets its flanks shorten a piece whose read ended before a boundary was found. Cuts made by older rows never move.

`flanks-2026-12-30.tsv` is the list to use now. It adds the end of 5.8S and the start of LSU in *Cantharellus*, which no older row came near, from MycoMap's specimen
sequences: before, 1,667 of 3,272 *Cantharellus* sequences gave neither ITS1 nor ITS2. The 854 that still don't are of other genes. Rule set 3 of `boundaries.py`, of the same day, helps two more genera.
The 5.8S of *Craterellus* and *Cantharellus* has a piece more and is 199 to 208 bases long, so 230 are allowed now instead of 185. And in *Leotia*, ITS1 can end as 5.8S does, which looked like
two joined copies. Checked on all of MycoMap's 487,000 public sequences: about 4,500 more whole pieces, nearly all of these three genera, and none of the 850,000 there were has changed.

`flanks-2026-12-27.tsv` adds 40 starts of 5.8S, for reads that end at a primer inside 5.8S. Without its own start in the list, such a
read was cut only if the anchor 36 bases inside the gene was known, and that anchor lies on the ITS2 primer. In a primer that is a mix, as ITS2ngs, the same DNA
was then cut or missed depending on which copy of the primer it got. The alga *Poteriospumella* (`ACAGTTTCAGCAACGA`) lost most of its reads that way in one pool. The
other starts came from the stored reads of the Americas: seen beside something that looks like 5.8S in 10 or more studies, and in sequences
with 10 or more copies in a run in 2 or more of them. Five were in the list since 2026-12-23, whose date has no `+`, so reads that ended inside 5.8S never got them. The commonest start of
plants was one. In 216,992 stored
reads that they complete, 87% of the cuts fall on the base where the anchor would put them, and 98% within one: a base lost or gained between the two moves the anchor's cut, not theirs. No row was added for the unlisted versions of the primer mix: a primer writes its own bases into
whatever it copies, so they say nothing about the read. Of the stored reads that hold one, 84% have no 5.8S before it. Stored reads have to be cut again with `recut.py` before an edition is built with this list.

`flanks-2026-12-22.tsv` was learned from 49 runs outside the pilot set and 2,997 MycoMap specimen sequences. It agrees with
pyitsx because it learned from it, so it was also checked against barrnap's rRNA models, which it never saw. In the pilot, up to
20 repeated and 20 one-time reads per study: the cut was in the model's usual place in 99.8% (SSU end), 97.7% (5.8S start),
92.3% (5.8S end) and 95.8% (LSU start) of repeated reads, and 97.7, 97.6, 85.7 and 92.8% of one-time reads. Many of the other
5.8S ends are whole lineages always cut in one other place, which keeps their IDs stable. No person has checked the cuts yet.

### Runs whose conserved ends were trimmed off

Some depositors trim the primers, or all of the genes, before depositing. No flank is left, so the list cuts almost none of those reads.
For such runs only, add `--ends ends-2026-12-23.tsv` (`ends.py`). It lists the first and last 16 bases of the ITS1 and ITS2
sequences seen complete in 2 or more pilot runs. In one run every boundary sits the same number of bases from the end of the read, usually
0, 1, 3 or 5. That number is learned from the run, and a read is cut there only if it has a known end at exactly that place. Reads that stop
short stay partial. These placements have method `ends`, and `rules` names both lists.

Tested by learning from four fifths of the pilot studies, stripping the genes from 90 sets of reads of the other 44 studies, and cutting them blind.
The distance was right in 149 cases and not found in 25. In 6 it pointed 15 bases in, and in the two of those runs that were
looked at, those 15 bases were 5.8S that the flank list had missed. Of the copies that truly held a whole region,
58% were cut whole, 21% were cut on one side only, and 21% were not cut. None was cut in the wrong place.

It finds only sequences whose ends are already known. With the genes gone nothing else shows that a read is ITS, so new
lineages are undercounted in these runs, and a low count there means less than elsewhere. A longer list finds more:
`python ends.py learn 'observations/*.parquet'`. With all 975,906 ends of the same four fifths, seen in any run, 69% were cut whole and
12% not at all, still with fewer than 1 in 10,000 in the wrong place. For North America's
runs use a list made from all of its complete sequences, keeping ends that 2 or more different unflagged sequences share (1,764,761 ends, too
large for this repository). In 65 studies from elsewhere in the world that it never saw, 87% of whole copies were cut whole, 8% on one side
and 5% not at all; 0.003% were taken for the other region. With no minimum, 90% were cut whole, but 0.07% wrongly, and about twice as many reads that stop short were
taken for complete, because they end where some false end is listed. With the minimum that still happens to about 1 in 80 such reads (without ERP152493, whose reads do run past the boundary).
The list can be a `.tsv`, `.tsv.gz` or `.parquet` file of boundary, bases and the number of
different sequences with that end. The 20,000 commonest ends show where a run's boundaries are, and all of them are used to cut. Runs with too few reads to agree on a distance are left as they were.

## Nanopore

A whole Nanopore read is nearly always unique, but in runs under about 2% read error the cut ITS1 and ITS2 pieces do repeat exactly
and count like any other. `consensus.py` adds what exact matching misses, mostly whole ITS, by grouping similar reads of one run. The
two stand side by side because each finds sequences the other loses: a consensus can merge versions one base apart, and exact repeats
need clean reads.

- **Which reads:** complete pieces under 3% expected errors, 20,000 at most per region, drawn at random. A run whose typical piece is
  over 2% is `experimental` and left out of `consensus_support`. Over 4%, or without real quality scores, nothing is attempted.
- **Strong or weak:** strong if a read of the run carries the sequence exactly (`exact_copies`), or for a whole ITS from 10 or more
  reads. Weak ones are kept and marked.
- **`absorbed`** lists repeated exact sequences within two edits that have no consensus of their own. They may be real versions.
- **`consensus_support`** counts samples and studies apart from the exact ones. Most of those studies also hold the sequence exactly,
  so never add the two.
- **Repeated errors:** a machine can misread the same bases the same way in many runs. `neighbours.py` flags a sequence when every
  Nanopore run that has it holds a sequence one base away at least 3 times commoner, and no other platform or specimen has it. The
  flag means caution, not error, and no count changes. Do not present a flagged sequence as replicated between studies.

Checked 2026-12-23. Not being in the other platform's reads is no proof of an error, since different molecules were read.

- Two soils and a mock community also read by PacBio (ERP189832, typical error 1.3-1.9%): strong consensus sequences were in the PacBio
  reads base for base in 1,066 of 1,147 (ITS1), 927 of 1,007 (ITS2) and 884 of 965 (whole ITS). Weak ones: 164 of 255, 110 of 227 and
  415 of 621. Cut with `flanks-2026-12-23.tsv`. The two points below used the list before it.
- Runs over 4% error, forced through against Illumina ITS2 of the same samples. Soil from another lab (SRP711601, two runs): 209 of 354
  strong ones matched, and 77 of 90 when only reads under 1% error were used. A run at 5% (ERP164252): 17 of 55. So the limit
  stays, and a stricter read limit may rescue some of these runs later.
- Flag, in the two soils: of ITS1 and ITS2 sequences with 2+ copies, about half of the flagged ones were in PacBio reads of that study, against
  83% of the others. Of 1,197 ITS1 and ITS2 sequences in two or more of seven Nanopore studies, 483 were flagged.
- Time: 2 to 6 minutes on one core per run of up to 60,000 reads.

## Other genes: 18S and 28S

These genes have no natural start and end, and studies read different parts. So `windows.py` cuts fixed windows between conserved places,
clear of the common primer sites. Each window is a region of its own. **Never add windows together, or to ITS.** Reads are saved with
`write_run.py` as for ITS, then cut with `derive.py --flanks windows-2026-12-23b.tsv`, which can be repeated with better windows later.

| Region | Place on the yeast gene (from 0) | |
|---|---|---|
| `18S_V2` | 104-360 | |
| `18S_V4` | 642-789 | |
| `18S_V5` | 860-1082 | The part most used for arbuscular mycorrhizal fungi |
| `18S_V5S` | 1000-1082 | The end of V5, for studies whose reads start too late for all of it. A read with V5 has this too |
| `18S_V7V8` | 1336-1626 | |
| `18S_V9` | 1667-1769 | |
| `28S_D1` | 110-298 | |
| `28S_D2` | 423-635 | |
| `28S_AGF` | inside D2 | Anaerobic gut fungi, read with primers of their own that lie inside D2 |

- **Uncut reads** stay in `placements` as `unplaced`, `conflict` or `joined`. Count them, because a run of them can mean another window
  is needed. SRR1868522, for one, reads 28S 638-975, which has none. Many are bacteria or primer dimers.
- **Partial is common in V4** where a study's primer ends at its first base (ERP185190) or the two reads of a pair do not meet (SRP750490).
- **The list** was learned by `learn_windows.py` from NCBI reference sequences (`loci/references.py`), and from reads of the test runs for groups
  the references lack, such as arbuscular mycorrhizal fungi. It is not limited to fungi. Use `windows-2026-12-23b.tsv`. The first list,
  `windows-2026-12-23.tsv`, lacks V2 and V5, ends V7-V8 at 1636, inside a common primer, and learned some ends of V9 from stray DNA. Its
  cuts do not mix with the new ones: V7-V8 differs in every read, and V9 in about 3%. Cut those runs again.
- **Tried on 73 runs** (2026-12-23). In 5 studies the list never saw, 92 to 98% of reads in four hold the whole of V5, and 99% in one the whole of V7-V8.
  In two that start later, 80 and 100% hold V5S. On the first 44 runs, the same bases were cut in two places in at most 0.5% of
  reads, except the start of V4 (1.1%) and the end of V2 (1.3%), nearly all in one Nanopore run. No person has checked these cuts, and the
  `likely_errors` rule is untested on these genes.

- **Which are fungal** is worked out by `fungal_marks.py`, because the primers copy animals, plants and protists too. It compares each sequence with the
  same window of named fungi and of other named eukaryotes, and marks it fungal, not fungal or unclear. The mark is a prediction and changes no count.
  With a fifth of the genera hidden, at most 0.2% got the wrong mark in any window, and 93 to 99% of the fungi were marked fungal. Hiding whole groups, 90 to 99%.
  Only sequences cut at both ends get a mark. References filed under the wrong organism are left out first: there were fungi filed as the shrimp they came from.

## The second count

Machine errors one base from a common sequence recur in many studies, so they look replicated. `likely_errors.py` lists every complete
ITS1 or ITS2 sequence that has another one base away (changed, missing or extra) with at least 200 times its copies, both summed over all
ordinary samples. Show two counts side by side: the raw one, and one without the sequences in `likely_errors`. The project's owner chose this
on 2026-12-23. Nothing is removed or hidden by default, because some flagged sequences are real close relatives.

- **Why all studies together:** judged run by run, a single stray copy passes wherever the common sequence is itself thin. So runs that
  hold only the common sequence count too.
- **Make it again whenever the totals change.** A new study can flag or clear a sequence anywhere.
- **What it misses:** errors of two or more bases, sequences jumping between samples, chimeras, and sequences with an `N`.
- **Checked on the first tenth of North America** (2026-12-23, with the pilot's runs, 310,522 common sequences): 33,011,157 sequences flagged.
  Of 4,604,184 ITS1 and 2,580,994 ITS2 sequences in two or more studies, 1,029,056 and 701,837 are not flagged. For 170,682 sequences,
  the flags and totals were compared with a separate calculation: all agreed except 15, and the eight opened all had an `N`.
- **What the rule costs:** of sequences in two or more studies, 1.6% of known one-base errors and 90.7% of specimen matches stay unflagged.
- **Time and size:** 17 minutes on 16 cores and 32 GB of memory (AWS c7g.4xlarge), 6.6 GB of memory at most, 3 GB of working files and a
  1.1 GB result, for 22 GB of observations. The slowest step, spelling out every one-base change, has since been shared between processes
  (`--jobs`, one per core unless you say otherwise, each using up to 1 GB beside `--memory`). It gave the same 490,951 flags on the pilot's runs.

## Run it

Python 3.11+, `duckdb` and `numpy`. Join pairs first with `vsearch --fastq_mergepairs`, keeping both unjoined files.

`write_run.py` and `derive.py` work in parts, so a run may be larger than memory. For large runs give both `--jobs`, the processes to
use, and `--memory` for DuckDB, such as 20GB. The files are the same whatever you give. `write_run.py` needs up to about 1 GB more per process and
temporary disk about the size of the FASTQ files.

```bash
python write_run.py RUN out --joined m.fastq --r1 n1.fastq --r2 n2.fastq
python derive.py RUN out --flanks flanks-2026-12-23.tsv
python consensus.py run RUN out --flanks flanks-2026-12-23.tsv      # Nanopore runs; also needs ../chimeras/requirements.txt
python neighbours.py run out/RUN.observations.parquet out/RUN.neighbours.parquet
python match_partials.py links.parquet --observations 'out/*.observations.parquet' --runs runs.csv --release test
python totals.py segments shared --observations 'out/*.observations.parquet' --runs runs.csv && python totals.py build shared sequences.parquet
python consensus.py support support.parquet --consensus 'out/*.consensus.parquet' --observations 'out/*.observations.parquet' --runs runs.csv
python neighbours.py flag flags.parquet --observations 'out/*.observations.parquet' --neighbours 'out/*.neighbours.parquet' --runs runs.csv --release test
python likely_errors.py likely_errors.parquet --observations 'packed/*.parquet' --runs runs.csv --release test --work /big/disk --memory 24GB
python closest_names.py counted likely_errors.parquet references ../search/target/release/closest names      # the Places page's species
python derive.py RUN out --flanks flanks-2026-12-23.tsv --ends ends-2026-12-23.tsv      # runs whose conserved ends were trimmed off
python derive.py RUN out --flanks windows-2026-12-23b.tsv --out windows      # 18S and 28S runs
python -m pytest tests
```

## Closest names

`closest_names.py` gives sequences in two or more samples the name of their closest reference, if they are 99.2% or more alike by adjusted identity, and
counts the names by state and province. The project's owner chose the limit, the order of the references (MycoMap's specimens, GenBank's types, UNITE) and
that only names to species and provisional names count, on 2026-12-24. This is an early stand-in for names from a tree.

- **Plants and animals:** a reference with fungi only gives plant DNA the name of the nearest fungus. A named sequence as close to something that is no
  fungus loses its name.
- **Looking distance:** `closest` looks 4% away by plain count, and the website 10%. On 4,000 test sequences it found 2,915 of the 2,922 names.
- **References:** made from MycoMap's downloads, GenBank's types and UNITE 2024, without the records whose name fits another order than their closest
  relatives. They are not in this repository.

## Room for other data types

18S and 28S can be cut (see above). Planned for the future, not built: the remaining marker genes, shotgun metagenomes, whole genomes, MycoMap Vision embeddings, human
observations and fungal specimens. Each would be a separate layer, joined through a shared sample or specimen. The per-run files need no change: sequence IDs depend only on the bases, and `region` can take new names.
Three things are missing from the shared tables, to be added with the first new layer:

- A table of samples and specimens that links BioSample and MycoMap IDs for the same physical thing. `effort.sample` and
  `voucher_matches.mm_id` have no common parent today.
- The kind of evidence in `sequence_study`: ITS survey, shotgun, specimen or genome. Never sum across kinds.
- A register of layers with source, method, version, and measured or inferred. `releases` would list the version of each.

## Keep in mind

- Some runs pool many samples (about 6 of the pilot's 318, mostly 454 and Ion Torrent). They count as one sample, which can
  only undercount. Reads are saved untrimmed, so their barcodes are kept and the runs can be split later from saved reads. Mark
  them in `flags`. A place or habitat for such a run may be wrong for some of its reads.
- Reads that jump between samples on one sequencer lane carry no error, so no comparison of neighbours finds them. The lane is
  saved only when the archive kept read names.
- Leave known faulty specimen sequences out of voucher matching. A first list of 1,558, mostly joined or chimeric, is kept
  outside this repository with the voucher export; 150 of them are in its `pilot_core` set.
- A catalog date on the first of a month may mean only that month, or that year. Take dates and their precision from `sample_terms`.
- Count real samples, not BioSamples. In 161 of 2,286 ready studies all samples were filed under one or a few BioSamples. `run_list.py`
  makes the `runs.csv` that the counting code reads, using the catalog's `sample_units`. It also leaves out runs that repeat
  another run's data. Some studies were deposited again under another number, so "found in 2 studies" means 2 values of
  `study_group`, never of `study`. A real sample found from library names is a best estimate; for a strict choice keep `sample_from`
  'record' and 'registered again', where one sample can span several BioSamples.
  Place and habitat are still looked up by BioSample, so in those studies they may be wrong for some samples.
- A run's control role comes from `run_roles`, else from `sample_role` in `sample_terms`. Where that says `mixed` and the run is
  not listed, the role is unknown. Never use the BioSample's role alone, because some hold samples and controls together.
- Never let DuckDB's `hash()` stand for a sequence. It gives the same number to many pairs of similar sequences: 8,659,429 distinct
  sequences of the pilot became 8,652,441. `md5_number_lower()` had no clash there, and IDs use SHA-256.
- Parquet has no 128-bit integer. DuckDB writes `HUGEINT` as `DOUBLE` and silently loses digits, so keys are `UUID`.
- Some archive runs hold many samples pooled together but are listed as one. `find_pooled.py` finds them from the barcodes left
  in the saved reads. It found 6 of the 318 pilot runs, all from studies with one to three runs. Until a barcode list names the
  samples, count such a run as one sample. Splitting one never adds a study.
- Near-match search and its index live in `../search`. `wake.py` finds stored reads that hold a newly repeated sequence whole. It
  reports them, but does not yet turn them into observations.
- Some gene pieces in the flank list contain an `N`. Match them as written. Skipping them leaves gene DNA in the ITS of a few reads.
- One file per run is for processing. Pack finished runs into files of about 50 million rows before querying them.
- `read_quality` is kept for good for every Nanopore run, everywhere, because the score at the base where two sequences differ helps
  tell a real version from an error, and averages lose it. For other platforms, North America's goes to archive storage until the
  error and chimera methods settle and is then deleted, and the rest of the world's is used while a run is processed and not kept.
  `ee_mean` and `ee_min` always stay. Without `read_quality`, sequences and counts can still be recut from the saved reads, and
  `derive.py` keeps the scores of pieces that did not change. New pieces, stored reads woken later included, have only the whole
  read's score.
- 7-level quality rebuilds a region's mean expected errors to within the rounding. It cannot rebuild the best copy's.
