//! A sealed file of distinct sequences from one ITS region, sorted so that a near-match search reads very little of it.
//!
//! Sequences are ordered by open ends (complete ones first), then length, then bases. Position in that order is the
//! sequence's number, so sequences of similar length have neighbouring numbers, and no offsets need storing.
//!
//! The index holds each sequence's consecutive 16-base blocks as 64-bit entries, sorted:
//!   scrambled block (32 bits) | which block (6 bits) | sequence number (26 bits)
//! Neighbouring entries mostly share the block, so only the steps between them are stored: about 1.5 bytes an entry instead of 5.
//! See `packed`. Files made before that hold every entry (`Plain`), and can still be read. A file without an index can still be scanned.

use crate::dna;
use crate::packed::{self, Packed};
use std::io::{self, Write};
use std::ops::{Deref, Range};

pub const BLOCK: usize = 16;
pub const MAX_BLOCKS: usize = 64; // later blocks of a very long sequence are not indexed
pub const MAX_SEQUENCES: usize = 1 << 26;
const PAGE: usize = 4096;
const MAGIC: u64 = u64::from_le_bytes(*b"ITSSEG01");
const MAGIC_PACKED: u64 = u64::from_le_bytes(*b"ITSSEG02");
const HEADER: usize = 8;
const CLASS: usize = 24;

pub struct Class {
    pub open: u8,
    pub length: usize,
    pub ids: Range<usize>,
    offset: usize,
}

pub struct Segment<B> {
    bytes: B,
    pub classes: Vec<Class>,
    pub len: usize,
    pub complete: usize,
    ambiguous: Vec<(u32, u16, u8)>, // sequence, position, mask
    pub unindexed: Vec<u32>,        // sequences with a block too ambiguous to index
    bases: usize,                   // where the packed bases start
    index: Option<Index>,
    /// Asked to start loading a range of bytes that will be read soon. Does nothing unless set. Files larger than memory
    /// need it: otherwise a search waits for one page after another.
    pub hint: fn(&B, Range<usize>),
}

enum Index {
    Plain(Plain),
    Packed(Packed),
}

/// Every entry in full, but for the top bits, which pick a slot in a directory.
struct Plain {
    bits: u32,
    width: usize,
    directory: usize,
    entries: usize,
    count: usize,
}

/// Scrambles a block so that common ones spread over the directory. No two blocks give the same value.
fn scramble(word: u32) -> u32 {
    let x = word.wrapping_mul(0x9E37_79B1);
    (x ^ x >> 15).wrapping_mul(0x85EB_CA77)
}

pub fn entry(word: u32, block: usize, id: usize) -> u64 {
    (scramble(word) as u64) << 32 | (block as u64) << 26 | id as u64
}

fn indexed_blocks(length: usize) -> usize {
    (length / BLOCK).min(MAX_BLOCKS)
}

/// Packs sequences into the bytes of a segment. Duplicates are merged. Returns the number of each input sequence.
pub fn build(input: &[(Vec<u8>, u8)], with_index: bool) -> Result<(Vec<u8>, Vec<u32>), String> {
    let (mut out, numbers, entries) = lay_out(input, with_index)?;
    if with_index {
        out[..8].copy_from_slice(&MAGIC_PACKED.to_le_bytes());
        packed::write(&mut out, entries.into_iter())?;
    }
    Ok((out, numbers))
}

/// The same as files made before the index was packed, to test that they are still read.
#[doc(hidden)]
pub fn build_plain(input: &[(Vec<u8>, u8)]) -> Result<Vec<u8>, String> {
    let (mut out, _, entries) = lay_out(input, true)?;
    let bits: u32 = if entries.len() >= 1 << 26 { 24 } else if entries.len() >= 1 << 16 { 16 } else { 8 };
    out[56..64].copy_from_slice(&((bits as u64) << 48 | entries.len() as u64).to_le_bytes());
    let mut at = 0;
    for slot in 0..=1u64 << bits {
        while at < entries.len() && entries[at] >> (64 - bits) < slot {
            at += 1;
        }
        out.extend_from_slice(&(at as u32).to_le_bytes());
    }
    for e in &entries {
        out.extend_from_slice(&e.to_le_bytes()[..entry_width(bits)]);
    }
    Ok(out)
}

