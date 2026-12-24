//! A packed list of sorted 64-bit index entries: key (38 bits: scrambled block and which block) | sequence number (26 bits).
//!
//! Entries stand in groups of `GROUP`. The first of a group is stored in full, in `heads`, and the others as steps from the one before,
//! bit by bit. Sequences that share a block have neighbouring numbers, because sequences are sorted, so most steps are small.
//!   0, step of the sequence number less one                   the same key
//!   1, step of the key less one, sequence number in full      another key
//! A step is an Exp-Golomb code: its low bits as they are, and the rest preceded by as many zeros as it has bits after the first.
//! How many low bits is chosen for each file. A directory on the top bits of the heads shortens the search among them.

use std::ops::Range;

const GROUP: usize = 128;
const HEADER: usize = 8;
const SLOTS: u32 = 16; // bits of a head that pick its slot in the directory
const NUMBER: u32 = 26;
/// `take` reads eight bytes at a time, so there must be some after the last code.
const SLACK: usize = 8;

pub struct Packed {
    count: usize,
    groups: usize,
    bits: u32,     // of a sequence number
    low: [u32; 2], // of the steps of numbers and of keys
    slots: u32,
    directory: usize,
    heads: usize,
    starts: usize,
    codes: usize,
    end: usize,
}

struct Writer<'a> {
    out: &'a mut Vec<u8>,
    held: u128,
    bits: u32,
}

impl Writer<'_> {
    fn put(&mut self, v: u64, bits: u32) {
        self.held |= (v as u128) << self.bits;
        self.bits += bits;
        while self.bits >= 8 {
            self.out.push(self.held as u8);
            self.held >>= 8;
            self.bits -= 8;
        }
    }

    fn step(&mut self, v: u64, low: u32) {
        self.put(v & ((1 << low) - 1), low);
        let rest = (v >> low) + 1;
        let more = rest.ilog2();
        self.put(1 << more, more + 1); // zeros and then a one, from the lowest bit up
        self.put(rest & ((1 << more) - 1), more);
    }

    fn finish(&mut self) {
        if self.bits > 0 {
            self.put(0, 8 - self.bits);
        }
    }
}

struct Reader<'a> {
    bytes: &'a [u8],
    at: usize, // in bits
}

impl Reader<'_> {
    fn look(&self) -> u64 {
        let from = self.at / 8;
        u64::from_le_bytes(self.bytes[from..from + 8].try_into().unwrap()) >> (self.at % 8)
    }

    /// Up to 57 bits.
    fn take(&mut self, bits: u32) -> u64 {
        let v = self.look() & ((1 << bits) - 1);
        self.at += bits as usize;
        v
    }

    fn step(&mut self, low: u32) -> u64 {
        let bottom = self.take(low);
        let more = self.look().trailing_zeros();
        self.at += more as usize + 1;
        ((1 << more | self.take(more)) - 1) << low | bottom
    }
}

/// The low bits that make these steps shortest, from how many steps have each length.
fn best(lengths: &[u64; 65]) -> u32 {
    // A step of n bits, coded with `low` low bits, takes low + 1 + 2 * (n - low) bits, or low + 1 if it fits in them. Close enough to choose by.
    let size = |low: u32| lengths.iter().enumerate().map(|(n, count)| count * (low as u64 + 1 + 2 * (n as u64).saturating_sub(low as u64))).sum::<u64>();
    (0..=30).min_by_key(|&low| size(low)).unwrap_or(0)
}

