//! A collection split over shelves, so that what is rarely wanted can stay on the disk and a search needn't look at it.
//!
//! Each segment of a collection can be split into one smaller segment for each shelf, and every sequence is on exactly one of them. It keeps the
//! number it had: beside each smaller segment is a file that says which sequences of the whole one are on that shelf (`Places`). As both are in
//! the same order, the n-th sequence of the shelf is the n-th one marked there. The whole segment is then no longer needed.

use crate::segment::{self, number, Segment, MAX_SEQUENCES};
use std::ops::Deref;

/// The shelves a search looks at, one bit each. The first one holds what isn't on any other.
pub type Wanted = u32;
pub const MAIN: usize = 0;
pub const EVERY: Wanted = Wanted::MAX;
pub const MOST_SHELVES: usize = Wanted::BITS as usize;

const MAGIC: u64 = u64::from_le_bytes(*b"ITSPLC01");
const WORDS: usize = 8; // how many words of marks are counted together

/// Which sequences of a segment are on a shelf: a bit for each, and how many come before every 512th.
pub struct Places {
    marks: Vec<u64>,
    before: Vec<u32>,
    /// How many sequences the whole segment had.
    pub of: usize,
    /// How many of them are on this shelf.
    pub len: usize,
}

impl Places {
    pub fn new(on_shelf: impl ExactSizeIterator<Item = bool>) -> Places {
        let of = on_shelf.len();
        let mut marks = vec![0u64; of.div_ceil(64)];
        on_shelf.enumerate().filter(|x| x.1).for_each(|(id, _)| marks[id / 64] |= 1 << (id % 64));
        Self::count(marks, of)
    }

    fn count(marks: Vec<u64>, of: usize) -> Places {
        let (mut before, mut len) = (Vec::with_capacity(marks.len() / WORDS + 1), 0);
        for some in marks.chunks(WORDS) {
            before.push(len as u32);
            len += some.iter().map(|w| w.count_ones() as usize).sum::<usize>();
        }
        Places { marks, before, of, len }
    }

    pub fn from_bytes(bytes: &[u8]) -> Result<Places, String> {
        let mut words = bytes.chunks_exact(8).map(|b| u64::from_le_bytes(b.try_into().unwrap()));
        let (Some(MAGIC), Some(of)) = (words.next(), words.next()) else { return Err("not a list of places on a shelf".into()) };
        let (marks, of): (Vec<u64>, _) = (words.collect(), of as usize);
        if of > MAX_SEQUENCES || marks.len() != of.div_ceil(64) || bytes.len() % 8 != 0 || of % 64 > 0 && marks[of / 64] >> (of % 64) != 0 {
            return Err("a list of places on a shelf has the wrong length".into());
        }
        Ok(Self::count(marks, of))
    }

    pub fn to_bytes(&self) -> Vec<u8> {
        [MAGIC, self.of as u64].iter().chain(&self.marks).flat_map(|w| w.to_le_bytes()).collect()
    }

    /// Where on the shelf a sequence of the whole segment is.
    pub fn at(&self, id: usize) -> Option<usize> {
        let word = id / 64;
        if id >= self.of || self.marks[word] >> (id % 64) & 1 == 0 {
            return None;
        }
        let first = word / WORDS * WORDS;
        let whole: usize = self.marks[first..word].iter().map(|w| w.count_ones() as usize).sum();
        Some(self.before[word / WORDS] as usize + whole + (self.marks[word] & ((1 << (id % 64)) - 1)).count_ones() as usize)
    }

    /// The sequence of the whole segment that is the `at`-th of the shelf.
    pub fn id(&self, at: usize) -> usize {
        assert!(at < self.len, "the shelf holds fewer");
        let block = self.before.partition_point(|b| *b as usize <= at) - 1;
        let (mut word, mut left) = (block * WORDS, at - self.before[block] as usize);
        while left >= self.marks[word].count_ones() as usize {
            left -= self.marks[word].count_ones() as usize;
            word += 1;
        }
        let mut marks = self.marks[word];
        (0..left).for_each(|_| marks &= marks - 1);
        word * 64 + marks.trailing_zeros() as usize
    }
}

/// The sequences of one segment that are on one shelf. Without `places` it is all of them.
pub struct Held<B> {
    pub shelf: usize,
    pub places: Option<Places>,
    pub segment: Segment<B>,
}

/// The sequences that one segment had, over its shelves.
pub struct Part<B> {
    pub len: usize,
    held: Vec<Held<B>>,
}

impl<B: Deref<Target = [u8]>> Part<B> {
    pub fn whole(segment: Segment<B>) -> Part<B> {
        Part { len: segment.len, held: vec![Held { shelf: MAIN, places: None, segment }] }
    }

