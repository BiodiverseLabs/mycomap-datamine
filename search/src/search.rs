//! Finds every sequence within a chosen difference of the query.
//!
//! Between two complete sequences the promise is exact. If at most k edits separate them, then of any k + 1 separate
//! 16-base blocks of the target at least one is untouched, and it sits within k bases of the same place in the query.
//! So it is enough to look up the k + 1 blocks with the fewest index entries, which steps around blocks that a whole
//! genus shares. Too short a sequence for k + 1 blocks is compared with everything of similar length instead.
//!
//! A sequence with an open end has no fixed position, so it is found through shared blocks anywhere in the overlap.
//! That can miss a match whose overlap has nearly as many edits as whole blocks.

use crate::adjusted::{adjust, Adjusted};
use crate::align::{align, align_to, Alignment, Pattern, LEFT_OPEN, QUICK, RIGHT_OPEN, WIDEST};
use crate::dna;
use crate::segment::{blocks_in, entry, Segment, BLOCK};
#[cfg(not(target_arch = "wasm32"))]
use crate::segment::{number, Parts};
#[cfg(not(target_arch = "wasm32"))]
use crate::shelves::{Shelves, Wanted};
use std::ops::{Deref, Range};

/// Shortest overlap reported when an end is open.
pub const MIN_OVERLAP: usize = 50;

pub struct Hit {
    pub id: usize,
    pub open: u8,
    pub length: usize,
    pub alignment: Alignment,
}

#[derive(Default, Clone, Copy, Debug)]
pub struct Work {
    pub lookups: usize,  // places read in the index
    pub compared: usize, // sequences aligned
    pub scanned: usize,  // sequences whose blocks were checked without the index
}

/// Most edits allowed when a complete query of this length may differ by `limit`, a share of the longer sequence.
pub fn edits_allowed(length: usize, limit: f64) -> usize {
    (limit * length as f64 / (1.0 - limit) + 1e-9) as usize
}

/// A match in which more than this share of the bases rests on ambiguity codes is not reported: a run of N fits anything.
const MOST_UNSURE: f64 = 0.1;

pub fn within(a: &Alignment, limit: f64) -> bool {
    a.edits as f64 <= limit * a.span() as f64 + 1e-9 && a.compatible as f64 <= MOST_UNSURE * a.span() as f64
}

/// Every reading of the 16 bases starting at each position; None where there are too many.
fn windows(q: &[u8]) -> Vec<Option<Vec<u32>>> {
    q.windows(BLOCK).map(|w| dna::word(w).map(|x| vec![x]).or_else(|| dna::words(w))).collect()
}

/// Add to a query's open ends when it may run past the ITS boundary there, as an uncut read with unknown flanks does.
pub const OVERRUNS: u8 = 4;

/// The query's free ends against a sequence with these open ends. A stored open end is cut short, or holds the last few bases of
/// a gene, too few to recognize. So it may run past the query's end as well as stop before it, and neither is a difference.
fn free_ends(q_open: u8, open: u8) -> u8 {
    q_open | open
}

/// `q_open` holds LEFT_OPEN and RIGHT_OPEN, each also times OVERRUNS. `limit` is the largest share of differing bases, from 0 up to 0.2.
pub fn search<B: Deref<Target = [u8]> + Sync>(s: &Segment<B>, q: &[u8], q_open: u8, limit: f64) -> (Vec<Hit>, Work) {
    let found = search_closest(s, q, q_open, limit, usize::MAX);
    (found.hits, found.work)
}

/// The closest matches, lined up, and the rest by edits and number.
#[derive(Default)]
pub struct Matches {
    pub hits: Vec<Hit>,
    pub rest: Vec<(usize, usize)>,
    pub work: Work,
}

impl Matches {
    pub fn total(&self) -> usize {
        self.hits.len() + self.rest.len()
    }

