use its_search::align::{align, align_to, distance, Op, Pattern, LEFT_OPEN, RIGHT_OPEN, WIDEST};
use its_search::search::{edits_allowed, search, search_adjusted_parts, search_adjusted_shelves, search_closest, search_parts, search_shelves, within, OVERRUNS};
use its_search::segment::{build, build_plain, entry, Parts, Segment};
use its_search::shelves::{split, Part, Shelves, EVERY};
use its_search::{cut, dna};

struct Random(u64);

impl Random {
    fn below(&mut self, n: usize) -> usize {
        self.0 = self.0.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
        ((self.0 >> 33) % n as u64) as usize
    }

    fn bases(&mut self, n: usize) -> Vec<u8> {
        (0..n).map(|_| 1 << self.below(4)).collect()
    }

    fn edited(&mut self, s: &[u8], edits: usize, ambiguous: bool) -> Vec<u8> {
        let mut s = s.to_vec();
        for _ in 0..edits {
            let at = self.below(s.len());
            match self.below(4) {
                0 => { s.remove(at); }
                1 => s.insert(at, 1 << self.below(4)),
                _ => s[at] = if ambiguous { 1 + self.below(15) as u8 } else { 1 << self.below(4) },
            }
        }
        s
    }
}

/// The textbook table, with nothing left out.
fn plain_distance(q: &[u8], t: &[u8]) -> usize {
    let mut row: Vec<usize> = (0..=t.len()).collect();
    for (i, a) in q.iter().enumerate() {
        let mut corner = row[0];
        row[0] = i + 1;
        for (j, b) in t.iter().enumerate() {
            let next = (corner + usize::from(a & b == 0)).min(row[j] + 1).min(row[j + 1] + 1);
            corner = row[j + 1];
            row[j + 1] = next;
        }
    }
    row[t.len()]
}

#[test]
fn three_ways_to_count_edits_agree() {
    let mut r = Random(1);
    for _ in 0..8000 {
        let n = 1 + r.below(260);
        let q = r.bases(n);
        let edits = r.below(45).min(n / 2);
        let t = r.edited(&q, edits, true);
        let k = r.below(70); // one word, two words, and the table
        let expected = Some(plain_distance(&q, &t)).filter(|d| *d <= k);
        assert_eq!(distance(&q, &t, k), expected);
        assert_eq!(Pattern::new(&q).distance(&t, k), expected);
        let plain: Vec<u8> = t.iter().map(|m| m & m.wrapping_neg()).collect();
        assert_eq!(Pattern::new(&q).distance_packed(&packed(&plain), t.len(), k), Some(plain_distance(&q, &plain)).filter(|d| *d <= k));
        assert_eq!(align(&q, 0, &t, 0, 0, k).map(|a| a.edits).filter(|d| *d <= k), expected);
    }
}

fn packed(plain: &[u8]) -> Vec<u8> {
    plain.chunks(4).map(|c| c.iter().enumerate().fold(0, |b, (i, m)| b | (m.trailing_zeros() as u8) << (6 - 2 * i))).collect()
}

#[test]
fn a_quick_overlap_ends_where_the_alignment_does() {
    let mut r = Random(8);
    let mut found = 0;
    for _ in 0..30000 {
        let n = 1 + r.below(220);
        let q = r.bases(n);
        // A piece of the query or something that runs past it, with edits, or something else altogether.
        let (from, to) = (r.below(n), r.below(n + 1));
        let mut t = if r.below(3) == 0 { q.clone() } else { q[from.min(to)..from.max(to)].to_vec() };
        let more = r.below(12);
        if r.below(4) == 0 { t.extend(r.bases(more)); }
        if r.below(4) == 0 { t = [r.bases(more), t].concat(); }
        if r.below(20) == 0 || t.len() < 10 { t = r.bases(10 + more); }
        let edits = r.below(7);
        let t = r.edited(&t, edits, false);
        let k = r.below(WIDEST + 1);
        let center = [0, from.min(to) as i64 * -1, t.len() as i64 - n as i64][r.below(3)] + r.below(9) as i64 - 4;
        let (q_open, t_open) = (r.below(4) as u8, r.below(4) as u8);
        let slow = align(&q, q_open, &t, t_open, center, k).map(|a| (a.edits, a.q_end, a.t_end));
        assert_eq!(Pattern::new(&q).overlap(q_open, &packed(&t), t.len(), t_open, center, k), slow, "{n} {} {q_open} {t_open} {center} {k}", t.len());
        found += usize::from(slow.is_some_and(|a| a.0 < 8));
    }
    assert!(found > 5000, "{found}");
}