    /// Refuses shelves that don't hold each sequence exactly once.
    pub fn split(held: Vec<(usize, Places, Segment<B>)>) -> Result<Part<B>, String> {
        let len = held.first().ok_or("there are no shelves")?.1.of;
        if held.iter().any(|(shelf, places, segment)| places.of != len || places.len != segment.len || *shelf >= MOST_SHELVES) {
            return Err("a shelf doesn't fit its list of places".into());
        }
        let once = |word: usize| {
            let (all, bits) = held.iter().fold((0u64, 0), |(all, bits), h| (all | h.1.marks[word], bits + h.1.marks[word].count_ones()));
            bits == all.count_ones() && bits as usize == (len - word * 64).min(64)
        };
        if !(0..len.div_ceil(64)).all(once) {
            return Err("the shelves don't hold each sequence once".into());
        }
        Ok(Part { len, held: held.into_iter().map(|(shelf, places, segment)| Held { shelf, places: Some(places), segment }).collect() })
    }

    fn find(&self, id: usize) -> (&Held<B>, usize) {
        self.held.iter().find_map(|h| Some((h, h.places.as_ref().map_or(Some(id), |p| p.at(id))?))).expect("every sequence is on a shelf")
    }
}

/// A collection of segments, each whole or split over shelves. Numbers are those of `segment::Parts`.
pub struct Shelves<B>(pub Vec<Part<B>>);

impl<B: Deref<Target = [u8]> + Sync> Shelves<B> {
    /// Writes the sequence with this number into `out` as masks.
    pub fn read(&self, number: usize, out: &mut Vec<u8>) {
        let (held, at) = self.0[number / MAX_SEQUENCES].find(number % MAX_SEQUENCES);
        held.segment.read(held.segment.class_of(at), at, out);
    }

    /// Which ends of a sequence are open.
    pub fn open_ends(&self, number: usize) -> u8 {
        let (held, at) = self.0[number / MAX_SEQUENCES].find(number % MAX_SEQUENCES);
        held.segment.class_of(at).open
    }

    pub fn shelf_of(&self, number: usize) -> usize {
        self.0[number / MAX_SEQUENCES].find(number % MAX_SEQUENCES).0.shelf
    }

    /// What a search of some shelves looks through: segments, and how the numbers there become those of the collection.
    pub(crate) fn wanted(&self, wanted: Wanted) -> Vec<(&Segment<B>, impl Fn(usize) -> usize + Copy + Sync + '_)> {
        self.0.iter().enumerate().flat_map(|(part, p)| p.held.iter().filter(move |h| wanted >> h.shelf & 1 == 1 && h.segment.len > 0)
            .map(move |h| (&h.segment, move |id: usize| number(part, h.places.as_ref().map_or(id, |p| p.id(id)))))).collect()
    }
}

/// Splits a segment: `shelf_of` says the shelf of each of its sequences. Gives the files of each of the `shelves`, segment and places.
pub fn split<B: Deref<Target = [u8]>>(whole: &Segment<B>, shelf_of: &[u8], shelves: usize) -> Result<Vec<(Vec<u8>, Places)>, String> {
    if shelf_of.len() != whole.len || shelves > MOST_SHELVES || shelf_of.iter().any(|s| *s as usize >= shelves) {
        return Err(format!("expected a shelf below {shelves} for each of {} sequences", whole.len));
    }
    (0..shelves).map(|shelf| {
        let places = Places::new(shelf_of.iter().map(|s| *s as usize == shelf));
        let input: Vec<(Vec<u8>, u8)> = (0..places.len).map(|at| {
            let (id, mut bases) = (places.id(at), Vec::new());
            let class = whole.class_of(id);
            whole.read(class, id, &mut bases);
            (bases, class.open)
        }).collect();
        let (bytes, numbers) = segment::build(&input, true)?;
        // They were sorted and distinct already, which is what makes `places` enough to find them.
        if numbers.iter().enumerate().any(|(at, n)| at != *n as usize) {
            return Err("the sequences changed their order".into());
        }
        Ok((bytes, places))
    }).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_place_is_found_both_ways() {
        for of in [0, 1, 63, 64, 65, 511, 512, 513, 5000] {
            for step in [1, 2, 7, 600] {
                let places = Places::new((0..of).map(|id| id % step == 0));
                let places = Places::from_bytes(&places.to_bytes()).unwrap();
                let on: Vec<usize> = (0..of).step_by(step).collect();
                assert_eq!((places.of, places.len), (of, on.len()));
                on.iter().enumerate().for_each(|(at, id)| assert_eq!((places.id(at), places.at(*id)), (*id, Some(at))));
                assert_eq!((0..of + 2).filter(|id| places.at(*id).is_some()).count(), on.len());
            }
        }
        assert!(Places::from_bytes(&[0; 24]).is_err());
        let mut bytes = Places::new([true].into_iter()).to_bytes();
        bytes[17] = 1;
        assert!(Places::from_bytes(&bytes).is_err(), "a mark past the end");
    }
}
