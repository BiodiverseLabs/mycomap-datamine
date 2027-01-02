MycoMap DataMine, full download files. Edition {EDITION}
=========================================================

Every ITS1, ITS2 and whole ITS sequence read in the public fungal DNA samples that DataMine covers, and how many reads of it each sequencing run has.
License: CC BY 4.0 (LICENSE.md). Please credit MycoMap DataMine and the studies that made the reads (catalog/studies.csv, catalog/papers.bib).
This is a beta without a DOI. Please don't cite it yet.

WHICH FILE DO I NEED?
fasta/        Every repeated sequence with its counts in the header. For a BLAST or VSEARCH database: start here.
repeated/     The same sequences as tables: whole, and found in two or more samples.
counts/       How many reads of each repeated sequence each run has. For community tables.
catalog/      Runs, samples (place, habitat, host, date), studies and their papers.
one-sample/   Whole sequences found in one sample only. Most are a single read, and most of those are likely errors: not yet replicated.
partial/      Sequences of reads that end before the region does.
controls/     What negative controls, mock communities and runs of unknown role hold. Not counted in any other file, apart from the two columns about controls.

WHAT IS IN THEM
kind        region       sequences             reads
{COUNTS}

Every read of an ordinary sample is in exactly one of repeated, one-sample and partial, for each region it covers.
region is the folder. ITS is ITS1, 5.8S and ITS2 read in one piece: the same reads are also in ITS1 and ITS2, so never add regions together.
The tables are split by the first one or two characters of the SHA-256 of the bases, which are also those after DM in an ID.
DMa11a9e76e9fd is in repeated/ITS1/a.parquet or repeated/ITS2/a.parquet. Within a file, rows are sorted by sequence.

COLUMNS
dm                  DataMine's ID: DM and the first 12 characters of the SHA-256 of the bases in upper case. Its page: https://datamine.mycomap.org/sequences/DM...
                    Whole ITS and sequences of a single read have no page. For one-sample and partial, work it out from the bases.
seq_no, run_no      Numbers that join repeated to counts, and every table to catalog/runs. They hold for this edition only: keep the dm and the run.
sequence            The exact bases, cut at the ends of the region. One base apart is two sequences. Nothing is grouped.
reads               Read pairs or single reads, in ordinary samples.
samples, studies    How many have it. Studies that deposited the same data count as one, and NEON counts once for each site.
negative_controls, mock_communities   Control runs that have it. Not in the counts above.
likely_error        True if a sequence one base away has at least 200 times its reads over all samples. Likely a machine error, not surely. Empty for whole ITS.
ends                whole, left open, right open, both open, or either open: cut at one end in some reads and at the other in others. An open end is where the read stopped.
role                sample, negative, mock or unknown.
sample              What the submitter sampled: its BioSample, or its run where several samples share a BioSample.
counted_with        The name under which several studies count as one.
reads_its1, whole_reads_its1 ...   Reads of the run that cover the region, and those of sequences cut at both ends. What the run could have shown.
material_basis, habitat_basis      Where the word comes from: the sample's own record, or its study.
repeated_its1 ...   Repeated sequences that the study holds.
probable_papers     Papers matched with less certainty. They are not in papers.bib.

BEFORE YOU USE THEM
- Repeated does not mean real. Errors and chimeras recur too. Look at studies, likely_error and the controls.
- Not found does not mean absent. Most places are barely sampled, and primers miss some fungi.
- Not everything is a fungus: the primers also copy plants, algae and animals. Nothing was taken out.
- No person has checked the places where the sequences are cut. In tests against rRNA models, 92 to 99.8% of the cuts in repeated reads were in the usual place.
- The sequences of MycoMap's specimens and of GenBank are not in these files. They have their own, with the same DM numbers, at https://datamine.mycomap.org/downloads
- 18S and 28S are not in these files.

EXAMPLES (DuckDB reads the files in place, and only the parts it needs)
Repeated ITS2 sequences in Michigan, found in two or more studies anywhere:
  select s.dm, s.studies, sum(c.reads) as reads_in_michigan
  from 'repeated/ITS2/*.parquet' s join 'counts/ITS2/*.parquet' c using (seq_no)
  join 'catalog/runs.parquet' r using (run_no) join 'catalog/samples.parquet' p using (sample)
  where s.studies > 1 and p.state = 'Michigan' group by all order by 3 desc;
One sequence by its ID:
  select * from 'repeated/ITS2/a.parquet' where dm = 'DMa11a9e76e9fd';

SHA256SUMS has the checksum of every file (sha256sum -c SHA256SUMS), and manifest.json their sizes and rows.
