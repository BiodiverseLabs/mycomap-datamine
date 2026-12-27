# What the raw reads of a specimen hold

A specimen's consensus sequence is built from many reads, so it hides variants, and a well can hold other organisms too. `wells.py` cleans the raw
Nanopore reads of one sequencing run, one specimen at a time, in the way [`../uploads`](../uploads/README.md) cleans an eDNA pool, and says for each
whole ITS1 and ITS2 whose it is and how good the evidence is. Its first lines have the rules, the steps and the files.

- The reads are evidence for a specimen. They make no MycoMap record, and never change a specimen's name, its validated sequence or its MM numbers.
- Nothing is dropped. Likely errors, and sequences read only once or twice, are kept with their mark and stay out of the counts.
- The reads and the consensus of one specimen are one specimen, never two finds. `in_consensus` says which sequences the consensus already had.
- Saved files hold only the reads grouped into one sequence, often 100 at most, so read counts from them are not shares of the specimen.
- A read of another well can end up in this one. `stray_of` marks what is exactly another specimen's validated sequence. It is marked, not removed.
- An ITS1 and an ITS2 are linked only when one read holds both. Two strands can still join during PCR, so a link with few reads is weak.
- A run whose reads have more than 4% expected errors is not cleaned (`its1_status` and `its2_status` in `wells.parquet`).

Run the tests with `python3 -m pytest specimens/tests`. The packages are those of [`../chimeras/requirements.txt`](../chimeras/requirements.txt).