    fn keep(&mut self, most: usize) {
        self.hits.sort_by_key(|h| (h.alignment.edits, h.alignment.compatible, h.open != 0, h.id));
        self.rest.extend(self.hits.drain(most.min(self.hits.len())..).map(|h| (h.alignment.edits, h.id)));
    }
}

/// Fewest alignments worth a thread of their own.
const ALIGNED: usize = 500;

/// Lines up only the `most` closest matches. A common species can have tens of thousands, and lining each one up takes
/// most of the time.
pub fn search_closest<B: Deref<Target = [u8]> + Sync>(s: &Segment<B>, q: &[u8], q_open: u8, limit: f64, most: usize) -> Matches {
    let limit = limit.clamp(0.0, 0.2);
    let (q_open, overruns) = (q_open % OVERRUNS, q_open / OVERRUNS);
    let mut work = Work::default();
    let words = windows(q);
    let (mut hits, mut plain, mut cut_short) = (Vec::new(), Vec::new(), Vec::new());
    if q_open | overruns == 0 {
        complete(s, q, &words, limit, &mut hits, &mut plain, &mut work);
    }
    partial(s, q, [q_open, overruns], &words, limit, &mut hits, &mut cut_short, &mut work);
    plain.sort_unstable();
    let mut rest = plain.split_off(most.min(plain.len()));
    hits.extend(in_parts(&plain, ALIGNED, |part| {
        let mut t = Vec::new();
        part.iter().map(|&(edits, id)| {
            let class = s.class_of(id);
            s.read(class, id, &mut t);
            let alignment = align_to(q, 0, &t, 0, 0, (edits + q.len().abs_diff(t.len())) / 2, (edits, q.len(), t.len()));
            Hit { id, open: 0, length: class.length, alignment }
        }).collect::<Vec<_>>()
    }).into_iter().flatten());
    cut_short.sort_unstable_by_key(|c| (c.edits, s.class_of(c.id).open != 0, c.id));
    rest.extend(cut_short.drain(most.min(cut_short.len())..).map(|c| (c.edits, c.id)));
    hits.extend(in_parts(&cut_short, ALIGNED, |part| {
        let mut t = Vec::new();
        part.iter().map(|c| {
            let class = s.class_of(c.id);
            s.read(class, c.id, &mut t);
            let alignment = align_to(q, free_ends(q_open, class.open), &t, class.open | overruns, c.center, c.k, (c.edits, c.ends.0, c.ends.1));
            Hit { id: c.id, open: class.open, length: class.length, alignment }
        }).collect::<Vec<_>>()
    }).into_iter().flatten());
    let mut found = Matches { hits, rest, work };
    found.keep(most);
    found
}

/// The same over several segments that hold different sequences, all at once. The IDs are numbers over all of them (`Parts`).
#[cfg(not(target_arch = "wasm32"))]
pub fn search_parts<B: Deref<Target = [u8]> + Sync>(parts: &Parts<B>, q: &[u8], q_open: u8, limit: f64, most: usize) -> Matches {
    closest_among(&numbered(parts), q, q_open, limit, most)
}

/// The same over some shelves of a collection.
#[cfg(not(target_arch = "wasm32"))]
pub fn search_shelves<B: Deref<Target = [u8]> + Sync>(shelves: &Shelves<B>, wanted: Wanted, q: &[u8], q_open: u8, limit: f64, most: usize) -> Matches {
    closest_among(&shelves.wanted(wanted), q, q_open, limit, most)
}

/// The segments of a collection, and how a number in one becomes a number in the collection.
#[cfg(not(target_arch = "wasm32"))]
fn numbered<B>(parts: &Parts<B>) -> Vec<(&Segment<B>, impl Fn(usize) -> usize + Copy + Sync)> {
    parts.0.iter().enumerate().map(|(i, s)| (s, move |id| number(i, id))).collect()
}

