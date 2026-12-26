//! Near-match search over exact fungal ITS sequences. See README.md for how it works and what was measured.

pub mod adjusted;
pub mod align;
pub mod cut;
pub mod dna;
mod packed;
pub mod search;
pub mod segment;
pub mod shelves;
pub mod windows;
#[cfg(target_arch = "wasm32")]
mod wasm;