#[test]
fn an_alignment_with_a_known_end_is_the_same() {
    let (mut r, mut gaps) = (Random(11), 0);
    for i in 0..20_000 {
        let whole = r.bases(60 + i % 200);
        let (edits, ambiguous) = (r.below(16), r.below(4) == 0);
        let (from, to) = (r.below(20), whole.len() - r.below(20));
        let q = whole[r.below(10)..whole.len() - r.below(10)].to_vec();
        let t = r.edited(&whole[from..to], edits, ambiguous);
        let (q_open, t_open, center, k) = (r.below(4) as u8, r.below(4) as u8, r.below(30) as i64 - 15, r.below(36));
        let Some(a) = align(&q, q_open, &t, t_open, center, k) else { continue };
        let b = align_to(&q, q_open, &t, t_open, center, k, (a.edits, a.q_end, a.t_end));
        assert_eq!(format!("{a:?}"), format!("{b:?}"), "open {q_open} and {t_open}, center {center}, band {k}");
        gaps += a.ops.chunk_by(|x, y| x == y).filter(|o| o[0] == Op::OnlyQuery || o[0] == Op::OnlyTarget).count();
        if q_open | t_open == 0 && center == 0 {
            let half = (a.edits + q.len().abs_diff(t.len())) / 2;
            assert_eq!(format!("{a:?}"), format!("{:?}", align_to(&q, 0, &t, 0, 0, half, (a.edits, a.q_end, a.t_end))), "half the band is enough");
        }
    }
    assert!(gaps > 10_000, "only {gaps} gaps");
}

#[test]
fn search_finds_everything_within_the_limit() {
    let mut r = Random(2);
    let mut all = Vec::new();
    for _ in 0..12 {
        // Families that share their first half, as related species do, at lengths down to 40 bases.
        let n = 20 + r.below(130);
        let half = r.bases(n);
        for _ in 0..6 {
            let mut s = half.clone();
            s.extend(r.bases(n));
            for _ in 0..15 {
                let edits = r.below(9);
                all.push((r.edited(&s, edits, false), 0));
                all.push((r.edited(&s, edits, true), 0));
            }
        }
    }
    let (bytes, numbers) = build(&all, true).unwrap();
    let (without, _) = build(&all, false).unwrap();
    let (with, without) = (Segment::open(&bytes[..]).unwrap(), Segment::open(&without[..]).unwrap());
    let again = without.indexed().unwrap();
    let again = Segment::open(&again[..]).unwrap();
    let mut asking = Segment::open(&bytes[..]).unwrap();
    asking.hint = |bytes, r| assert!(!r.is_empty() && r.end <= bytes.len());
    let mut t = Vec::new();
    for ((s, _), &id) in all.iter().zip(&numbers) {
        with.read(with.class_of(id as usize), id as usize, &mut t);
        assert_eq!(&t, s);
    }
    for i in (0..all.len()).step_by(23) {
        let q = r.edited(&all[i].0, i % 5, i % 2 == 0);
        let truth: Vec<(usize, usize, usize)> = (0..with.len).map(|id| {
            with.read(with.class_of(id), id, &mut t);
            (id, t.len(), plain_distance(&q, &t))
        }).collect();
        for limit in [0.0, 0.01, 0.03, 0.1] {
            let mut expected: Vec<usize> = truth.iter()
                .filter(|(_, n, d)| *d <= edits_allowed(q.len(), limit) && *d as f64 <= limit * q.len().max(*n) as f64 + 1e-9)
                .map(|x| x.0).collect();
            // Matches that rest on too many ambiguity codes are left out on purpose.
            expected.retain(|&id| {
                with.read(with.class_of(id), id, &mut t);
                within(&align(&q, 0, &t, 0, 0, edits_allowed(q.len(), limit)).unwrap(), limit)
            });
            for segment in [&with, &without, &again, &asking] {
                let mut found: Vec<usize> = search(segment, &q, 0, limit).0.iter().map(|h| h.id).collect();
                found.sort_unstable();
                assert_eq!(found, expected);
            }
            let all: Vec<_> = search(&with, &q, 0, limit).0.iter().map(|h| (h.alignment.edits, h.id)).collect();
            let closest = search_closest(&with, &q, 0, limit, 5);
            assert_eq!(closest.hits.iter().map(|h| (h.alignment.edits, h.id)).collect::<Vec<_>>(), all[..all.len().min(5)]);
            let mut every: Vec<_> = closest.hits.iter().map(|h| (h.alignment.edits, h.id)).chain(closest.rest).collect();
            every.sort_unstable();
            let mut all_sorted = all.clone();
            all_sorted.sort_unstable();
            assert_eq!(every, all_sorted);
        }
    }
}

