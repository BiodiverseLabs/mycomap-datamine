//! Bases as 4-bit masks (A=1, C=2, G=4, T=8), so an ambiguity code is the set of bases it allows.

pub fn mask(base: u8) -> Option<u8> {
    Some(match base.to_ascii_uppercase() {
        b'A' => 1, b'C' => 2, b'G' => 4, b'T' | b'U' => 8,
        b'M' => 3, b'R' => 5, b'W' => 9, b'S' => 6, b'Y' => 10, b'K' => 12,
        b'V' => 7, b'H' => 11, b'D' => 13, b'B' => 14, b'N' => 15,
        _ => return None,
    })
}

pub fn letter(mask: u8) -> u8 {
    b"-ACMGRSVTWYHKDBN"[mask as usize & 15]
}

pub fn is_plain(mask: u8) -> bool {
    mask.count_ones() == 1
}

/// Masks of a sequence. Whitespace and gaps are skipped; any other unknown character is an error.
pub fn parse(text: &[u8]) -> Result<Vec<u8>, char> {
    let mut out = Vec::with_capacity(text.len());
    for &c in text {
        if c.is_ascii_whitespace() || c == b'-' || c == b'.' {
            continue;
        }
        out.push(mask(c).ok_or(c as char)?);
    }
    Ok(out)
}

pub fn to_string(s: &[u8]) -> String {
    s.iter().map(|&m| letter(m) as char).collect()
}

pub fn reverse_complement(s: &[u8]) -> Vec<u8> {
    // Complementing swaps A with T and C with G, which reverses the four bits.
    s.iter().rev().map(|&m| (m & 1) << 3 | (m & 2) << 1 | (m & 4) >> 1 | (m & 8) >> 3).collect()
}

/// The 16 bases as a number, first base highest. None if any is ambiguous.
pub fn word(s: &[u8]) -> Option<u32> {
    let mut w = 0;
    for &m in s {
        if !is_plain(m) {
            return None;
        }
        w = w << 2 | m.trailing_zeros();
    }
    Some(w)
}

/// Most readings of one 16-base block that are written out before it is left unindexed.
pub const MAX_READINGS: u32 = 16;

/// Every plain reading of 16 bases that hold ambiguity codes. None if there are more than MAX_READINGS.
pub fn words(s: &[u8]) -> Option<Vec<u32>> {
    let mut readings = 1;
    for &m in s {
        readings *= m.count_ones();
        if readings > MAX_READINGS {
            return None;
        }
    }
    let mut out = vec![0u32];
    for &m in s {
        out = out.iter().flat_map(|&w| (0..4).filter(move |b| m >> b & 1 == 1).map(move |b| w << 2 | b)).collect();
    }
    Some(out)
}