/// Everything but the index, and the sorted entries for it.
#[allow(clippy::type_complexity)]
fn lay_out(input: &[(Vec<u8>, u8)], with_index: bool) -> Result<(Vec<u8>, Vec<u32>, Vec<u64>), String> {
    let mut order: Vec<u32> = (0..input.len() as u32).collect();
    let key = |i: u32| (input[i as usize].1, input[i as usize].0.len(), &input[i as usize].0);
    order.sort_unstable_by(|&a, &b| key(a).cmp(&key(b)));
    let mut numbers = vec![0u32; input.len()];
    let (mut classes, mut bases, mut ambiguous) = (Vec::<[u64; 3]>::new(), Vec::<u8>::new(), Vec::<u64>::new());
    let (mut entries, mut unindexed) = (Vec::<u64>::new(), Vec::<u32>::new());
    let (mut n, mut complete) = (0usize, 0usize);
    for (at, &i) in order.iter().enumerate() {
        if at > 0 && key(order[at - 1]) == key(i) {
            numbers[i as usize] = n as u32 - 1;
            continue;
        }
        let (s, open) = &input[i as usize];
        if n == MAX_SEQUENCES {
            return Err(format!("a segment holds at most {MAX_SEQUENCES} sequences"));
        }
        if s.len() > u16::MAX as usize {
            return Err(format!("a sequence of {} bases is too long", s.len()));
        }
        if at == 0 || (key(order[at - 1]).0, key(order[at - 1]).1) != (*open, s.len()) {
            classes.push([(*open as u64) << 32 | s.len() as u64, n as u64, bases.len() as u64]);
        }
        for (p, four) in s.chunks(4).enumerate() {
            let mut byte = 0;
            for (x, &m) in four.iter().enumerate() {
                byte |= (m.trailing_zeros() as u8) << (6 - 2 * x);
                if !dna::is_plain(m) {
                    ambiguous.push((n as u64) << 32 | ((p * 4 + x) as u64) << 8 | m as u64);
                }
            }
            bases.push(byte);
        }
        if with_index {
            for (b, block) in s.chunks_exact(BLOCK).take(MAX_BLOCKS).enumerate() {
                match dna::word(block).map(|w| vec![w]).or_else(|| dna::words(block)) {
                    Some(words) => entries.extend(words.into_iter().map(|w| entry(w, b, n))),
                    None if unindexed.last() != Some(&(n as u32)) => unindexed.push(n as u32),
                    None => {}
                }
            }
        }
        numbers[i as usize] = n as u32;
        n += 1;
        complete += usize::from(*open == 0);
    }
    entries.sort_unstable();
    entries.dedup();
    let header = [MAGIC, n as u64, complete as u64, classes.len() as u64, ambiguous.len() as u64, unindexed.len() as u64, bases.len() as u64, 0];
    let mut out = Vec::new();
    let mut put = |v: u64| out.extend_from_slice(&v.to_le_bytes());
    header.iter().for_each(|&v| put(v));
    classes.iter().flatten().for_each(|&v| put(v));
    ambiguous.iter().for_each(|&v| put(v));
    unindexed.iter().for_each(|v| out.extend_from_slice(&v.to_le_bytes()));
    out.extend_from_slice(&bases);
    Ok((out, numbers, entries))
}

fn entry_width(bits: u32) -> usize {
    (64 - bits as usize).div_ceil(8)
}