#[test]
fn several_segments_answer_as_one() {
    let mut r = Random(5);
    let first = r.bases(180);
    let mut all: Vec<Vec<u8>> = (0..300).map(|i| r.edited(&first, i % 9, false)).collect();
    all.sort();
    all.dedup();
    let input: Vec<_> = all.iter().map(|s| (s.clone(), 0)).collect();
    let whole = build(&input, true).unwrap().0;
    let whole = Parts(vec![Segment::open(&whole[..]).unwrap()]);
    let made: Vec<_> = input.chunks(input.len() / 3 + 1).map(|c| build(c, true).unwrap().0).collect();
    let parts = Parts(made.iter().map(|b| Segment::open(&b[..]).unwrap()).collect());
    let list = |p: &Parts<&[u8]>, open, most| {
        let found = search_parts(p, &first, open, 0.03, most);
        assert_eq!(found.hits.len(), found.total().min(most));
        let mut t = Vec::new();
        let mut list: Vec<_> = found.hits.iter().map(|h| (h.alignment.edits, h.id)).chain(found.rest).map(|(edits, n)| {
            p.read(n, &mut t);
            (edits, t.clone())
        }).collect();
        list.sort();
        list
    };
    for open in [0, RIGHT_OPEN] {
        assert!(list(&whole, open, 7).len() > 50);
        assert_eq!(list(&whole, open, 7), list(&parts, open, 7));
        assert_eq!(list(&whole, open, 7), list(&parts, open, usize::MAX));
    }
}

#[test]
fn shelves_together_answer_as_the_whole_and_one_alone_as_what_it_holds() {
    let mut r = Random(77);
    let first = r.bases(190);
    let mut input: Vec<(Vec<u8>, u8)> = (0..600).map(|i| { let edits = i % 9; (r.edited(&first, edits, i % 50 == 0), [0, 0, 0, LEFT_OPEN][i % 4]) }).collect();
    input.extend((0..600).map(|_| (r.bases(180), 0)));
    let halves = [&input[..400], &input[400..]];
    let whole = || Parts(halves.iter().map(|h| Segment::open(build(h, true).unwrap().0).unwrap()).collect());
    let whole = whole();
    let mut on = std::collections::HashMap::new();
    let shelves = Shelves(whole.0.iter().enumerate().map(|(part, s)| {
        let shelf_of: Vec<u8> = (0..s.len).map(|_| r.below(3) as u8).collect();
        shelf_of.iter().enumerate().for_each(|(id, shelf)| { on.insert(its_search::segment::number(part, id), *shelf as usize); });
        Part::split(split(s, &shelf_of, 3).unwrap().into_iter().enumerate().map(|(n, (bytes, places))| (n, places, Segment::open(bytes).unwrap())).collect()).unwrap()
    }).collect());

    let (mut a, mut b) = (Vec::new(), Vec::new());
    for (number, shelf) in &on {
        whole.read(*number, &mut a);
        shelves.read(*number, &mut b);
        assert_eq!((&a, *shelf), (&b, shelves.shelf_of(*number)));
        assert_eq!(whole.0[number / its_search::segment::MAX_SEQUENCES].class_of(number % its_search::segment::MAX_SEQUENCES).open, shelves.open_ends(*number));
    }
    for wanted in [EVERY, 1, 2, 4, 5] {
        let holds = |number: &usize| wanted >> on[number] & 1 == 1;
        for open in [0, LEFT_OPEN | RIGHT_OPEN] {
            let sorted = |mut list: Vec<(usize, usize)>| { list.sort(); list };
            let expected = sorted(search_parts(&whole, &first, open, 0.03, usize::MAX).hits.iter().map(|h| (h.id, h.alignment.edits)).filter(|x| holds(&x.0)).collect());
            let found = sorted(search_shelves(&shelves, wanted, &first, open, 0.03, usize::MAX).hits.iter().map(|h| (h.id, h.alignment.edits)).collect());
            assert!(!found.is_empty() && found == expected);
            let near = search_shelves(&shelves, wanted, &first, open, 0.03, 5);
            assert_eq!((near.hits.len(), near.total()), (5, expected.len()));
            let expected = sorted(search_adjusted_parts(&whole, &first, open, 0.03).iter().map(|c| (c.hit.id, c.score.edits)).filter(|x| holds(&x.0)).collect());
            assert_eq!(sorted(search_adjusted_shelves(&shelves, wanted, &first, open, 0.03).iter().map(|c| (c.hit.id, c.score.edits)).collect()), expected);
        }
    }

    let s = &whole.0[0];
    assert!(split(s, &vec![0; s.len - 1], 2).is_err() && split(s, &vec![2; s.len], 2).is_err());
    let of = |shelf_of: Vec<u8>| { let (bytes, places) = split(s, &shelf_of, 1 + *shelf_of.iter().max().unwrap() as usize).unwrap().remove(0); (0, places, Segment::open(bytes).unwrap()) };
    assert!(Part::split(vec![of((0..s.len).map(|i| (i % 2) as u8).collect())]).is_err(), "half of them are missing");
}

