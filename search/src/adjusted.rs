//! Adjusted identity: how alike two lined-up sequences are, leaving out differences that sequencing makes easily.
//!
//! This follows the default rules of the Python package adjusted-identity 0.2.11 by Josh Walker
//! (https://github.com/joshuaowalker/adjusted-identity), which describes MycoBLAST's method, developed by Stephen Russell and Mycota Lab.
//! `tests/test_adjusted.py` checks this against the package. Its copyright notice is in `NOTICE`, beside `Cargo.toml`.
//!
//! - Only the stretch between the first and the last place where both sequences have a base is scored.
//! - One base, or a pair of bases, repeated more often in one sequence than in the other costs nothing, and is not a scored place.
//! - Any other gap is one difference at one scored place, however long it is.
//! - Codes that share a base are the same.

use crate::align::{Alignment, Op};

pub struct Adjusted {
    pub edits: usize,
    /// Places scored: the base for "percent identical".
    pub scored: usize,
    /// For each step of the alignment, whether it is a difference that counts. As many are true as there are `edits`.
    pub counts: Vec<bool>,
}

impl Adjusted {
    /// Whether at most this share of the scored places differs.
    pub fn within(&self, limit: f64) -> bool {
        self.edits as f64 <= limit * self.scored as f64 + 1e-9
    }
}

/// Longest unit whose repeats are free.
const UNIT: usize = 2;

fn fits(a: &[u8], b: &[u8]) -> bool {
    a.iter().zip(b).all(|(x, y)| x & y != 0)
}

/// How many bases at the start of `piece`, or at its end, repeat the matching bases beside it. `beside` runs toward the piece on its left,
/// and away from it on its right.
fn repeats(piece: &[u8], beside: &[u8], at_end: bool) -> usize {
    for n in (1..=beside.len().min(UNIT)).rev() {
        let mut unit = if at_end { &beside[..n] } else { &beside[beside.len() - n..] };
        if unit.iter().all(|b| *b == unit[0]) {
            unit = &unit[..1];
        }
        let units = if at_end { piece.rchunks_exact(unit.len()).take_while(|c| fits(c, unit)).count() } else { piece.chunks_exact(unit.len()).take_while(|c| fits(c, unit)).count() };
        if units > 0 {
            return units * unit.len();
        }
    }
    0
}

/// What is left of a piece without the repeats of the bases on either side.
fn core<'a>(piece: &'a [u8], left: &[u8], right: &[u8]) -> &'a [u8] {
    let rest = &piece[repeats(piece, left, false)..];
    &rest[..rest.len() - repeats(rest, right, true)]
}

/// Differences and scored places where the sequences hold `a` and `b` between two stretches that match.
fn score(a: &[u8], b: &[u8]) -> (usize, usize) {
    match (a.len(), b.len()) {
        (0, 0) => (0, 0),
        (0, _) | (_, 0) => (1, 1),
        (n, m) => {
            let gap = usize::from(n != m);
            (a.iter().zip(b).filter(|(x, y)| *x & *y == 0).count() + gap, n.min(m) + gap)
        }
    }
}

/// Lines the same stretch up again with the same number of edits and the fewest separate gaps. A gap counts once, so one that `align`
/// happened to scatter over chance matches would count several times.
fn gather(q: &[u8], t: &[u8], a: &mut Alignment) {
    let gap = |o: &Op| matches!(o, Op::OnlyQuery | Op::OnlyTarget);
    if a.ops.chunk_by(|x, y| x == y).filter(|run| gap(&run[0])).count() < 2 {
        return;
    }
    let (q, t) = (&q[a.q_start..a.q_end], &t[a.t_start..a.t_end]);
    // A path with these edits stays this close to the diagonal.
    let (n, m, k) = (q.len(), t.len(), a.edits);
    let width = 2 * k + 1;
    const EDIT: u32 = 1 << 12; // more than there can be gaps
    const FAR: u32 = u32::MAX / 2;
    // By place and last step: 0 both, 1 only the query, 2 only the target. `from` is the step before.
    let at = |i: usize, x: usize, step: usize| (i * width + x) * 3 + step;
    let mut cost = vec![FAR; (n + 1) * width * 3];
    let mut from = vec![0u8; cost.len()];
    cost[at(0, k, 0)] = 0;
    let best = |cost: &[u32], i: usize, x: usize, extra: [u32; 3]| (0..3).map(|s| (cost[at(i, x, s)] + extra[s], s as u8)).min().expect("three steps");
    for i in 0..=n {
        for x in 0..width {
            let j = i as i64 + x as i64 - k as i64;
            if j < 0 || j > m as i64 {
                continue;
            }
            let j = j as usize;
            if i > 0 && j > 0 {
                let (c, s) = best(&cost, i - 1, x, [0; 3]);
                let c = c + if q[i - 1] & t[j - 1] == 0 { EDIT } else { 0 };
                if c < FAR { (cost[at(i, x, 0)], from[at(i, x, 0)]) = (c, s) }
            }
            if i > 0 && x + 1 < width {
                let (c, s) = best(&cost, i - 1, x + 1, [EDIT + 1, EDIT, EDIT + 1]);
                if c < FAR { (cost[at(i, x, 1)], from[at(i, x, 1)]) = (c, s) }
            }
            if j > 0 && x > 0 {
                let (c, s) = best(&cost, i, x - 1, [EDIT + 1, EDIT + 1, EDIT]);
                if c < FAR { (cost[at(i, x, 2)], from[at(i, x, 2)]) = (c, s) }
            }
        }
    }
    let (mut i, mut x) = (n, m + k - n);
    let mut step = best(&cost, i, x, [0; 3]).1 as usize;
    let mut ops = Vec::with_capacity(a.ops.len());
    while (i, x) != (0, k) {
        let before = from[at(i, x, step)] as usize;
        let j = i + x - k;
        match step {
            0 => {
                let (b, c) = (q[i - 1], t[j - 1]);
                ops.push(if b & c == 0 { Op::Changed } else if b == c && crate::dna::is_plain(b) { Op::Same } else { Op::Compatible });
                i -= 1;
            }
            1 => { ops.push(Op::OnlyQuery); i -= 1; x += 1 }
            _ => { ops.push(Op::OnlyTarget); x -= 1 }
        }
        step = before;
    }
    ops.reverse();
    a.compatible = ops.iter().filter(|o| **o == Op::Compatible).count();
    a.ops = ops;
}

