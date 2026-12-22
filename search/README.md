# Near-match search for ITS sequences

Paste a sequence, see every sequence within a chosen difference, and exactly which bases differ. The same engine runs on a
command line and inside a web page. The collection is MycoMap's vouchers, GenBank's type sequences, and the sequences that the
first DataMine pilot found in two or more samples (252 samples, 204 studies: 49,095 ITS1 and 35,619 ITS2 sequences).

The page follows the layout of MycoBLAST on mycomap.org: a map of the pasted sequence's regions, a box for each database, and a bar
for each match showing where it differs. This search is not BLAST. MycoBLAST needs a sign-in, so the prototype shows results
saved earlier for its examples and cannot start a new search.

## Rules

- Sequences one base apart are two sequences. The person searching sets the cutoff; nothing is grouped beforehand.
- ITS1 and ITS2 are searched separately and count equally. A record with only one of them is searched the same way.
- Difference is the number of changed, missing or extra bases, divided by the longer of the two sequences.
- An ambiguity code that allows the other base is not a difference, but it is reported. A match that rests on ambiguity
  codes for more than a tenth of its bases is left out, because a run of N fits anything.
- An end that stops before the ITS boundary is open: only the shared stretch is compared, and it must be 50 bases or more.
- Names are the vouchers' own labels, not identifications.

## How it works

1. `src/cut.rs` cuts the query with the flank list that cuts the reads (`sequences/boundaries.py`). `tests/test_cut.py`
   checks that both cut the same way. If nothing is recognised, the whole query is compared, on both strands.
2. `src/segment.rs` stores distinct sequences at two bits a base, sorted by length, with an index of each one's consecutive
   16-base blocks.
3. `src/search.rs` finds candidates. If k edits separate two complete sequences, at least one of any k + 1 blocks is
   untouched and sits within k bases of its place. So the k + 1 blocks with the fewest entries are enough, and blocks that a
   whole genus shares are stepped around. When there are too few blocks, or they are all common, it checks every sequence
   of similar length instead, which needs no index.
4. `src/align.rs` counts the edits and lines the two sequences up.

Between complete regions no match inside the limit is skipped, at any length. With an open end that is not guaranteed when the
overlap holds nearly as many edits as whole 16-base blocks.

The storage design proposed 32-base blocks. They promise only 1 edit at 90 bases. 16-base blocks with step 3 have no such floor.

### Growing

A segment is sealed: new data adds segments, a withdrawn study replaces them, and a search runs over all of them. A segment holds
up to 67 million sequences. Replicated sequences get an index. One-time sequences can be stored without one and scanned.

## Measured (2026-12-22, one core of a 4-core cloud machine)

Compared with aligning everything: 1,400 queries made from real sequences with 0 to 6 random edits, at 1, 3 and 5%, including
280 Cortinarius, 160 of 40 to 120 bases and 200 cut short at one end. 27,082 true matches, none missed, none with another count.

| Sequences (ITS2) | Search | Within 1% | Within 3% | Within 5% | Bytes each |
|---|---|---|---|---|---|
| 0.19 million, real | index | 0.2 ms (0.7) | 0.5 ms (3.4) | 9 ms (72) | 142 |
| 0.19 million, only Cortinarius queries | index | 0.3 ms (0.5) | 0.7 ms (2.9) | 24 ms (53) | 142 |
| 19.5 million, real plus altered copies | index | 0.3 ms (1.6) | 1.7 ms (61) | 96 ms (562) | 121 |
| 19.5 million, real plus altered copies | scan | 31 ms (135) | 83 ms (261) | not run | 54 |

Median, and 95th percentile in brackets, with files in memory. The altered copies crowd about 120 near copies around every real
sequence, so real data should be easier. Time grows with the number of near neighbours, so 5% searches in crowded groups strain first.
With open ends, a search takes about twice as long at 3%, and up to half a second at 5%.

### Projected, not measured

- 5 billion replicated sequences (5% of 100 billion): about 600 GB with the index. That fits one machine with a 937 GB local
  disk, $0.343 an hour or about $250 a month (AWS i4i.xlarge, us-east-1, looked up 2026-12-22). If time grows in step with the data, a typical
  3% search takes under a second and a crowded one several seconds, so more cores or machines would be wanted.
- 95 billion one-time sequences: about 5 TB. A 3% ITS2 search has to check only those of similar length, about 6%: some 400
  core-seconds and 300 GB read. That is minutes in the background and cents a search, less if several are run together.

## Run it

Needs Rust, Python 3.11+ and `duckdb`.

```bash
cargo build --release
cargo build --release --lib --target wasm32-unknown-unknown     # the engine for the web page
python prepare_vouchers.py VOUCHERS_DIR ../sequences/flanks-2026-12-22.tsv OUT [LEAVE_OUT]
python prepare_studies.py OBSERVATIONS RUNS CATALOG_RUNS SAMPLE_TERMS STUDIES STUDIES_OUT   # see the top of the file
python prepare_page.py VOUCHERS_DIR OUT STUDIES_OUT ../sequences/flanks-2026-12-22.tsv PAGE [MYCOBLAST]
python -m http.server -d PAGE                                   # then open http://localhost:8000
target/release/its-search find OUT/ITS2.seg 3 < pieces.tsv
target/release/measure check OUT/ITS2.seg 3 100
cargo test --release && python -m pytest tests
```

`VOUCHERS_DIR` holds `voucher_sequences.parquet` and `type_sequences.parquet`, made from https://mycomap.org/data-downloads.
`LEAVE_OUT` lists records to leave
out of the collection, one ID a line, such as suspected chimeras and reads that may sit on the wrong specimen. `MYCOBLAST` holds saved MycoBLAST
results for the examples. None of these, nor the page's data files, belong in this repository.

## Not done yet

- Sequences from public studies beyond the pilot. Those seen in one sample are left out, and none has been checked for chimeras
  or contamination.
- Running MycoBLAST from its tabs, which needs the finished site and a signed-in visitor.
- The background search of one-time sequences as a service. Only the scan itself exists.
- A hosted service. The page runs the whole search in the visitor's browser, which works up to a few hundred thousand sequences.