/// Searches each segment on a thread of its own.
#[cfg(not(target_arch = "wasm32"))]
fn at_once<S: Sync, T: Send>(segments: &[S], one: impl Fn(&S) -> T + Sync) -> Vec<T> {
    let Some((first, others)) = segments.split_first() else { return Vec::new() };
    let one = &one;
    std::thread::scope(|scope| {
        let others: Vec<_> = others.iter().map(|s| scope.spawn(move || one(s))).collect();
        std::iter::once(one(first)).chain(others.into_iter().map(|o| o.join().expect("a search does not fail"))).collect()
    })
}

#[cfg(not(target_arch = "wasm32"))]
fn closest_among<B: Deref<Target = [u8]> + Sync>(segments: &[(&Segment<B>, impl Fn(usize) -> usize + Sync)], q: &[u8], q_open: u8, limit: f64, most: usize) -> Matches {
    let mut all = Matches::default();
    for found in at_once(segments, |(s, number)| {
        let mut found = search_closest(s, q, q_open, limit, most);
        found.hits.iter_mut().for_each(|h| h.id = number(h.id));
        found.rest.iter_mut().for_each(|r| r.1 = number(r.1));
        found
    }) {
        all.hits.extend(found.hits);
        all.rest.extend(found.rest);
        all.work = Work { lookups: all.work.lookups + found.work.lookups, compared: all.work.compared + found.work.compared, scanned: all.work.scanned + found.work.scanned };
    }
    all.keep(most);
    all
}

/// A match by adjusted identity.
pub struct Close {
    pub hit: Hit,
    pub score: Adjusted,
}

/// Adjusted identity leaves out repeats and counts a long gap once, so a close match can differ in many more bases than it is scored for.
/// A search by it looks this much farther by plain count, and at least as far as `LOOK`.
const FARTHER: f64 = 0.05;
const LOOK: f64 = 0.1;

/// How far to look by plain count for what lies within `limit` by adjusted identity. No bound is certain, because a gap of any length is
/// one difference. See README.md for how many are missed.
fn look(length: usize, limit: f64) -> f64 {
    if limit == 0.0 { 0.0 } else { limit.max(LOOK).max((limit + FARTHER).min(QUICK as f64 / (length + QUICK) as f64)) }
}

/// Every match within `limit` by adjusted identity, a share of the scored places. A limit of 0 finds only what has no difference at all.
pub fn search_adjusted<B: Deref<Target = [u8]> + Sync>(s: &Segment<B>, q: &[u8], q_open: u8, limit: f64) -> Vec<Close> {
    let found = search(s, q, q_open, look(q.len(), limit)).0;
    in_parts(&found, ALIGNED, |part| {
        let mut t = Vec::new();
        part.iter().filter_map(|hit| {
            s.read(s.class_of(hit.id), hit.id, &mut t);
            let mut alignment = hit.alignment.clone();
            let score = adjust(q, &t, &mut alignment);
            (score.within(limit)).then_some(Close { hit: Hit { alignment, ..*hit }, score })
        }).collect::<Vec<_>>()
    }).into_iter().flatten().collect()
}

/// The same over several segments, as `search_parts`.
#[cfg(not(target_arch = "wasm32"))]
pub fn search_adjusted_parts<B: Deref<Target = [u8]> + Sync>(parts: &Parts<B>, q: &[u8], q_open: u8, limit: f64) -> Vec<Close> {
    adjusted_among(&numbered(parts), q, q_open, limit)
}

/// The same over some shelves of a collection.
#[cfg(not(target_arch = "wasm32"))]
pub fn search_adjusted_shelves<B: Deref<Target = [u8]> + Sync>(shelves: &Shelves<B>, wanted: Wanted, q: &[u8], q_open: u8, limit: f64) -> Vec<Close> {
    adjusted_among(&shelves.wanted(wanted), q, q_open, limit)
}

