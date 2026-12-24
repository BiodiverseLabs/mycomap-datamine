//! Edit distance inside a band of diagonals, with free overhangs at edges where a sequence simply stops.

/// Which ends of a sequence are open, meaning the read stopped before the ITS boundary.
pub const LEFT_OPEN: u8 = 1;
pub const RIGHT_OPEN: u8 = 2;

const FAR: u16 = u16::MAX / 2;

/// Most edits that `Pattern` counts in one 64-bit word, and in one of 128 bits.
pub const QUICK: usize = 31;
pub const WIDEST: usize = 63;

/// Edits between two complete sequences if there are at most `k`. Codes that share a base count as equal.
pub fn distance(q: &[u8], t: &[u8], k: usize) -> Option<usize> {
    let (n, m) = (q.len(), t.len());
    if n.abs_diff(m) > k {
        return None;
    }
    // row[x] is the cost at diagonal x - k, where a diagonal is target position minus query position.
    let width = 2 * k + 1;
    let mut row = vec![FAR; width + 2];
    for x in k..width {
        row[x + 1] = (x - k) as u16;
    }
    for i in 1..=n {
        let mut best = FAR;
        for x in 0..width {
            let j = (i + x).wrapping_sub(k);
            let cost = if j > m {
                FAR // also catches j < 0, which wraps around
            } else if j == 0 {
                i as u16
            } else {
                let step = u16::from(q[i - 1] & t[j - 1] == 0);
                (row[x + 1] + step).min(row[x + 2] + 1).min(row[x] + 1)
            };
            row[x + 1] = cost;
            best = best.min(cost);
        }
        if best as usize > k {
            return None;
        }
        row[0] = FAR;
    }
    let cost = row[m + k - n + 1] as usize;
    (cost <= k).then_some(cost)
}

/// A query prepared for comparing with many sequences: which positions allow each base, as bits.
pub struct Pattern<'a> {
    q: &'a [u8],
    allows: [Vec<u64>; 4], // with a spare word before the first base and two after the last
}

impl<'a> Pattern<'a> {
    pub fn new(q: &'a [u8]) -> Self {
        let mut allows: [Vec<u64>; 4] = std::array::from_fn(|_| vec![0; q.len() / 64 + 4]);
        for (i, &m) in q.iter().enumerate() {
            for (b, bits) in allows.iter_mut().enumerate() {
                bits[i / 64 + 1] |= (m as u64 >> b & 1) << (i % 64);
            }
        }
        Pattern { q, allows }
    }

    /// Which of the 64 positions from `start` allow the target's base. `start` may lie up to 64 before the query.
    #[inline(always)]
    fn slice(&self, start: i64, base: usize) -> u64 {
        if start < -64 {
            return 0;
        }
        let at = (start + 64) as usize;
        let bits = &self.allows[base];
        if at / 64 + 1 >= bits.len() {
            return 0;
        }
        bits[at / 64] >> (at % 64) | (bits[at / 64 + 1] << 1) << (63 - at % 64)
    }

    /// The same for 128 positions.
    #[inline(always)]
    fn slice_wide(&self, start: i64, base: usize) -> u128 {
        self.slice(start, base) as u128 | (self.slice(start + 64, base) as u128) << 64
    }

    /// Same answer as `distance`. Computes the whole band one target base at a time (Hyyro 2003) while it fits in 64 bits, or in 128,
    /// which takes about twice as long.
    pub fn distance(&self, t: &[u8], k: usize) -> Option<usize> {
        if k > WIDEST || self.q.len() <= k {
            return distance(self.q, t, k);
        }
        let bases = |i: usize| (0..4).filter(move |b| t[i] >> b & 1 == 1);
        if k <= QUICK {
            self.band(t.len(), k, |start, i| bases(i).fold(0, |same, b| same | self.slice(start, b)))
        } else {
            self.band_wide(t.len(), k, |start, i| bases(i).fold(0, |same, b| same | self.slice_wide(start, b)))
        }
    }

    /// The same for a target of `m` plain bases packed four to a byte, as a segment stores them.
    pub fn distance_packed(&self, packed: &[u8], m: usize, k: usize) -> Option<usize> {
        let base = |i: usize| (packed[i / 4] >> (6 - i % 4 * 2) & 3) as usize;
        if k > WIDEST || self.q.len() <= k {
            let t: Vec<u8> = (0..m).map(|i| 1 << base(i)).collect();
            return distance(self.q, &t, k);
        }
        if k <= QUICK { self.band(m, k, |start, i| self.slice(start, base(i))) } else { self.band_wide(m, k, |start, i| self.slice_wide(start, base(i))) }
    }