#[test]
fn an_open_end_costs_nothing_but_a_closed_one_does() {
    let mut r = Random(3);
    let whole = r.bases(200);
    let all = vec![(whole.clone(), 0), (whole[..120].to_vec(), RIGHT_OPEN), (whole[80..].to_vec(), LEFT_OPEN), (r.bases(200), 0)];
    let (bytes, numbers) = build(&all, true).unwrap();
    let mut s = Segment::open(&bytes[..]).unwrap();
    s.hint = |bytes, r| assert!(!r.is_empty() && r.end <= bytes.len());
    let found = |q: &[u8], open| -> Vec<(usize, usize, usize)> {
        let mut v: Vec<_> = search(&s, q, open, 0.03).0.iter()
            .map(|h| (numbers.iter().position(|&n| n as usize == h.id).unwrap(), h.alignment.edits, h.alignment.span())).collect();
        v.sort_unstable();
        v
    };
    assert_eq!(found(&whole, 0), [(0, 0, 200), (1, 0, 120), (2, 0, 120)]);
    assert_eq!(found(&whole[..150], RIGHT_OPEN), [(0, 0, 150), (1, 0, 120), (2, 0, 70)]);
    assert_eq!(found(&whole[..150], 0), [(1, 0, 120)]); // its end is a real boundary, so the longer ones differ
    assert_eq!(found(&whole[30..190], LEFT_OPEN | RIGHT_OPEN), [(0, 0, 160), (1, 0, 90), (2, 0, 110)]);
    let uncut = [&r.bases(30)[..], &whole, &r.bases(30)].concat();
    assert_eq!(found(&uncut, 0), []);
    assert_eq!(found(&uncut, (LEFT_OPEN | RIGHT_OPEN) * (1 + OVERRUNS)), [(0, 0, 200), (1, 0, 120), (2, 0, 120)]);
}

#[test]
fn a_stored_open_end_may_run_past_the_boundary() {
    let mut r = Random(5);
    let (whole, gene) = (r.bases(200), r.bases(12));
    let mut changed = whole.clone();
    changed[100] = if whole[100] == 1 { 2 } else { 1 };
    let all = vec![([&gene, &whole[..]].concat(), LEFT_OPEN), ([&whole[..], &gene].concat(), RIGHT_OPEN), ([&gene, &whole[..], &gene].concat(), LEFT_OPEN | RIGHT_OPEN),
        ([&gene, &changed[..]].concat(), LEFT_OPEN), ([&gene, &whole[..]].concat(), RIGHT_OPEN), ([&gene, &whole[..]].concat(), 0)];
    let (bytes, numbers) = build(&all, true).unwrap();
    let mut s = Segment::open(&bytes[..]).unwrap();
    s.hint = |bytes, r| assert!(!r.is_empty() && r.end <= bytes.len());
    let mut found: Vec<_> = search(&s, &whole, 0, 0.03).0.iter()
        .map(|h| (numbers.iter().position(|&n| n as usize == h.id).unwrap(), h.alignment.edits, h.alignment.span(), h.alignment.t_start)).collect();
    found.sort_unstable();
    // Twelve bases past an end that is a real boundary are still twelve differences.
    assert_eq!(found, [(0, 0, 200, 12), (1, 0, 200, 0), (2, 0, 200, 12), (3, 1, 200, 12)]);
}