#[cfg(not(target_arch = "wasm32"))]
fn adjusted_among<B: Deref<Target = [u8]> + Sync>(segments: &[(&Segment<B>, impl Fn(usize) -> usize + Sync)], q: &[u8], q_open: u8, limit: f64) -> Vec<Close> {
    at_once(segments, |(s, number)| {
        let mut found = search_adjusted(s, q, q_open, limit);
        found.iter_mut().for_each(|c| c.hit.id = number(c.hit.id));
        found
    }).into_iter().flatten().collect()
}

/// Matches without ambiguity codes go to `plain`, as edits and number, because nothing more is needed to rank them.
fn complete<B: Deref<Target = [u8]> + Sync>(s: &Segment<B>, q: &[u8], words: &[Option<Vec<u32>>], limit: f64, hits: &mut Vec<Hit>, plain: &mut Vec<(usize, usize)>, work: &mut Work) {
    let k = edits_allowed(q.len(), limit);
    let ids = s.complete_ids(q.len().saturating_sub(k)..q.len() + k + 1);
    if ids.is_empty() {
        return;
    }
    let filter = Filter::new(q, k);
    let found = if s.has_index() { look_up(s, q.len(), words, k, &ids, work) } else { None };
    let found = found.unwrap_or_else(|| {
        work.scanned += ids.len();
        ids.collect()
    });
    for (some_hits, some_plain, compared) in in_parts(&found, 50_000, |part| compare(s, q, limit, k, &filter, part)) {
        hits.extend(some_hits);
        plain.extend(some_plain);
        work.compared += compared;
    }
}

/// How many threads one search may use. Asking the system reads several files, so it is asked once.
static CORES: std::sync::OnceLock<usize> = std::sync::OnceLock::new();

/// For a program that runs many searches at once: each stays on its own thread. Call it before the first search.
pub fn stay_on_one_thread() {
    CORES.set(1).expect("no search has run yet");
}

/// Does the work on slices of the list, in the same order, on as many threads as there are cores. Each gets at least `fewest`. A browser has one.
pub fn in_parts<T: Sync, R: Send>(list: &[T], fewest: usize, work: impl Fn(&[T]) -> R + Sync) -> Vec<R> {
    let cores = *CORES.get_or_init(|| if cfg!(target_arch = "wasm32") { 1 } else { std::thread::available_parallelism().map_or(1, |n| n.get()) });
    let threads = cores.min(list.len() / fewest);
    if threads < 2 {
        return vec![work(list)];
    }
    let work = &work;
    std::thread::scope(|scope| {
        let running: Vec<_> = list.chunks(list.len().div_ceil(threads)).map(|part| scope.spawn(move || work(part))).collect();
        running.into_iter().map(|r| r.join().expect("a search does not fail")).collect()
    })
}

/// Compares the query with these complete sequences: the hits, the matches without ambiguity codes, and how many got past the filter.
fn compare<B: Deref<Target = [u8]>>(s: &Segment<B>, q: &[u8], limit: f64, k: usize, filter: &Filter, found: &[usize]) -> (Vec<Hit>, Vec<(usize, usize)>, usize) {
    let (mut hits, mut plain, mut compared) = (Vec::new(), Vec::new(), 0);
    let (pattern, mut t) = (Pattern::new(q), Vec::new());
    let plain_query = q.iter().all(|&m| dna::is_plain(m));
    let mut class = s.class_of(found.first().copied().unwrap_or(0));
    for (at, &id) in found.iter().enumerate() {
        if at % AHEAD == 0 {
            s.expect_bases(found[at..].iter().take(AHEAD).copied());
        }
        if !class.ids.contains(&id) {
            class = s.class_of(id);
        }
        let (packed, ambiguous) = (s.packed(class, id), s.is_ambiguous(id));
        if !ambiguous && !filter.may_match(packed, class.length) {
            continue;
        }
        compared += 1;
        if plain_query && !ambiguous {
            let Some(edits) = pattern.distance_packed(packed, class.length, k) else { continue };
            if edits as f64 <= limit * q.len().max(class.length) as f64 + 1e-9 {
                plain.push((edits, id));
            }
        } else {
            if !ambiguous && pattern.distance_packed(packed, class.length, k).is_none() {
                continue;
            }
            s.read(class, id, &mut t);
            if ambiguous && pattern.distance(&t, k).is_none() {
                continue;
            }
            let a = align(q, 0, &t, 0, 0, k).expect("the band holds this alignment");
            if within(&a, limit) {
                hits.push(Hit { id, open: 0, length: class.length, alignment: a });
            }
        }
    }
    (hits, plain, compared)
}