    /// The edits and the end that `align` would find, as (edits, q_end, t_end), many times faster and without the alignment.
    /// For a target of `m` plain bases packed four to a byte. `k` can be at most `WIDEST`.
    pub fn overlap(&self, q_open: u8, packed: &[u8], m: usize, t_open: u8, center: i64, k: usize) -> Option<(usize, usize, usize)> {
        if k <= QUICK { self.overlap_narrow(q_open, packed, m, t_open, center, k) } else { self.overlap_wide(q_open, packed, m, t_open, center, k) }
    }
}

/// The two ways to compute a band, for a word of either size.
macro_rules! bands {
    ($word:ty, $slice:ident, $band:ident, $overlap:ident) => {
        impl Pattern<'_> {
            #[inline(always)]
            fn $band(&self, m: usize, k: usize, same: impl Fn(i64, usize) -> $word) -> Option<usize> {
                const TOP: usize = <$word>::BITS as usize - 1; // the highest bit
                let n = self.q.len();
                if n.abs_diff(m) > k {
                    return None;
                }
                let (mut plus, mut minus) = (<$word>::MAX << (TOP - k), 0 as $word); // where the cost rises or falls by one down the band
                let mut cost = k as i64;
                let hopeless = 2 * k as i64 + m as i64 - n as i64; // the last row can still take this much back
                let mut last_row = (1 as $word) << (TOP - 1);
                for i in 0..m {
                    let same = same(i as i64 + k as i64 - TOP as i64, i);
                    let level = ((same & plus).wrapping_add(plus) ^ plus) | same | minus;
                    let up = minus | !(level | plus);
                    let down = level & plus;
                    if i < n - k {
                        cost += i64::from(level >> TOP == 0);
                        if cost > hopeless {
                            return None;
                        }
                    } else {
                        cost += i64::from(up & last_row != 0) - i64::from(down & last_row != 0);
                        last_row >>= 1;
                    }
                    plus = down | !(level >> 1 | up);
                    minus = level >> 1 & up;
                }
                (cost <= k as i64).then_some(cost as usize)
            }

            #[allow(clippy::unnecessary_cast)]
            fn $overlap(&self, q_open: u8, packed: &[u8], m: usize, t_open: u8, center: i64, k: usize) -> Option<(usize, usize, usize)> {
                const TOP: i64 = <$word>::BITS as i64 - 1; // the highest bit
                debug_assert!(k as i64 <= TOP / 2);
                let (n, m, k) = (self.q.len() as i64, m as i64, k as i64);
                let (low, high) = (center - k, center + k); // the band's diagonals, target position minus query position
                // An alignment starts at both beginnings, or along the beginning of one sequence if the other's left end is open.
                if (high < 0 && t_open & LEFT_OPEN == 0) || (low > 0 && q_open & LEFT_OPEN == 0) {
                    return None;
                }
                // The highest bit is the band's lowest diagonal, so the furthest row of the query. Each column moves the word one row down.
                let band = <$word>::MAX << (TOP - 2 * k);
                // Bits of the query's rows after `row`, when the highest bit stands for row `last`.
                let after = |row: i64, last: i64| match last - row {
                    ..=0 => 0,
                    1..=TOP => <$word>::MAX << (TOP + 1 - (last - row)),
                    _ => <$word>::MAX,
                };
                let mut plus = if t_open & LEFT_OPEN == 0 { after(0, 1 - low) } else { 0 };
                let mut minus: $word = 0;
                let mut cost = if t_open & LEFT_OPEN == 0 { (-low).max(0) } else { 0 }; // on the lowest diagonal
                let (mut best, mut row_n) = ((i64::MAX, 0, 0), None);
                if q_open & RIGHT_OPEN != 0 && (low..=high).contains(&-n) {
                    let here = if t_open & LEFT_OPEN == 0 { n } else { 0 };
                    row_n = Some(here);
                    best = (here, n, 0);
                }
                for j in 1..=m {
                    let last = j - low;
                    let i = (j - 1) as usize;
                    let mut same = self.$slice(last - TOP - 1, (packed[i / 4] >> (6 - i % 4 * 2) & 3) as usize);
                    if q_open & LEFT_OPEN != 0 {
                        same |= !after(0, last); // no cost for the target's bases before the query
                    }
                    same &= band;
                    let level = ((same & plus).wrapping_add(plus) ^ plus) | same | minus;
                    let up = minus | !(level | plus);
                    let down = level & plus;
                    cost += i64::from(level >> TOP == 0);
                    if q_open & RIGHT_OPEN != 0 && (low..=high).contains(&(j - n)) {
                        let bit = TOP - (last - n);
                        let here = match row_n {
                            Some(before) => before + (up >> bit & 1) as i64 - (down >> bit & 1) as i64,
                            None => cost, // the query's last row enters the band on its lowest diagonal
                        };
                        row_n = Some(here);
                        if here <= best.0 {
                            best = (here, n, j);
                        }
                    }
                    plus = down | !(level >> 1 | up);
                    minus = level >> 1 & up & band;
                }
                // Up the last column. The word already stands one row further down.
                let mut here = cost;
                for (row, bit) in ((m - high).max(0)..=m - low).rev().zip((0..TOP).rev()) {
                    if row <= n && (t_open & RIGHT_OPEN != 0 || row == n) && (here < best.0 || here == best.0 && (row, m) >= (best.1, best.2)) {
                        best = (here, row, m);
                    }
                    here += (minus >> bit & 1) as i64 - (plus >> bit & 1) as i64;
                }
                (best.0 != i64::MAX).then_some((best.0 as usize, best.1 as usize, best.2 as usize))
            }
        }
    };
}
bands!(u64, slice, band, overlap_narrow);
bands!(u128, slice_wide, band_wide, overlap_wide);

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Op {
    Same,
    Compatible, // an ambiguity code that allows the other base
    Changed,
    OnlyQuery,
    OnlyTarget,
}