/// Adds the index of these sorted, different entries to `out`. Goes over them twice.
pub fn write(out: &mut Vec<u8>, entries: impl Iterator<Item = u64> + Clone) -> Result<(), String> {
    let (key, number) = (|e: u64| e >> NUMBER, |e: u64| e & ((1 << NUMBER) - 1));
    let (mut lengths, mut last, mut count, mut highest) = ([[0u64; 65]; 2], None, 0usize, 0);
    for e in entries.clone() {
        if let Some(last) = last.replace(e) {
            let same = key(e) == key(last);
            let step = if same { number(e) - number(last) } else { key(e) - key(last) } - 1;
            lengths[usize::from(!same)][(64 - step.leading_zeros()) as usize] += 1;
        }
        highest = highest.max(number(e));
        count += 1;
    }
    let (low, bits, groups) = (lengths.map(|l| best(&l)), 64 - highest.leading_zeros(), count.div_ceil(GROUP));
    let slots = SLOTS.min(groups.max(1).ilog2());
    let (mut heads, mut starts, mut codes) = (Vec::with_capacity(groups), Vec::with_capacity(groups + 1), Vec::new());
    let mut entries = entries.peekable();
    while let Some(mut last) = entries.next() {
        heads.push(last);
        starts.push(codes.len());
        let mut w = Writer { out: &mut codes, held: 0, bits: 0 };
        for e in entries.by_ref().take(GROUP - 1) {
            if key(e) == key(last) {
                w.put(0, 1);
                w.step(number(e) - number(last) - 1, low[0]);
            } else {
                w.put(1, 1);
                w.step(key(e) - key(last) - 1, low[1]);
                w.put(number(e), bits);
            }
            last = e;
        }
        w.finish();
    }
    starts.push(codes.len());
    if u32::try_from(codes.len()).is_err() {
        return Err("the index of a segment holds at most 4 GB".into());
    }
    for v in [count, groups, bits as usize, low[0] as usize, low[1] as usize, slots as usize, codes.len(), 0] {
        out.extend_from_slice(&(v as u64).to_le_bytes());
    }
    for slot in 0..=1u64 << slots {
        let first = if slot == 1 << slots { groups } else { heads.partition_point(|h| slot_of(*h, slots) < slot as usize) };
        out.extend_from_slice(&(first as u32).to_le_bytes());
    }
    heads.iter().for_each(|h| out.extend_from_slice(&h.to_le_bytes()));
    starts.iter().for_each(|s| out.extend_from_slice(&(*s as u32).to_le_bytes()));
    out.extend_from_slice(&codes);
    out.extend_from_slice(&[0; SLACK]);
    Ok(())
}

fn slot_of(key: u64, slots: u32) -> usize {
    (key >> (63 - slots) >> 1) as usize
}

fn number_at(bytes: &[u8], at: usize) -> usize {
    u32::from_le_bytes(bytes[at..at + 4].try_into().unwrap()) as usize
}

impl Packed {
    pub fn open(bytes: &[u8], at: usize) -> Result<Self, String> {
        if bytes.len() < at + HEADER * 8 {
            return Err("the index is cut short".into());
        }
        let h: Vec<usize> = (0..HEADER).map(|i| u64::from_le_bytes(bytes[at + i * 8..at + i * 8 + 8].try_into().unwrap()) as usize).collect();
        if h[1] != h[0].div_ceil(GROUP) || h[2] > NUMBER as usize || h[3] > 30 || h[4] > 30 || h[5] > SLOTS as usize || h[6] > u32::MAX as usize {
            return Err("the index has an unknown form".into());
        }
        let directory = at + HEADER * 8;
        let heads = directory + ((1 << h[5]) + 1) * 4;
        let starts = heads + h[1] * 8;
        let codes = starts + (h[1] + 1) * 4;
        Ok(Packed { count: h[0], groups: h[1], bits: h[2] as u32, low: [h[3] as u32, h[4] as u32], slots: h[5] as u32, directory, heads, starts, codes, end: codes + h[6] + SLACK })
    }

    pub fn end(&self) -> usize {
        self.end
    }

    fn head(&self, bytes: &[u8], group: usize) -> u64 {
        let at = self.heads + group * 8;
        u64::from_le_bytes(bytes[at..at + 8].try_into().unwrap())
    }

    /// The first group whose head is not below `key`.
    fn group(&self, bytes: &[u8], key: u64) -> usize {
        let slot = self.directory + slot_of(key, self.slots) * 4;
        let (mut low, mut high) = (number_at(bytes, slot), number_at(bytes, slot + 4));
        while low < high {
            let middle = (low + high) / 2;
            if self.head(bytes, middle) < key { low = middle + 1 } else { high = middle }
        }
        low
    }