impl<B: Deref<Target = [u8]>> Segment<B> {
    pub fn open(bytes: B) -> Result<Self, String> {
        let u = |at: usize| u64::from_le_bytes(bytes[at..at + 8].try_into().unwrap());
        if bytes.len() < HEADER * 8 || ![MAGIC, MAGIC_PACKED].contains(&u(0)) {
            return Err("not a sequence segment".into());
        }
        let h: Vec<usize> = (0..HEADER).map(|i| u(i * 8) as usize).collect();
        let (len, complete) = (h[1], h[2]);
        let ambiguous_at = HEADER * 8 + h[3] * CLASS;
        let unindexed_at = ambiguous_at + h[4] * 8;
        let bases = unindexed_at + h[5] * 4;
        let (plain, bits) = (u(7 * 8), (u(7 * 8) >> 48) as u32);
        let after = bases + h[6];
        let index = if u(0) == MAGIC_PACKED {
            Some(Index::Packed(Packed::open(&bytes, after)?))
        } else if plain > 0 {
            let entries = after + ((1 << bits) + 1) * 4;
            Some(Index::Plain(Plain { bits, width: entry_width(bits), directory: after, entries, count: (plain & 0xFFFF_FFFF_FFFF) as usize }))
        } else {
            None
        };
        let end = match &index {
            None => after,
            Some(Index::Plain(x)) => x.entries + x.count * x.width,
            Some(Index::Packed(x)) => x.end(),
        };
        if bytes.len() != end {
            return Err(format!("segment is {} bytes, expected {end}", bytes.len()));
        }
        let class = |i: usize| [0, 8, 16].map(|x| u(HEADER * 8 + i * CLASS + x));
        let classes = (0..h[3]).map(|i| {
            let [kind, first, offset] = class(i);
            let last = if i + 1 < h[3] { class(i + 1)[1] as usize } else { len };
            Class { open: (kind >> 32) as u8, length: kind as u32 as usize, ids: first as usize..last, offset: offset as usize }
        }).collect();
        let ambiguous = (0..h[4]).map(|i| u(ambiguous_at + i * 8)).map(|v| ((v >> 32) as u32, (v >> 8) as u16, v as u8)).collect();
        let unindexed = (0..h[5]).map(|i| unindexed_at + i * 4)
            .map(|at| u32::from_le_bytes(bytes[at..at + 4].try_into().unwrap())).collect();
        Ok(Segment { classes, len, complete, ambiguous, unindexed, bases, index, hint: |_, _| {}, bytes })
    }

    pub fn has_index(&self) -> bool {
        self.index.is_some()
    }

    pub fn class_of(&self, id: usize) -> &Class {
        &self.classes[self.classes.partition_point(|c| c.ids.end <= id)]
    }

    /// Numbers of the complete sequences whose length is in the range.
    pub fn complete_ids(&self, lengths: Range<usize>) -> Range<usize> {
        let complete = &self.classes[..self.classes.partition_point(|c| c.open == 0)];
        let first = |length| complete.get(complete.partition_point(|c| c.length < length)).map_or(self.complete, |c| c.ids.start);
        first(lengths.start)..first(lengths.end)
    }

    /// The packed bases of a sequence: two bits each, first base in the highest bits.
    pub fn packed(&self, class: &Class, id: usize) -> &[u8] {
        let size = class.length.div_ceil(4);
        let at = self.bases + class.offset + (id - class.ids.start) * size;
        &self.bytes[at..at + size]
    }

    pub fn is_ambiguous(&self, id: usize) -> bool {
        self.ambiguous.get(self.ambiguous.partition_point(|a| (a.0 as usize) < id)).is_some_and(|a| a.0 as usize == id)
    }

    /// Writes the sequence into `out` as masks.
    pub fn read(&self, class: &Class, id: usize, out: &mut Vec<u8>) {
        out.clear();
        for byte in self.packed(class, id) {
            out.extend([6, 4, 2, 0].map(|shift| 1 << (byte >> shift & 3)));
        }
        out.truncate(class.length);
        let from = self.ambiguous.partition_point(|a| (a.0 as usize) < id);
        for a in self.ambiguous[from..].iter().take_while(|a| a.0 as usize == id) {
            out[a.1 as usize] = a.2;
        }
    }

