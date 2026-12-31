# What the raw reads of a specimen hold

A specimen's consensus sequence is built from many reads, so it hides variants, and a well can hold other organisms too. `wells.py` cleans the raw
Nanopore reads of one sequencing run, one specimen at a time, in the way [`../uploads`](../uploads/README.md) cleans an eDNA pool, and says for each
whole ITS1 and ITS2 whose it is and how good the evidence is. Its first lines have the rules, the steps and the files.

- The reads are evidence for a specimen. They make no MycoMap record, and never change a specimen's name, its validated sequence or its MM numbers.
- Nothing is dropped. Likely errors, and sequences read only once or twice, are kept with their mark and stay out of the counts.
- The reads and the consensus of one specimen are one specimen, never two finds. `in_consensus` says which sequences the consensus already had.
- Saved files hold only the reads grouped into one sequence, often 100 at most, so read counts from them are not shares of the specimen.
- A read of another well can end up in this one. `stray_of` marks what is exactly the main sequence of another specimen's well. If it is validated there, and
  that well shares the plate or the place on another plate, it is `carryover`: kept in the run's files, and not listed as found with the specimen. In Run167, 81% of such
  matches shared one or the other, against 12% by chance. `in_wells` and `in_controls` count the other wells and the empty or control wells that have a
  sequence, which is how a contaminant looks. DNA in many wells that carryover can't explain stays listed.
- Some plates have barcodes that are much alike, so that a few reads of a well go to the same place on another plate. Other DNA that is at least 10 times as common in the well
  there is `carryover` too, whether that well is validated or not. In 20 runs this held for 779 more finds, and for about 18 by chance (2026-12-31). A specimen's own variants
  showed no such leak, so they stay.
- An ITS1 and an ITS2 are linked only when one read holds both. Two strands can still join during PCR, so a link with few reads is weak.
- A run whose reads have more than 4% expected errors is not cleaned (`its1_status` and `its2_status` in `wells.parquet`).

`same_sort.py` says whether a run's original files are of the sort that its sequences were made from: some runs were sorted into wells more than once. It draws a few wells of
each plate and looks for the reads behind the saved sequence in the well's original file. Run it before a new run's reads count for anything.

`store.py` keeps the reads of a run for good, in the same tables as every other run of DataMine (`../sequences/schema.sql`): each untrimmed read, its quality at each base,
and where its ITS1, 5.8S and ITS2 begin and end, with the plate, place and specimen of each well and the checksum of its original file. A run counts as stored only once every
read was compared with the original files. The stored reads are private, and `store.py drop` takes one well out again.

The sort can put one read into two wells, if their plate barcodes are much alike. On 2026-12-29 we counted that in 21 runs: plates 6 and 11 shared 1,300 to 11,900 reads
a run in 16 of them, and plates 4 and 10 up to 9,300 in nine, at the same place. We compared a sample of them with the other reads of both wells: of those that were clearly nearer to one,
7,498 of 7,528 were plate 4's and 23,121 of 23,206 plate 11's. So `new_runs.py` reads them on plates 4 and 11 only. Any other read that lies in two wells is read in none. The stored
runs (`store.py`) keep every read in both wells, as the sort left them.

Two more programs are for the old runs, whose wells were sorted into one FASTQ file each. `sorted_wells.py` makes the run's list of wells from those files, with the
specimens as MycoMap.org has them today. `counts.py` counts what a run adds, and how much of it comes back when a specimen was sequenced again.

Run the tests with `python3 -m pytest specimens/tests`. The packages are those of [`../chimeras/requirements.txt`](../chimeras/requirements.txt).