/// Scores an alignment, after putting together what its gaps can share.
pub fn adjust(q: &[u8], t: &[u8], a: &mut Alignment) -> Adjusted {
    gather(q, t, a);
    score_ops(q, t, a)
}

fn score_ops(q: &[u8], t: &[u8], a: &Alignment) -> Adjusted {
    let ops = &a.ops;
    let mut counts = vec![false; ops.len()];
    let both = |o: &Op| !matches!(o, Op::OnlyQuery | Op::OnlyTarget);
    let Some(first) = ops.iter().position(both) else { return Adjusted { edits: 0, scored: 0, counts } };
    let end = ops.iter().rposition(both).expect("there is a first one") + 1;
    let alike = |o: &Op| matches!(o, Op::Same | Op::Compatible);
    // Where each step starts in both sequences.
    let (mut i, mut j) = (a.q_start, a.t_start);
    let mut at = Vec::with_capacity(ops.len() + 1);
    for o in ops {
        at.push((i, j));
        i += usize::from(*o != Op::OnlyTarget);
        j += usize::from(*o != Op::OnlyQuery);
    }
    at.push((i, j));
    // The bases beside a gap or a change are a repeat's unit only where both sequences have the same letter.
    let same = |x: usize| alike(&ops[x]) && q[at[x].0] == t[at[x].1];
    let (mut edits, mut scored, mut x) = (0, 0, first);
    while x < end {
        if alike(&ops[x]) {
            scored += 1;
            x += 1;
            continue;
        }
        let from = x;
        while x < end && !alike(&ops[x]) {
            x += 1;
        }
        let before = (first..from).rev().take(UNIT).take_while(|x| same(*x)).count();
        let after = (x..end).take(UNIT).take_while(|x| same(*x)).count();
        let (left, right) = (&q[at[from].0 - before..at[from].0], &q[at[x].0..at[x].0 + after]);
        let (e, s) = score(core(&q[at[from].0..at[x].0], left, right), core(&t[at[from].1..at[x].1], left, right));
        edits += e;
        scored += s;
        // Which steps to show as the differences: changed bases first, then the start of the gap.
        let changed = (from..x).filter(|x| ops[*x] == Op::Changed);
        let gaps = (from..x).filter(|x| ops[*x] != Op::Changed);
        changed.chain(gaps).take(e).for_each(|x| counts[x] = true);
    }
    Adjusted { edits, scored, counts }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{align::align, dna};

    /// Differences and scored places, as the package has them for the same two sequences.
    fn of(q: &str, t: &str) -> (usize, usize) {
        let (q, t) = (dna::parse(q.as_bytes()).unwrap(), dna::parse(t.as_bytes()).unwrap());
        let mut a = align(&q, 0, &t, 0, 0, 30).unwrap();
        let score = adjust(&q, &t, &mut a);
        assert_eq!(score.counts.iter().filter(|c| **c).count(), score.edits, "as many steps are marked as differences count");
        (score.edits, score.scored)
    }

    #[test]
    fn repeats_are_free_and_a_gap_counts_once() {
        assert_eq!(of("GCTAGCAATCG", "GCTAGCAATCG"), (0, 11));
        assert_eq!(of("GCTAGCAAATCG", "GCTAGCAAAAAATCG"), (0, 12), "a run of one base");
        assert_eq!(of("GCCATATGGC", "GCCATATATATGGC"), (0, 10), "a repeated pair");
        assert_eq!(of("GCTAGCTACCG", "GCTAGCTGGATTCAGACCG").0, 1, "a gap of 8 bases");
        assert_eq!(of("GCTAGCAATCG", "GCTAGYAATCG"), (0, 11), "Y can be C");
    }

    #[test]
    fn a_changed_base_counts_unless_it_only_moves_the_border_of_two_runs() {
        assert_eq!(of("GCTAGCAGTCG", "GCTAGCTGTCG"), (1, 11));
        assert_eq!(of("GCTAAAGGTCG", "GCTAAGGGTCG"), (0, 10), "AAAGG against AAGGG");
    }

    #[test]
    fn what_hangs_over_an_end_is_not_scored() {
        assert_eq!(of("TTTGCTAGCACTCG", "GCTAGCACTCG"), (0, 11));
    }
}