    fn walk<'a>(&self, bytes: &'a [u8], group: usize) -> Walk<'a> {
        let start = self.codes + number_at(bytes, self.starts + group * 4);
        Walk { reader: Reader { bytes, at: start * 8 }, last: self.head(bytes, group), bits: self.bits, low: self.low }
    }

    /// Position of the first entry that is not below `key`.
    pub fn seek(&self, bytes: &[u8], key: u64) -> usize {
        let group = self.group(bytes, key);
        let Some(before) = group.checked_sub(1) else { return 0 };
        let (from, to) = (before * GROUP, (group * GROUP).min(self.count));
        let mut walk = self.walk(bytes, before);
        (from + 1..to).find(|_| walk.step() >= key).unwrap_or(to)
    }

    /// The entries at these positions.
    pub fn entries<'a>(&self, bytes: &'a [u8], at: Range<usize>) -> Entries<'a> {
        let mut found = Entries { bytes, starts: self.starts, codes: self.codes, heads: self.heads, at: at.start, end: at.end.max(at.start), walk: self.walk(bytes, 0) };
        if !at.is_empty() && !at.start.is_multiple_of(GROUP) {
            found.walk = self.walk(bytes, at.start / GROUP);
            (1..at.start % GROUP).for_each(|_| { found.walk.step(); });
        }
        found
    }

    /// Where the heads that `seek` looks at for this key may lie.
    pub fn heads_near(&self, bytes: &[u8], key: u64) -> Range<usize> {
        let slot = self.directory + slot_of(key, self.slots) * 4;
        self.heads + number_at(bytes, slot).saturating_sub(1) * 8..self.heads + (number_at(bytes, slot + 4) + 1).min(self.groups) * 8
    }

    /// Where the codes that `seek` reads for this key lie.
    pub fn group_before(&self, bytes: &[u8], key: u64) -> Range<usize> {
        let group = self.group(bytes, key).saturating_sub(1);
        self.groups(bytes, group * GROUP..group * GROUP + 1)
    }

    /// Where the codes of the entries at these positions lie.
    pub fn groups(&self, bytes: &[u8], at: Range<usize>) -> Range<usize> {
        let start = |group: usize| self.codes + number_at(bytes, self.starts + group.min(self.groups) * 4);
        start(at.start / GROUP)..start(at.end.div_ceil(GROUP)) + SLACK
    }
}

/// Goes through one group.
struct Walk<'a> {
    reader: Reader<'a>,
    last: u64,
    bits: u32,
    low: [u32; 2],
}

impl Walk<'_> {
    fn step(&mut self) -> u64 {
        self.last = if self.reader.take(1) == 0 {
            self.last + self.reader.step(self.low[0]) + 1
        } else {
            let key = (self.last >> NUMBER) + self.reader.step(self.low[1]) + 1;
            key << NUMBER | self.reader.take(self.bits)
        };
        self.last
    }
}

pub struct Entries<'a> {
    bytes: &'a [u8],
    starts: usize,
    codes: usize,
    heads: usize,
    at: usize,
    end: usize,
    walk: Walk<'a>,
}

impl Iterator for Entries<'_> {
    type Item = u64;

    fn next(&mut self) -> Option<u64> {
        if self.at >= self.end {
            return None;
        }
        let v = if self.at.is_multiple_of(GROUP) {
            let group = self.at / GROUP;
            let head = self.heads + group * 8;
            self.walk.last = u64::from_le_bytes(self.bytes[head..head + 8].try_into().unwrap());
            self.walk.reader.at = (self.codes + number_at(self.bytes, self.starts + group * 4)) * 8;
            self.walk.last
        } else {
            self.walk.step()
        };
        self.at += 1;
        Some(v)
    }

    fn size_hint(&self) -> (usize, Option<usize>) {
        (self.end - self.at, Some(self.end - self.at))
    }
}
