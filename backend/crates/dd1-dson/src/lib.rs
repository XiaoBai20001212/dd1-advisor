//! Lossless read-only Darkest Dungeon 1 DSON binary & plaintext JSON parser.
//!
//! Implements all 11 binary DSON specification rules in `docs/SPECS.md` §1 and never modifies
//! files on disk.

pub mod binary;
pub mod error;
pub mod hash;
pub mod header;
pub mod plaintext;
pub mod types;
pub mod value;

use std::fs;
use std::path::Path;

pub use error::DsonError;
pub use hash::{dd_hash, escape_lossless_bytes};
pub use header::{DsonHeader, Meta1Entry, Meta2Entry, DSON_HEADER_LEN, DSON_MAGIC};
pub use types::{lookup_field_type, FieldTypeHint};
pub use value::{DsonDocument, DsonValue, SourceFormat};

/// Parse a Darkest Dungeon 1 save buffer (automatically supporting binary DSON and plaintext JSON).
pub fn parse_bytes(bytes: &[u8]) -> Result<DsonDocument, DsonError> {
    if plaintext::is_plaintext_json(bytes) {
        plaintext::parse_plaintext(bytes)
    } else {
        binary::parse_binary(bytes)
    }
}

/// Strictly read-only load and decode a save file from disk into memory.
pub fn parse_file(path: &Path) -> Result<DsonDocument, DsonError> {
    let bytes = fs::read(path).map_err(|source| DsonError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    parse_bytes(&bytes)
}
