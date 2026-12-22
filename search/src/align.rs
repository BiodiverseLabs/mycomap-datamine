//! Edit distance inside a band of diagonals, with free overhangs at edges where a sequence simply stops.

/// Which ends of a sequence are open, meaning the read stopped before the ITS boundary.
pub const LEFT_OPEN: u8 = 1;
pub const RIGHT_OPEN: u8 = 2;

const FAR: u16 = u16::MAX / 2;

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
    allows: [Vec<u64>; 4],
}

impl<'a> Pattern<'a> {
    pub fn new(q: &'a [u8]) -> Self {
        // One spare word at the end lets `slice` read past the last base.
        let mut allows: [Vec<u64>; 4] = std::array::from_fn(|_| vec![0; q.len() / 64 + 2]);
        for (i, &m) in q.iter().enumerate() {
            for (b, bits) in allows.iter_mut().enumerate() {
                bits[i / 64] |= (m as u64 >> b & 1) << (i % 64);
            }
        }
        Pattern { q, allows }
    }

    /// 64 positions from `start`, which may lie before the query.
    fn slice(&self, start: i64, target: u8) -> u64 {
        let mut out = 0;
        for (_, bits) in self.allows.iter().enumerate().filter(|(b, _)| target >> b & 1 == 1) {
            out |= if start < 0 {
                bits[0] << -start
            } else {
                let (word, shift) = (start as usize / 64, start as u32 % 64);
                let get = |w: usize| bits.get(w).copied().unwrap_or(0);
                get(word) >> shift | (get(word + 1) << 1) << (63 - shift)
            };
        }
        out
    }

    /// Same answer as `distance`. Computes the whole band one target base at a time (Hyyro 2003) while it fits in 64 bits.
    pub fn distance(&self, t: &[u8], k: usize) -> Option<usize> {
        let (n, m) = (self.q.len(), t.len());
        if n.abs_diff(m) > k {
            return None;
        }
        if k > 31 || n <= k {
            return distance(self.q, t, k);
        }
        let (mut plus, mut minus) = (u64::MAX << (63 - k), 0u64); // where the cost rises or falls by one down the band
        let mut cost = k as i64;
        let hopeless = 2 * k as i64 + m as i64 - n as i64; // the last row can still take this much back
        let mut last_row = 1u64 << 62;
        for (i, &base) in t.iter().enumerate() {
            let same = self.slice(i as i64 + k as i64 - 63, base);
            let level = ((same & plus).wrapping_add(plus) ^ plus) | same | minus;
            let up = minus | !(level | plus);
            let down = level & plus;
            if i < n - k {
                cost += i64::from(level >> 63 == 0);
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
}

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
