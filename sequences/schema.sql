-- DataMine sequence tables, format 1. Run with DuckDB: every table is stored as Parquet.
-- Read README.md first: it explains why the tables are split this way.

create type read_kind    as enum ('joined', 'single', 'r1', 'r2');
create type region       as enum ('ITS1', 'ITS2', 'ITS',           -- ITS = ITS1, 5.8S and ITS2 together
  '18S_V4', '18S_V7V8', '18S_V9', '28S_D1', '28S_D2', '28S_AGF', '18S_V2', '18S_V5', '18S_V5S');  -- windows of other genes, see windows.py. Never added together or to ITS
create type edge         as enum ('closed', 'open', 'missed');
  -- closed: the boundary was found. open: the read ends first. missed: a boundary further out was found,
  -- so this one must be in the read but was not recognised.

------------------------------------------------------------------ 1. Written once per run. A bug fix writes a new version
create table reads (            -- one row per distinct untrimmed read in a run
  run          varchar not null,
  read_no      integer not null,      -- 1..n inside the run, by kind, then copies, then sequence
  kind         read_kind not null,
  sequence     varchar not null,      -- upper case; the smaller of the read and its reverse complement
  copies       integer not null,
  copies_reversed integer not null,   -- copies that were reverse complemented to get here
  ee_mean      float,                 -- expected errors over the whole read, mean of the copies
  ee_min       float,                 -- and the best copy. Both null if the archive holds no real qualities
  primary key (run, read_no));

create table read_quality (     -- same order as reads. Nanopore runs: kept for good, everywhere. Other platforms: North America's go to archive
                                -- storage until the error and chimera methods settle, then are deleted; elsewhere they are not kept
  run varchar not null, read_no integer not null,
  quality7 varchar not null);         -- per base '0'..'6' = mean quality 0-5, 6-11, 12-17, 18-23, 24-29, 30-35, 36+

create table pairs (            -- which two reads of an unjoined pair occurred together
  run varchar not null, r1_no integer not null, r2_no integer not null, copies integer not null);

create table run_reports (      -- one row per run, written LAST: its presence means the run is complete
  run varchar primary key, study varchar, format integer not null, pipeline varchar not null, tools varchar not null,
  sra_bytes bigint, sra_md5 varchar, finished_at timestamp,
  control_role varchar,               -- sample, mock, negative, unknown
  pairs_in bigint, singles_in bigint, joined bigint, unjoined bigint, distinct_reads bigint, seen_once bigint,
  quality_kind varchar,               -- full, binned, constant, none
  length_quantiles integer[],         -- 0, 5, 25, 50, 75, 95, 100% of joined and single reads
  unjoined_length_quantiles integer[],
  flowcells varchar[],                -- instrument:flowcell:lane when the archive kept read names, else empty
  first_bases varchar[],              -- commonest first 20 bases of forward reads, to infer primers
  notes varchar);

------------------------------------------------------------------ 2. Derived from 1; replaced when the boundary rules improve
create table placements (       -- one row per read
  run varchar not null, read_no integer not null, rules varchar not null,
  status       varchar not null,      -- placed, incomplete, unplaced, deferred, conflict, joined
                                      -- joined: two ITS copies in one read, end to end or on opposite strands. No ITS is cut from it
  method       varchar,               -- flanks, flanks+pyitsx, or ends (known sequence ends, in runs whose conserved ends were trimmed off)
  reversed     boolean,               -- true if cuts refer to the reverse complement of reads.sequence
  ssu_end integer, s58_start integer, s58_end integer, lsu_start integer);  -- 0-based cuts, null if not found
                                      -- 18S and 28S runs: placed, unplaced (no window in the read), conflict or joined, and the cuts are in window_cuts

create table window_cuts (      -- 18S and 28S runs only: one row per read and window
  run varchar not null, read_no integer not null, rules varchar not null, region region not null,
  cut_start integer, cut_end integer);  -- 0-based, on the read turned as in placements. Null where the read ends first