    /// The same sequences, in the same order, as the bytes of a segment with an index.
    pub fn indexed(&self) -> Result<Vec<u8>, String> {
        let all: Vec<_> = self.classes.iter().flat_map(|c| c.ids.clone().map(move |id| (c, id))).map(|(c, id)| {
            let mut s = Vec::new();
            self.read(c, id, &mut s);
            (s, c.open)
        }).collect();
        Ok(build(&all, true)?.0)
    }

    /// Starts loading what `seek` will read for these keys, first the directory and then the entries it points to.
    pub fn expect(&self, keys: &[u64]) {
        let x = match &self.index {
            None => return,
            Some(Index::Packed(x)) => {
                self.expect_bytes(keys.iter().map(|&key| x.heads_near(&self.bytes, key)).collect());
                return self.expect_bytes(keys.iter().map(|&key| x.group_before(&self.bytes, key)).collect());
            }
            Some(Index::Plain(x)) => x,
        };
        let slots = || keys.iter().map(|key| x.directory + (key >> (64 - x.bits)) as usize * 4);
        self.expect_bytes(slots().map(|at| at..at + 8).collect());
        let edge = |at: usize| u32::from_le_bytes(self.bytes[at..at + 4].try_into().unwrap()) as usize;
        self.expect_postings(slots().map(|at| edge(at)..edge(at + 4)));
    }

    pub fn expect_postings(&self, at: impl Iterator<Item = Range<usize>>) {
        let at = at.filter(|r| !r.is_empty());
        match &self.index {
            None => {}
            Some(Index::Plain(x)) => self.expect_bytes(at.map(|r| x.entries + r.start * x.width..x.entries + r.end * x.width).collect()),
            Some(Index::Packed(x)) => self.expect_bytes(at.map(|r| x.groups(&self.bytes, r)).collect()),
        }
    }

    pub fn expect_bases(&self, ids: impl Iterator<Item = usize>) {
        let mut class = &self.classes[0];
        self.expect_bytes(ids.map(|id| {
            if !class.ids.contains(&id) {
                class = self.class_of(id);
            }
            let size = class.length.div_ceil(4);
            let at = self.bases + class.offset + (id - class.ids.start) * size;
            at..at + size
        }).collect());
    }

    /// Asks once for places that share a page or lie on neighbouring pages, since each request takes time of its own.
    fn expect_bytes(&self, mut places: Vec<Range<usize>>) {
        places.sort_unstable_by_key(|r| r.start);
        let mut places = places.into_iter();
        let Some(mut now) = places.next() else { return };
        for r in places {
            if r.start / PAGE <= (now.end - 1) / PAGE + 1 {
                now.end = now.end.max(r.end);
            } else {
                (self.hint)(&self.bytes, std::mem::replace(&mut now, r));
            }
        }
        (self.hint)(&self.bytes, now);
    }

    /// Position of the first index entry that is not below `key`.
    pub fn seek(&self, key: u64) -> usize {
        let x = match self.index.as_ref().expect("segment has no index") {
            Index::Packed(x) => return x.seek(&self.bytes, key),
            Index::Plain(x) => x,
        };
        let slot = (key >> (64 - x.bits)) as usize;
        let edge = |s: usize| u32::from_le_bytes(self.bytes[x.directory + s * 4..x.directory + s * 4 + 4].try_into().unwrap()) as usize;
        let (mut low, mut high) = (edge(slot), edge(slot + 1));
        let rest = key << x.bits >> x.bits;
        while low < high {
            let middle = (low + high) / 2;
            if self.stored(x, middle) < rest { low = middle + 1 } else { high = middle }
        }
        low
    }