#[derive(Clone, Debug)]
pub struct Alignment {
    pub edits: usize,
    pub compatible: usize,
    pub q_start: usize,
    pub t_start: usize,
    pub q_end: usize,
    pub t_end: usize,
    pub ops: Vec<Op>,
}

impl Alignment {
    /// Length of the longer sequence inside the overlap: the base for "percent different".
    pub fn span(&self) -> usize {
        (self.q_end - self.q_start).max(self.t_end - self.t_start)
    }
}

/// Best alignment that stays within `k` diagonals of `center`. An overhang past an open end costs nothing.
pub fn align(q: &[u8], q_open: u8, t: &[u8], t_open: u8, center: i64, k: usize) -> Option<Alignment> {
    let (n, m, width) = (q.len(), t.len(), 2 * k + 1);
    let column = |i: usize, x: usize| i as i64 + center + x as i64 - k as i64;
    let mut cost = vec![FAR; (n + 1) * (width + 1)];
    let at = |i: usize, x: usize| i * (width + 1) + x;
    let get = |cost: &[u16], i: usize, x: usize| if x < width { cost[at(i, x)] } else { FAR };
    for i in 0..=n {
        for x in 0..width {
            let j = column(i, x);
            if j < 0 || j > m as i64 {
                continue;
            }
            let j = j as usize;
            let mut best = FAR;
            if (i == 0 && j == 0) || (i == 0 && q_open & LEFT_OPEN != 0) || (j == 0 && t_open & LEFT_OPEN != 0) {
                best = 0;
            }
            if i > 0 && j > 0 {
                best = best.min(cost[at(i - 1, x)] + u16::from(q[i - 1] & t[j - 1] == 0));
            }
            if i > 0 {
                best = best.min(get(&cost, i - 1, x + 1) + 1);
            }
            if x > 0 && j > 0 {
                best = best.min(cost[at(i, x - 1)] + 1);
            }
            cost[at(i, x)] = best;
        }
    }
    let mut end = (FAR, 0, 0);
    for i in 0..=n {
        for x in 0..width {
            let j = column(i, x);
            if j < 0 || j > m as i64 {
                continue;
            }
            let j = j as usize;
            let stops = (i == n && j == m) || (i == n && q_open & RIGHT_OPEN != 0) || (j == m && t_open & RIGHT_OPEN != 0);
            // On a tie the later end wins, which gives the longer overlap.
            if stops && cost[at(i, x)] <= end.0 {
                end = (cost[at(i, x)], i, x);
            }
        }
    }
    let (edits, mut i, mut x) = end;
    if edits >= FAR {
        return None;
    }
    let (q_end, t_end) = (i, column(i, x) as usize);
    let (mut ops, mut compatible) = (Vec::with_capacity(q_end + k), 0);
    loop {
        let j = column(i, x) as usize;
        let here = cost[at(i, x)];
        if i > 0 && j > 0 {
            let differs = q[i - 1] & t[j - 1] == 0;
            if cost[at(i - 1, x)] + u16::from(differs) == here {
                ops.push(if differs {
                    Op::Changed
                } else if q[i - 1] == t[j - 1] && crate::dna::is_plain(q[i - 1]) {
                    Op::Same
                } else {
                    compatible += 1;
                    Op::Compatible
                });
                i -= 1;
                continue;
            }
        }
        if i > 0 && get(&cost, i - 1, x + 1) + 1 == here {
            ops.push(Op::OnlyQuery);
            i -= 1;
            x += 1;
        } else if x > 0 && j > 0 && cost[at(i, x - 1)] + 1 == here {
            ops.push(Op::OnlyTarget);
            x -= 1;
        } else {
            break; // a start cell, whose cost is zero
        }
    }
    ops.reverse();
    Some(Alignment { edits: edits as usize, compatible, q_start: i, t_start: column(i, x) as usize, q_end, t_end, ops })
}