create table observations (     -- the evidence: one row per run, region, trimmed sequence and pair of edges
  run varchar not null, rules varchar not null, region region not null,
  sequence     varchar not null,      -- oriented 5'->3', cut at the boundaries
  left_edge edge not null, right_edge edge not null,
  copies       integer not null,      -- read pairs or single reads
  copies_mate  integer not null,      -- of those, already counted through the other read of the same pair
  ee_mean float, ee_min float);       -- over the region only. ee_min is a lower bound when a read has many copies

-- Nanopore only, from consensus.py. A consensus is an inference from many similar reads of one run, so it never enters observations,
-- occurrences or any count of exact copies. Recomputed from the saved reads; several methods can stand side by side.
create table consensus (        -- one row per consensus sequence built inside one run
  run varchar not null, region region not null, sequence_key uuid not null, sequence varchar not null,
  reads_used   integer not null,      -- reads nearest to it, never shown as copies. A chimeric read can be among them
  exact_copies integer not null,      -- reads of the run that carry it base for base, already counted in observations
  strength     varchar not null,      -- strong: exact_copies > 0, or a whole ITS from 10+ reads. weak: the rest
  read_error   float not null,        -- median expected errors per base of the reads used
  differs_median float not null, differs_90 float not null,     -- edits per base between those reads and the consensus
  absorbed uuid[] not null,           -- exact sequences with 3+ copies within two edits that have no consensus: perhaps real versions
  method varchar not null, method_version varchar not null, rules varchar not null);
create table consensus_reads (  -- which saved reads went into which consensus
  run varchar not null, region region not null, read_no integer not null, sequence_key uuid not null,
  method varchar not null, method_version varchar not null);
create table consensus_runs (   -- one row per run and region, also when nothing was attempted
  run varchar not null, region region not null,
  status varchar not null,            -- built, experimental (typical error 2-4%), too many errors, too few reads, no quality scores
  read_error float,                   -- median expected errors per base of all complete pieces
  pieces integer not null, good_pieces integer not null,        -- complete pieces, and those under 3% error
  pieces_used integer not null,       -- a random draw when there are more good ones than the limit
  method varchar not null, method_version varchar not null, rules varchar not null);

------------------------------------------------------------------ 3. Shared, sorted by sequence_key, one segment per study, merged from time to time
create table occurrences (      -- where each complete sequence was found. sample is the real sample from run_list.py, which may be
                                -- finer than a BioSample. totals.py writes one sealed segment per study, and
                                -- sequence_study and sequences are counted from it
  sequence_key uuid not null, region region not null, sample varchar not null, study varchar not null,
  study_group varchar not null,       -- the same for studies that deposited the same data again. Every count of studies counts this
  control_role varchar not null, platform varchar, center varchar, copies bigint, runs integer);

create table neighbours (       -- the commonest sequence one base away (changed, missing or extra) in the same run, when it is commoner. From neighbours.py
  run varchar not null, region region not null, sequence_key uuid not null, copies integer,
  neighbour_key uuid not null, neighbour_copies integer);       -- lets a reader leave out runs where error could explain the sequence

create table likely_errors (    -- the second count leaves these out; the raw count never does. Over all studies together, a sequence one base away has
                                -- at least 200 times the copies. From likely_errors.py, made again whenever the totals change
  sequence_key uuid not null, region region not null, copies bigint not null,       -- in ordinary samples, as is neighbour_copies
  neighbour_key uuid not null, neighbour_copies bigint not null,                    -- the commonest such sequence
  method varchar not null, method_version varchar not null, release varchar not null);

create table consensus_support ( -- from consensus.py: where a sequence was found by consensus. Never add it to the exact counts:
                                -- most of these studies also hold the sequence exactly
  sequence_key uuid not null, region varchar not null, sequence varchar not null, samples integer, studies integer,
  strong_samples integer, strong_studies integer,
  studies_without_exact integer,      -- studies that hold it by consensus only
  method varchar, method_version varchar);

create table sequence_study (   -- one row per sequence, region, completeness and study; adding a study adds a segment
  sequence_key uuid not null,         -- first 128 bits of sequence_id. Never store it as HUGEINT: DuckDB writes that to Parquet as DOUBLE
  region region not null, complete boolean not null, study varchar not null, rules varchar not null,
  sequence varchar not null,
  copies bigint, runs integer, samples integer, control_copies bigint, control_runs integer,
  primer_sets varchar[], platforms varchar[], centers varchar[], places varchar[], first_date date, last_date date);