/// Sequences to start loading together.
const AHEAD: usize = 1024;

/// Candidates from the k + 1 rarest blocks. None if there are too few blocks, or if a scan is cheaper.
fn look_up<B: Deref<Target = [u8]>>(s: &Segment<B>, length: usize, words: &[Option<Vec<u32>>], k: usize, ids: &Range<usize>, work: &mut Work) -> Option<Vec<usize>> {
    let blocks = blocks_in(length.saturating_sub(k)); // the blocks that every target in range has
    let mut costs: Vec<(usize, Vec<Range<usize>>)> = Vec::new();
    let mut spelled = Vec::new();
    for b in 0..blocks {
        let near = (b * BLOCK).saturating_sub(k)..(b * BLOCK + k + 1).min(words.len());
        // A block that the query cannot spell out exactly is no use as proof.
        let Some(readings) = words[near].iter().map(|w| w.as_ref()).collect::<Option<Vec<_>>>() else { continue };
        let mut readings: Vec<u32> = readings.into_iter().flatten().copied().collect();
        readings.sort_unstable();
        readings.dedup();
        work.lookups += readings.len();
        spelled.push((b, readings));
    }
    s.expect(&spelled.iter().flat_map(|(b, r)| r.iter().map(|&w| entry(w, *b, ids.start))).collect::<Vec<_>>());
    for (b, readings) in spelled {
        let ranges: Vec<_> = readings.iter().map(|&w| s.seek(entry(w, b, ids.start))..s.seek(entry(w, b, ids.end - 1) + 1)).collect();
        costs.push((ranges.iter().map(|r| r.len()).sum(), ranges));
    }
    if costs.len() <= k {
        return None;
    }
    costs.sort_by_key(|c| c.0);
    costs.truncate(k + 1);
    // Aligning a candidate costs about as much as checking 20 packed sequences.
    if costs.iter().map(|c| c.0).sum::<usize>() > ids.len() / 20 + 1000 {
        return None;
    }
    s.expect_postings(costs.iter().flat_map(|c| c.1.iter().cloned()));
    let mut found: Vec<usize> = costs.into_iter().flat_map(|c| c.1).flat_map(|at| s.postings(at)).map(|p| p.1).collect();
    found.extend(s.unindexed.iter().map(|&id| id as usize).filter(|id| ids.contains(id)));
    found.sort_unstable();
    found.dedup();
    Some(found)
}

/// A quick check on packed bases. k edits leave all but k of a target's 8-base pieces somewhere in the query, at most k places off.
/// Most sequences of other species keep too few, and are not compared any further.
struct Filter {
    places: Vec<u64>, // for each 8 bases, the pieces of a target that may hold them, one bit each
    k: usize,
    usable: bool, // false if the query holds 8 bases with too many readings
}

const PIECE: usize = 8;

impl Filter {
    fn new(q: &[u8], k: usize) -> Self {
        let mut places = vec![0u64; 1 << (2 * PIECE)];
        let mut usable = true;
        for (at, w) in q.windows(PIECE).enumerate() {
            let Some(readings) = dna::words(w) else { usable = false; break };
            let pieces = at.saturating_sub(k).div_ceil(PIECE)..=((at + k) / PIECE).min(63);
            let bits = pieces.fold(0, |bits, piece| bits | 1 << piece);
            readings.iter().for_each(|&w| places[w as usize] |= bits);
        }
        Filter { places, k, usable }
    }

