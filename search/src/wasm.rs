//! What the search page calls. Text and files are passed through memory that the page asks for with `room`.

use crate::align::{Op, LEFT_OPEN, RIGHT_OPEN};
use crate::cut::{Edge, Flanks};
use crate::search::{search, Hit, OVERRUNS};
use crate::segment::Segment;
use crate::dna;
use std::cell::RefCell;
use std::fmt::Write;

/// Most matches from one collection described in full. The total is always reported.
const MOST_SHOWN: usize = 1000;

struct Part {
    region: String,
    set: usize, // which collection it is, such as vouchers or pilot reads
    segment: Segment<Box<[u8]>>,
}

#[derive(Default)]
struct State {
    flanks: Option<Flanks>,
    parts: Vec<Part>,
    answer: Vec<u8>,
}

thread_local!(static STATE: RefCell<State> = RefCell::default());

#[no_mangle]
pub extern "C" fn room(size: usize) -> *mut u8 {
    Box::into_raw(vec![0u8; size].into_boxed_slice()) as *mut u8
}

/// Takes back memory given out by `room`.
unsafe fn take(at: *mut u8, size: usize) -> Box<[u8]> {
    Box::from_raw(std::ptr::slice_from_raw_parts_mut(at, size))
}

fn reply(f: impl FnOnce(&mut State) -> Result<String, String>) -> usize {
    STATE.with_borrow_mut(|state| {
        let text = f(state).unwrap_or_else(|e| format!("{{\"error\":{e:?}}}"));
        state.answer = text.into_bytes();
        state.answer.len()
    })
}

/// Where the last answer starts. Its length is what the call returned.
#[no_mangle]
pub extern "C" fn answer() -> *const u8 {
    STATE.with_borrow(|state| state.answer.as_ptr())
}

#[no_mangle]
pub unsafe extern "C" fn load_flanks(at: *mut u8, size: usize) -> usize {
    let bytes = take(at, size);
    reply(|state| {
        state.flanks = Some(Flanks::parse(std::str::from_utf8(&bytes).map_err(|e| e.to_string())?)?);
        Ok("{}".into())
    })
}

/// Loads an unindexed segment for ITS1 or ITS2 and builds its index here, which is quicker than downloading it.
#[no_mangle]
pub unsafe extern "C" fn load_part(region: usize, set: usize, at: *mut u8, size: usize) -> usize {
    let bytes = take(at, size);
    reply(|state| {
        let segment = Segment::open(Segment::open(bytes)?.indexed()?.into_boxed_slice())?;
        let text = format!("{{\"sequences\":{}}}", segment.len);
        state.parts.push(Part { region: format!("ITS{region}"), set, segment });
        Ok(text)
    })
}

fn edge(e: Edge) -> &'static str {
    match e { Edge::Closed => "closed", Edge::Open => "open", Edge::Missed => "missed" }
}

/// Where ITS1 and ITS2 lie in a pasted sequence, before anything is searched. Positions run along the usual strand.
#[no_mangle]
pub unsafe extern "C" fn place(at: *mut u8, size: usize) -> usize {
    let bytes = take(at, size);
    reply(|state| {
        let s = dna::parse(&bytes).map_err(|c| format!("'{c}' is not a DNA letter"))?;
        let placement = state.flanks.as_ref().ok_or("no flank list")?.place(&s);
        let pieces: Vec<String> = placement.pieces.iter().map(|p| {
            format!("{{\"region\":\"{}\",\"start\":{},\"end\":{},\"left\":\"{}\",\"right\":\"{}\"}}", p.region, p.start, p.end, edge(p.left), edge(p.right))
        }).collect();
        Ok(format!("{{\"status\":\"{}\",\"reversed\":{},\"pieces\":[{}]}}", placement.status, placement.reversed, pieces.join(",")))
    })
}

/// Cuts a pasted sequence and searches each piece in its region.
#[no_mangle]
pub unsafe extern "C" fn find(at: *mut u8, size: usize, limit: f64) -> usize {
    let bytes = take(at, size);
    reply(|state| {
        let s = dna::parse(&bytes).map_err(|c| format!("'{c}' is not a DNA letter"))?;
        let placement = state.flanks.as_ref().ok_or("no flank list")?.place(&s);
        let mut out = format!("{{\"status\":\"{}\",\"reversed\":{},\"pieces\":[", placement.status, placement.reversed);
        let turned = dna::reverse_complement(&s);
        if placement.pieces.is_empty() {
            // No boundary found: try the whole sequence, both ways round, against both regions.
            let ends = (LEFT_OPEN | RIGHT_OPEN) * (1 + OVERRUNS);
            for region in ["ITS1", "ITS2"] {
                let ways = [&s, &turned].map(|q| (q, find_in(&state.parts, region, q, ends, limit)));
                let count = |i: usize| ways[i].1.iter().map(|f| f.1.len()).sum::<usize>();
                let (q, found) = &ways[usize::from(count(1) > count(0))];
                write_piece(&mut out, region, q, 0, ["open", "open"], found);
            }
        } else {
            let s = if placement.reversed { &turned } else { &s };
            for p in &placement.pieces {
                let q = &s[p.start..p.end];
                let side = |found, bit| match found {
                    Edge::Closed => 0,
                    Edge::Open => bit,
                    Edge::Missed => bit * OVERRUNS,
                };
                let found = find_in(&state.parts, p.region, q, side(p.left, LEFT_OPEN) | side(p.right, RIGHT_OPEN), limit);
                write_piece(&mut out, p.region, q, p.start, [edge(p.left), edge(p.right)], &found);
            }
        }
        out.push_str("]}");
        Ok(out)
    })
}

fn find_in<'a>(parts: &'a [Part], region: &str, q: &[u8], ends: u8, limit: f64) -> Vec<(&'a Part, Vec<Hit>)> {
    parts.iter().filter(|p| p.region == region).map(|p| (p, search(&p.segment, q, ends, limit).0)).collect()
}

fn write_piece(out: &mut String, region: &str, q: &[u8], start: usize, edges: [&str; 2], found: &[(&Part, Vec<Hit>)]) {
    let comma = |out: &mut String| if !out.ends_with('[') { out.push(',') };
    comma(out);
    let _ = write!(out, "{{\"region\":\"{region}\",\"start\":{start},\"left\":\"{}\",\"right\":\"{}\",\"bases\":\"{}\",\"total\":{},\"hits\":[",
        edges[0], edges[1], dna::to_string(q), found.iter().map(|f| f.1.len()).sum::<usize>());
    let mut t = Vec::new();
    for (part, hits) in found {
        for h in hits.iter().take(MOST_SHOWN) {
            part.segment.read(part.segment.class_of(h.id), h.id, &mut t);
            let a = &h.alignment;
            // = same, ~ fits an ambiguity code, X changed, + only in the pasted sequence, - only in the match
            let ops: String = a.ops.iter().map(|o| match o { Op::Same => '=', Op::Compatible => '~', Op::Changed => 'X', Op::OnlyQuery => '+', Op::OnlyTarget => '-' }).collect();
            comma(out);
            let _ = write!(out, "{{\"set\":{},\"n\":{},\"open\":{},\"edits\":{},\"unsure\":{},\"span\":{},\"q\":{},\"t\":{},\"bases\":\"{}\",\"ops\":\"{ops}\"}}",
                part.set, h.id, h.open, a.edits, a.compatible, a.span(), a.q_start, a.t_start, dna::to_string(&t));
        }
    }
    out.push_str("]}");
}