create table sequences (        -- one row per distinct trimmed sequence and region; summed from sequence_study
  sequence_key uuid not null, sequence_id varchar not null,     -- SHA-256 hex of sequence
  region region not null, sequence varchar not null, length integer not null,
  tier varchar not null,              -- fast (2+ samples, or matches a voucher) or once. Sets search speed only, never support
  full_copies bigint, full_samples integer, full_studies integer, full_centers integer, full_primer_sets integer,
  full_platforms integer, control_copies bigint, control_studies integer,
  studies_primer_unknown integer, studies_center_unknown integer,
  partial_samples integer, partial_studies integer,             -- partials that fit this sequence and no other candidate
  shared_partial_studies integer,                               -- partials that also fit others. Never added to the above
  first_release varchar);

create table partial_links (    -- how each partial sequence fits the complete ones, per release
  partial_key uuid not null, region region not null, release varchar not null,
  open_side varchar not null,         -- left or right: the side where the read stopped
  fits_all bigint, fits_2_samples integer, fits_2_studies integer,   -- candidates judged on full observations only
  candidate_level varchar,            -- the level support was credited at
  sequence_key uuid,                  -- the one that fits, null if none or several
  overhang integer);                  -- bases the complete sequence has beyond the partial; 0 = same string

-- The search index is not a table here. ../search builds it from `sequences` and can rebuild it at any time: consecutive 16-base
-- blocks for the fast tier, and a plain scan for sequences seen once.
-- Deferred reads need no index either: each release reads through them once, looking for its newly repeated sequences.

create table recuts (           -- a lookup for old IDs, made after recutting. Recutting itself always starts from the saved reads:
                                -- the same old sequence can become several new ones, and several old ones the same new one,
                                -- so there is one row per old and new pair, with the copies that moved
  old_key uuid not null, new_key uuid not null, region region not null, old_rules varchar, new_rules varchar, copies bigint);

create table run_status (       -- the ledger: every eligible run, so a gap in DataMine is never read as absence in nature
  run varchar primary key, study varchar, status varchar not null,   -- waiting, done, failed, set aside, withdrawn
  reason varchar, attempts integer, version integer, updated_at timestamp);

create table voucher_matches (  -- leave out specimen sequences known to be faulty: see README, Keep in mind
  sequence_key uuid not null, region region not null, voucher_release varchar not null,
  mm_id varchar not null, observation varchar, fungarium_specimen boolean, is_type boolean,
  match varchar not null);            -- exact, sequence inside voucher, voucher inside sequence, compatible (ambiguous bases)

create table flags (            -- never deletes anything; each reader chooses which flags to act on
  target varchar not null, target_id varchar not null, flag varchar not null, tool varchar not null,
  tool_version varchar, score float, release varchar, note varchar);

-- Chimeras: DataMine's own method, still a draft. Recomputed from saved reads, never edited. The result is a
-- flag shown beside the raw counts, and no count is ever changed. Columns are provisional.
create table chimera_candidates (   -- in one run, a sequence that two commoner sequences of that run could make
  run varchar not null, region region not null, sequence_key uuid not null,
  left_parent uuid not null, right_parent uuid not null,
  join_from integer, join_to integer,                           -- a join anywhere between them gives the same bases
  margin integer,                                               -- edits to the nearer parent
  copies integer, left_copies integer, right_copies integer,
  copy_of uuid,                       -- a more abundant suspect one edit away, null if none. If set, parents, join and margin are that suspect's
  method varchar not null, method_version varchar not null);
create table read_shapes (      -- is the read built like one ITS copy? Only reads placed as joined are listed
  run varchar not null, read_no integer not null,
  shape varchar not null,             -- ok, repeated, both strands, no boundary
  method varchar not null, method_version varchar not null);
create table chimera_results (  -- the verdict per sequence and release, comparing studies
  release varchar not null, region region not null, sequence_key uuid not null,
  result varchar not null,            -- matches specimens, suspected, disputed, seen without parents, too close to call, no evidence, not testable
  studies integer, studies_without_parents integer, voucher_release varchar,
  method varchar not null, method_version varchar not null);