    #[inline]
    fn may_match(&self, packed: &[u8], length: usize) -> bool {
        let pieces = (length / PIECE).min(64);
        let need = pieces.saturating_sub(self.k);
        if need == 0 || !self.usable {
            return true;
        }
        let kept: u64 = packed.chunks_exact(2).take(pieces).enumerate()
            .map(|(piece, b)| self.places[u16::from_be_bytes([b[0], b[1]]) as usize] >> piece & 1).sum();
        kept as usize >= need
    }
}

/// A match with an open end, or of a query with one, that is not lined up yet, and the band that holds its alignment.
struct CutShort {
    edits: usize,
    ends: (usize, usize), // in the query and in the match
    id: usize,
    center: i64,
    k: usize,
}

/// Whether an overlap with these edits that ends here is `within` the limit and long enough. None if that depends on where it starts.
fn reaches((edits, q_end, t_end): (usize, usize, usize), limit: f64) -> Option<bool> {
    // Without edits it would start on the diagonal where it ends, and each edit moves the start by one at most.
    let (diagonal, edits) = (t_end as i64 - q_end as i64, edits as i64);
    let span = |d: i64| (q_end as i64 - (-d).max(0)).max(t_end as i64 - d.max(0));
    let (low, high) = (diagonal - edits, diagonal + edits);
    let enough = |span: i64| span >= MIN_OVERLAP as i64 && edits as f64 <= limit * span as f64 + 1e-9;
    match (enough(span(low).min(span(high))), enough(span(0i64.clamp(low, high)))) {
        (true, _) => Some(true),
        (_, false) => Some(false),
        _ => None,
    }
}

/// Matches that only need lining up if they are among the closest go to `cut_short`.
#[allow(clippy::too_many_arguments)]
fn partial<B: Deref<Target = [u8]> + Sync>(s: &Segment<B>, q: &[u8], [q_open, overruns]: [u8; 2], words: &[Option<Vec<u32>>], limit: f64, hits: &mut Vec<Hit>, cut_short: &mut Vec<CutShort>, work: &mut Work) {
    let first = if q_open | overruns == 0 { s.complete } else { 0 };
    if first == s.len || !s.has_index() {
        return;
    }
    let keys: Vec<u64> = words.iter().flatten().flatten().map(|&w| entry(w, 0, 0)).collect();
    s.expect(&keys);
    s.expect_postings(keys.iter().map(|key| s.seek(*key)..s.seek(key | ((1 << 32) - 1))));
    let mut shared: Vec<(usize, i64)> = Vec::new(); // sequence, and target position minus query position
    for (at, readings) in words.iter().enumerate() {
        for &w in readings.iter().flatten() {
            let (mut p, end) = (s.seek(entry(w, 0, 0)), s.seek(entry(w, 63, (1 << 26) - 1) + 1));
            work.lookups += 1;
            'more: while p < end {
                for (b, id) in s.postings(p..end) {
                    if id < first {
                        p = s.seek(entry(w, b, first)); // skip the complete sequences under this block
                        continue 'more;
                    }
                    shared.push((id, (b * BLOCK) as i64 - at as i64));
                }
                break;
            }
        }
    }
    shared.sort_unstable();
    let groups: Vec<_> = shared.chunk_by(|a, b| a.0 == b.0).collect();
    for (some_hits, some_cut_short, compared) in in_parts(&groups, 5_000, |part| compare_shared(s, q, [q_open, overruns], limit, part)) {
        hits.extend(some_hits);
        cut_short.extend(some_cut_short);
        work.compared += compared;
    }
}

