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

### Adjusted identity

The website ranks, cuts off and merges by MycoBLAST's adjusted identity (`src/adjusted.rs`), not by the plain count above. A longer or shorter run of one
base or of a repeated pair costs nothing, and a gap is one difference. It follows the Python package
[adjusted-identity](https://github.com/joshuaowalker/adjusted-identity) by Josh Walker, and `tests/test_adjusted.py` compares 20,000 pairs with it. Of 388
saved MycoBLAST matches, 368 come out with the same percentage. The others are all below 97.5%, where BLAST placed the gaps elsewhere.

A substitution between two runs, such as AAAGG against AAGGG, costs nothing either. So some real differences between close species are not counted:
*Trametes versicolor* MM936804 and *T. ochracea* MM124253 differ at 4 bases of ITS2, and at 2 by adjusted identity.

Because such a match can be far away by plain count, `search_adjusted` looks at least 10% away. No distance is certain. For three sequences, looking to 20%
instead found 3 more matches within 3% adjusted, of about 9,600. For 160 others, looking to 10% instead of 7% added about 1 in 150.
For 260 sequences of specimens (130 ITS1, 130 ITS2; edition 2026-12-23g), looking to 20% found 70 more of 13,237, about 1 in 190, in 13 of the searches. Within 0.8% it found 3 more of 4,102.

## How it works

1. `src/cut.rs` cuts the query with the flank list that cuts the reads (`sequences/boundaries.py`). `tests/test_cut.py`
   checks that both cut the same way. If nothing is recognised, the whole query is compared, on both strands.
2. `src/segment.rs` stores distinct sequences at two bits a base, sorted by length, with an index of each one's consecutive
   16-base blocks. The index holds the steps between its sorted entries (`src/packed.rs`). Files with the older index, which held every
   entry in full, can still be read, and `its-search pack` rewrites one without the sequences or their numbers changing.
3. `src/search.rs` finds candidates. If k edits separate two complete sequences, at least one of any k + 1 blocks is
   untouched and sits within k bases of its place. So the k + 1 blocks with the fewest entries are enough, and blocks that a
   whole genus shares are stepped around. When there are too few blocks, or they are all common, it checks every sequence
   of similar length instead, which needs no index.
   A quick check comes first: k edits leave all but k of a sequence's 8-base pieces in the query, at most k places off. Two to
   four in five sequences keep fewer and are dropped there. No match can be. Long lists are split over the cores.
4. `src/align.rs` counts the edits and lines the two sequences up.

Between complete regions no match inside the limit is skipped, at any length. With an open end that is not guaranteed when the
overlap holds nearly as many edits as whole 16-base blocks.

A stored open end can stop short of the boundary or run a few bases past it, when the read holds too little of the gene for
the flank list to recognize. About one in five open ends of specimen records do. Neither counts as a difference. Complete ends do count: for about
0.1% of the boundaries in specimen records, the flank list cuts the same bases a few places from where it usually does.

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

At 10%, checked on edition 2026-12-23h with `measure check`: 260 queries against specimens and public sequences, 44,263 true matches between complete
sequences, none missed and none with another count. Against sequences cut short, a sample of ITS1 specimens: 0 of 81 matches missed at 3%, 0 of 166 at 5%
and 5 of 532 at 10%. On the website's first tenth of North America, at 10%
specimens took 0.4 (ITS1) and 0.5 s (ITS2), median of 100, and 2.5 s at most. Public ITS1 took 0.6 s, and 5.3 s at most.

### At the size of North America (2026-12-23)

Measured with `load`, on real sequences: every different ITS sequence, one-time ones included, in 18,985 North American runs. That
is 68.5 million ITS2 (6.8 GB) and 132 million ITS1 (12.8 GB), in segments of 17 to 22 million. Queries are 871 ITS2 and 887 ITS1 from
MycoMap specimens. AWS c7g.4xlarge held to four cores, each search using four threads and lining up the 200 closest matches.

| Files | Search within 3% | Median | 95% | 99% | Searches a second |
|---|---|---|---|---|---|
| All in memory | ITS2, one at a time | 0.9 ms | 7 ms | 67 ms | 341 |
| All in memory | ITS1, one at a time | 1.5 ms | 10 ms | 143 ms | 184 |
| All in memory | ITS1, 16 at a time | 57 ms | 160 ms | 1.4 s | 178 |
| Half in memory | ITS2, one at a time | 14 ms | 81 ms | 0.4 s | 29 |
| Half in memory | ITS1, 4 at a time | 64 ms | 342 ms | 1.6 s | 20 |

- The disk was an AWS network disk (gp3, 16,000 reads a second, 0.55 ms each). With a local disk, not tested, it should be faster.
- Read from disk with the system's defaults and the earlier code, the same ITS2 search took 116 ms (median, 4 GB of memory, one thread).
  Asking for all the pages of a step at once made it 14 ms.
- Common species set the slow end. A sequence drawn from those found in two or more samples has 2,600 matches within 3% (median) among
  the 68.5 million, and 49,000 at the 95th percentile. Those take 6 and 118 ms in memory.
- Many of a common species' public sequences are cut short. Their differences are now counted 64 diagonals at a time (`Pattern::overlap`) and only the closest are lined up.
  On the website's first tenth of North America (21.6 million sequences, 2 cores, 6.6 GB), a search with 191,600 matches within 3% went from 6-10 s to 0.7 s, and the slowest of
  72 public sequences from 2.2 to 0.5 s. A pasted sequence with ambiguity codes is still lined up with every match, and can take 6 s.
- By adjusted identity every match within 10% has to be lined up before it can be scored. Its edits and its end are known by then, so
  `align_to` follows only the furthest place that each number of edits reaches (`Waves`), and `gather` looks only at paths with the fewest edits. The answers are
  the same as from the full tables. For a *Penicillium* ITS2 with 106,000 matches within 10% in the first tenth (4 cores) this took 0.8 to 1.2 s instead of 5.
- Of the sequences, 6.9 million ITS2 and 8.8 million ITS1 were in two or more samples. From an eighth of the studies to all of them, that
  number grew in step with the number of studies, or a little faster lately.

### Projected, not measured

- Sequences found in two or more samples, by the number of runs: 2.0 million in 2,463, 3.9 in 4,761, 6.7 in 8,717 and 15.7 in 18,985. That is in step, or the power 1.1 of the runs at the end.
- All of North America (312,000 runs): 260 to 340 million, 27 to 35 GB with the index. With the rest of the world (1.22 million runs in all): 1 to 1.5 billion, 105 to 155 GB.
  Leaving out sequences explained by errors would make these smaller; faster growth would make them larger.
- One-time sequences of North America: about 3 billion.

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
target/release/load QUERIES 3 4 4 batch SEGMENT...               # many searches at once, over files larger than memory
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

The quick check and the use of every core came later (2026-12-23). Against the version before, on edition 2026-12-23j: 780 searches made from real
sequences with 0 to 7 random edits, some with ambiguity codes or cut short, at 0, 0.8, 3, 5 and 10%. The 3.3 million matches were the same. On 4 cores the median
search by adjusted identity went from 1.2 to 0.4 s in the largest ITS1 file and from 1.5 to 0.3 s in ITS2. On the website with 2 cores, the *Trametes versicolor* example
went from 1.5 to 0.7 s with the files in memory.