-- The same question for Nanopore consensus sequences, from ../chimeras/flag_consensus.py. Kept apart from the two tables above: a sequence
-- can stand in both, with different results, because they rest on different evidence.
create table consensus_chimeras (   -- in one run, a consensus that two others with twice its reads fit much better together than either alone
  run varchar not null, region region not null, sequence_key uuid not null,
  left_parent uuid not null, right_parent uuid not null, join_at integer,      -- approximate: the join can sit anywhere the parents agree
  edits_one integer, edits_two integer,                         -- edits to the nearest single consensus, and to the two together
  reads_used integer, left_reads integer, right_reads integer,
  method varchar not null, method_version varchar not null);
create table consensus_chimera_results (  -- per sequence, comparing studies that hold it by consensus. Labels as in chimera_results
  release varchar not null, region region not null, sequence_key uuid not null, result varchar not null,
  studies integer, studies_without_parents integer, voucher_release varchar,
  method varchar not null, method_version varchar not null);

create table effort (           -- what each sample could have shown; needed before absence means anything
                                -- one row per real sample (see run_list.py), study, region and control_role. The role comes from each run, because
                                -- some BioSamples hold a whole study, its mock communities included
  sample varchar not null, biosample varchar, study varchar not null, region region not null, runs integer,
  complete_copies bigint, partial_copies bigint, unjoined_share float, max_joined_length integer,
  primer_forward varchar, primer_reverse varchar, primer_source varchar,   -- reads, archive, paper, unknown
  platform varchar, control_role varchar,
  -- the rest comes from sample_terms (../terms), joined on biosample
  lat double, lon double, location_quality varchar, collected_from varchar, collected_to varchar,
  collected_precision varchar, material varchar, habitat varchar, terms_version varchar);

create table releases (release varchar primary key, made_at timestamp, format integer, rules varchar, voucher_release varchar,
  runs bigint, note varchar);

------------------------------------------------------------------ 4. Context. runs, samples and studies come from ../catalog
-- The paper tables are made by the papers/ code, which defines them. Repeated here so everything can be joined.
create table papers (paper_key varchar primary key,             -- the DOI in lower case, else pmid:, openalex: or europepmc: with a number
  doi varchar, pmid varchar, pmcid varchar, title varchar, authors varchar, journal varchar,
  published varchar, full_text_read boolean, library_id varchar);
create table study_papers (study varchar, paper_key varchar, relation varchar, confidence varchar, found_by varchar,
  reason varchar, evidence varchar, similarity double, projects_named double);
create table recovered_values (study varchar,
  level varchar,                      -- sample, study, or site in paper (a table row not tied to a sample)
  biosample varchar, label varchar, field varchar, value varchar, normalized varchar, lat double, lon double,
  archive_value varchar, agrees varchar, note varchar, paper_key varchar, source varchar, section varchar, quote varchar,
  method varchar, credit varchar);
create table study_status (study varchar, title varchar, ready boolean,
  match_status varchar,               -- matched, probable, possible, unmatched
  confidence varchar, best_paper varchar, papers bigint, last_searched varchar, primers_found varchar,
  region_from_primers varchar, region_from_reads varchar, primers_fit_reads boolean, archive_lacks_coordinates boolean,
  coordinates_found varchar, archive_lacks_collection_date boolean, collection_date_found varchar);

------------------------------------------------------------------ 5. Planned, not built: groups and names, each with its own version
-- They attach by sequence_key and never change the tables above. "How many species of Psathyrella are in Indiana" would read
-- group_places alone: one row per group and place, for groups above the replication level the reader sets.
-- create table groups (grouping varchar, sequence_key uuid, region region, group_id varchar);
--   A group must be able to hold ITS1 and ITS2 sequences together, linked by whole-ITS reads and specimens. Otherwise a species
--   found by its ITS1 in one study and its ITS2 in another counts twice.
-- create table group_names (naming varchar, group_id varchar, name varchar, genus varchar, basis varchar);
-- create table group_places (grouping varchar, naming varchar, genus varchar, country varchar, state varchar, group_id varchar,
--   evidence varchar, samples integer, studies integer, samples_everywhere integer, studies_everywhere integer);
--   evidence: survey or specimen, never added together.