/// Compares the query with sequences that share blocks with it. Each group holds the places of one sequence's shared blocks, as `partial` lists them.
fn compare_shared<B: Deref<Target = [u8]>>(s: &Segment<B>, q: &[u8], [q_open, overruns]: [u8; 2], limit: f64, groups: &[&[(usize, i64)]]) -> (Vec<Hit>, Vec<CutShort>, usize) {
    let (mut hits, mut cut_short, mut compared) = (Vec::new(), Vec::new(), 0);
    let (n, mut t) = (q.len() as i64, Vec::new());
    let pattern = Pattern::new(q);
    let plain_query = q.iter().all(|&m| dna::is_plain(m));
    let mut bands = Vec::new();
    for (at, group) in groups.iter().enumerate() {
        if at % AHEAD == 0 {
            s.expect_bases(groups[at..].iter().take(AHEAD).map(|g| g[0].0));
        }
        let id = group[0].0;
        let class = s.class_of(id);
        let (m, open, q_open) = (class.length as i64, class.open | overruns, free_ends(q_open, class.open));
        let k = edits_allowed(q.len().min(class.length), limit) as i64;
        bands.clear();
        for run in group.chunk_by(|a, b| b.1 - a.1 <= k) {
            let (low, high) = (run[0].1, run[run.len() - 1].1);
            let center = (low + high) / 2;
            let (start, end) = (center.max(0), m.min(n + center));
            // Ends that are closed on both sides must line up.
            let lines_up = |diagonal: i64| (low - k..=high + k).contains(&diagonal);
            if end - start < MIN_OVERLAP as i64
                || ((q_open | open) & LEFT_OPEN == 0 && !lines_up(0))
                || ((q_open | open) & RIGHT_OPEN == 0 && !lines_up(m - n))
            {
                continue;
            }
            let whole = (end as usize / BLOCK).min(blocks_in(class.length)) as i64 - (start + BLOCK as i64 - 1) / BLOCK as i64;
            if (run.len() as i64) < whole - k - 1 {
                continue;
            }
            bands.push((center, (k + (high - low + 1) / 2) as usize));
        }
        compared += bands.len();
        if plain_query && bands.iter().all(|b| b.1 <= WIDEST) && !s.is_ambiguous(id) {
            // Counting the edits is many times faster than lining up, and settles nearly every sequence.
            let packed = s.packed(class, id);
            let (mut near, mut unsure) = (Vec::new(), false);
            for &(center, k) in &bands {
                let Some(end) = pattern.overlap(q_open, packed, class.length, open, center, k) else { continue };
                match reaches(end, limit) {
                    Some(true) => near.push(CutShort { edits: end.0, ends: (end.1, end.2), id, center, k }),
                    Some(false) => {}
                    None => unsure = true,
                }
            }
            if !unsure && near.len() < 2 {
                cut_short.append(&mut near);
                continue;
            }
        }
        let mut best: Option<Alignment> = None;
        if !bands.is_empty() {
            s.read(class, id, &mut t);
        }
        for &(center, k) in &bands {
            let Some(a) = align(q, q_open, &t, open, center, k) else { continue };
            if a.span() >= MIN_OVERLAP && within(&a, limit) && best.as_ref().is_none_or(|b| (a.edits, b.span()) < (b.edits, a.span())) {
                best = Some(a);
            }
        }
        if let Some(alignment) = best {
            hits.push(Hit { id, open: class.open, length: class.length, alignment });
        }
    }
    (hits, cut_short, compared)
}

#[cfg(test)]
mod tests {
    use super::in_parts;

    #[test]
    fn a_list_worked_on_in_parts_keeps_its_order_and_loses_nothing() {
        for length in [0, 1, 9, 10, 11, 1001] {
            let list: Vec<usize> = (0..length).collect();
            let together: Vec<usize> = in_parts(&list, 5, |part| part.to_vec()).into_iter().flatten().collect();
            assert_eq!(together, list);
        }
    }
}