#[test]
fn cutting_finds_both_spacers_on_either_strand() {
    let mut r = Random(4);
    let (ssu, start, end, lsu) = (r.bases(16), r.bases(16), r.bases(16), r.bases(16));
    let (its1, middle, its2) = (r.bases(180), r.bases(125), r.bases(200));
    let list = format!("boundary\tflank\treach\tshift\tsupport\nssu_end\t{}\t0\t0\t9\ns58_start\t{}\t0\t0\t9\ns58_end\t{}\t0\t0\t9\nlsu_start\t{}\t0\t0\t9\n",
        dna::to_string(&ssu), dna::to_string(&start), dna::to_string(&end), dna::to_string(&lsu));
    let flanks = cut::Flanks::parse(&list).unwrap();
    let mut near = ssu.clone();
    near[5] = if near[5] == 1 { 2 } else { 1 }; // one base off a listed flank still counts
    let read = [&r.bases(20)[..], &near, &its1, &start, &middle, &end, &its2, &lsu].concat();
    for s in [read.clone(), dna::reverse_complement(&read)] {
        let p = flanks.place(&s);
        let s = if p.reversed { dna::reverse_complement(&s) } else { s };
        assert_eq!(p.status, "placed");
        assert_eq!(p.pieces.iter().map(|x| &s[x.start..x.end]).collect::<Vec<_>>(), [&its1[..], &its2[..]]);
    }
}

#[test]
fn a_packed_index_holds_what_a_plain_one_does() {
    let mut r = Random(21);
    for size in [0, 1, 40, 3000] {
        let mut all: Vec<(Vec<u8>, u8)> = Vec::new();
        for _ in 0..size {
            let n = 10 + r.below(300);
            // Half are near an earlier one, so that many share blocks.
            let s = if all.is_empty() || r.below(2) == 0 { r.bases(n) } else { let (from, edits) = (r.below(all.len()), r.below(4)); let s = all[from].0.clone(); r.edited(&s, edits, size == 40) };
            all.push((s, [0, 0, 0, 1, 2, 3][r.below(6)]));
        }
        let (made, plain) = (build(&all, true).unwrap().0, build_plain(&all).unwrap());
        assert_eq!(Segment::open(&plain[..]).unwrap().repacked().unwrap(), made);
        let (made, plain) = (Segment::open(&made[..]).unwrap(), Segment::open(&plain[..]).unwrap());
        let end = plain.seek(u64::MAX);
        assert_eq!(made.seek(u64::MAX), end);
        let every: Vec<_> = plain.postings(0..end).collect();
        assert_eq!(made.postings(0..end).collect::<Vec<_>>(), every);
        for _ in 0..2000 {
            let key = if r.below(3) == 0 || size == 0 { entry(r.below(1 << 32) as u32, r.below(20), r.below(5000)) } else {
                let s = &all[r.below(size)].0;
                let at = r.below(s.len() / 16 + 1);
                match s.get(at * 16..at * 16 + 16).and_then(dna::word) { Some(w) => entry(w, at, r.below(size + 1)), None => 0 }
            };
            assert_eq!(made.seek(key), plain.seek(key));
            let (a, b) = (r.below(end + 1), r.below(end + 1));
            let (from, to) = (a.min(b), a.max(b).min(a.min(b) + 700));
            assert!(made.postings(from..to).eq(every[from..to].iter().copied()));
        }
        for (q, open) in all.iter().take(150) {
            for limit in [0.0, 0.03, 0.1] {
                let hits = |s: &Segment<&[u8]>| search(s, q, *open, limit).0.iter().map(|h| (h.id, h.open, h.length, h.alignment.edits, h.alignment.ops.len())).collect::<Vec<_>>();
                assert_eq!(hits(&made), hits(&plain));
            }
        }
    }
}

#[test]
fn a_damaged_packed_index_is_refused() {
    let all: Vec<_> = (0..200).map(|i| (Random(i).bases(100), 0)).collect();
    let made = build(&all, true).unwrap().0;
    assert!(Segment::open(&made[..made.len() - 1]).is_err());
    assert!(Segment::open(&made[..made.len() / 2]).is_err());
}