    fn stored(&self, x: &Plain, at: usize) -> u64 {
        let from = x.entries + at * x.width;
        let mut v = [0; 8];
        v[..x.width].copy_from_slice(&self.bytes[from..from + x.width]);
        u64::from_le_bytes(v) << x.bits >> x.bits
    }

    /// Block and sequence number of the index entries at these positions, in order.
    pub fn postings(&self, at: Range<usize>) -> impl Iterator<Item = (usize, usize)> + '_ {
        let (plain, packed) = match self.index.as_ref().expect("segment has no index") {
            Index::Plain(x) => (Some(at.map(move |p| self.stored(x, p))), None),
            Index::Packed(x) => (None, Some(x.entries(&self.bytes, at))),
        };
        plain.into_iter().flatten().chain(packed.into_iter().flatten()).map(|v| ((v >> 26 & 63) as usize, (v & ((1 << 26) - 1)) as usize))
    }

    /// The bytes of the same segment with a packed index. For files made before it was packed.
    pub fn repacked(&self) -> Result<Vec<u8>, String> {
        let Some(Index::Plain(x)) = &self.index else { return Err("the index is packed already, or there is none".into()) };
        let mut out = self.bytes[..x.directory].to_vec();
        out[..8].copy_from_slice(&MAGIC_PACKED.to_le_bytes());
        out[56..64].fill(0);
        let edge = |s: usize| u32::from_le_bytes(self.bytes[x.directory + s * 4..x.directory + s * 4 + 4].try_into().unwrap()) as usize;
        let entries = (0..1usize << x.bits).flat_map(|slot| (edge(slot)..edge(slot + 1)).map(move |at| (slot as u64) << (64 - x.bits) | self.stored(x, at)));
        packed::write(&mut out, entries)?;
        Ok(out)
    }

    pub fn size(&self) -> usize {
        self.bytes.len()
    }
}

/// Segments that together hold one collection. A sequence's number is its segment's place in the list, then its number there,
/// so a collection of one segment has the segment's own numbers.
pub struct Parts<B>(pub Vec<Segment<B>>);

pub fn number(part: usize, id: usize) -> usize {
    part * MAX_SEQUENCES + id
}

impl<B: Deref<Target = [u8]>> Parts<B> {
    /// Writes the sequence with this number into `out` as masks.
    pub fn read(&self, number: usize, out: &mut Vec<u8>) {
        let (s, id) = (&self.0[number / MAX_SEQUENCES], number % MAX_SEQUENCES);
        s.read(s.class_of(id), id, out);
    }
}

/// Opens a file that may be larger than memory. It must not change while it is open.
#[cfg(not(target_arch = "wasm32"))]
pub fn open_file(path: &std::path::Path) -> Result<Segment<memmap2::Mmap>, String> {
    use memmap2::{Advice, Mmap};
    let named = |e: io::Error| format!("{}: {e}", path.display());
    let map = unsafe { Mmap::map(&std::fs::File::open(path).map_err(named)?) }.map_err(named)?;
    #[cfg(unix)]
    map.advise(Advice::Random).map_err(named)?; // reading ahead would load 128 KB for each 4 KB used
    let mut segment = Segment::open(map).map_err(|e| format!("{}: {e}", path.display()))?;
    #[cfg(unix)]
    {
        // Only advice: if the system refuses, the pages load one by one as they are read.
        segment.hint = |map, r| { let _ = map.advise_range(Advice::WillNeed, r.start, r.len()); };
    }
    Ok(segment)
}

/// Writes a file so that a half-written one never carries the final name.
pub fn save(path: &std::path::Path, bytes: &[u8]) -> io::Result<()> {
    let part = path.with_extension("part");
    let mut f = std::fs::File::create(&part)?;
    f.write_all(bytes)?;
    f.sync_all()?;
    std::fs::rename(part, path)
}

/// Blocks of a sequence that the index holds, for callers that count shared blocks.
pub fn blocks_in(length: usize) -> usize {
    indexed_blocks(length)
}