/// How far a path with few edits can get. Along a diagonal the edits up to a place never fall, so the furthest row reached with each number of
/// edits says what every place costs, without a table of all places.
pub(crate) struct Waves {
    width: usize,
    reach: Vec<i32>, // by edits and diagonal, with an empty diagonal on both sides
}

impl Waves {
    /// Up to `edits`, inside the band that `align` uses.
    pub(crate) fn new(q: &[u8], q_open: u8, t: &[u8], t_open: u8, center: i64, k: usize, edits: usize) -> Self {
        const NEVER: i32 = -2; // still below every row after one step more
        let (n, m, width) = (q.len() as i32, t.len() as i32, 2 * k + 3);
        let mut reach = vec![NEVER; (edits + 1) * width];
        for d in 0..=edits {
            for x in 1..width - 1 {
                let diagonal = (center + x as i64 - 1 - k as i64) as i32; // target position minus query position
                let mut i = if d == 0 {
                    let free = diagonal == 0 || (if diagonal > 0 { q_open } else { t_open }) & LEFT_OPEN != 0;
                    let start = (-diagonal).max(0);
                    if free && start <= n && diagonal <= m { start } else { NEVER }
                } else {
                    let before = &reach[(d - 1) * width..];
                    let furthest = [(before[x], 1), (before[x + 1], 1), (before[x - 1], 0)].into_iter().filter(|b| b.0 >= 0).map(|b| b.0 + b.1).max();
                    furthest.map_or(NEVER, |i| i.min(n).min(m - diagonal))
                };
                if i >= 0 {
                    while i < n && i + diagonal < m && q[i as usize] & t[(i + diagonal) as usize] != 0 {
                        i += 1;
                    }
                }
                reach[d * width + x] = i;
            }
        }
        Waves { width, reach }
    }

    /// Whether at most `edits` lead to this row of a diagonal, counted from the band's lowest. The place must lie inside both sequences.
    #[inline]
    pub(crate) fn within(&self, edits: usize, i: usize, x: i64) -> bool {
        self.reach[edits * self.width + (x + 1) as usize] >= i as i32
    }
}

/// What a step over these two bases is.
pub(crate) fn both(b: u8, c: u8) -> Op {
    if b & c == 0 { Op::Changed } else if b == c && crate::dna::is_plain(b) { Op::Same } else { Op::Compatible }
}

/// The alignment that `align` finds, many times faster, when its edits and its end (in the query and in the target) are known.
#[allow(clippy::too_many_arguments)]
pub fn align_to(q: &[u8], q_open: u8, t: &[u8], t_open: u8, center: i64, k: usize, (edits, q_end, t_end): (usize, usize, usize)) -> Alignment {
    let waves = Waves::new(q, q_open, t, t_open, center, k, edits);
    let (mut i, mut j, mut left) = (q_end, t_end, edits);
    let mut x = t_end as i64 - q_end as i64 - center + k as i64;
    let mut ops = Vec::with_capacity(q_end + k);
    loop {
        // The same order of choices as in `align`.
        if i > 0 && j > 0 && (q[i - 1] & t[j - 1] != 0 || left > 0 && waves.within(left - 1, i - 1, x)) {
            let op = both(q[i - 1], t[j - 1]);
            left -= usize::from(op == Op::Changed);
            ops.push(op);
            (i, j) = (i - 1, j - 1);
        } else if left > 0 && i > 0 && waves.within(left - 1, i - 1, x + 1) {
            ops.push(Op::OnlyQuery);
            (i, x, left) = (i - 1, x + 1, left - 1);
        } else if left > 0 && j > 0 && waves.within(left - 1, i, x - 1) {
            ops.push(Op::OnlyTarget);
            (j, x, left) = (j - 1, x - 1, left - 1);
        } else {
            break;
        }
    }
    ops.reverse();
    let compatible = ops.iter().filter(|o| **o == Op::Compatible).count();
    Alignment { edits, compatible, q_start: i, t_start: j, q_end, t_end, ops }
}
