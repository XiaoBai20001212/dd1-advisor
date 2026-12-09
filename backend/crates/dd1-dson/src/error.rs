use std::path::PathBuf;
use thiserror::Error;

/// Errors produced by `dd1-dson` when reading or decoding a save file.
#[derive(Debug, Error)]
pub enum DsonError {
    #[error("Failed to read file {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },

    #[error("File too short for 64-byte DSON header (got {actual} bytes)")]
    TruncatedHeader { actual: usize },

    #[error("Invalid DSON magic: expected 0x0000B101, found 0x{found:08X}")]
    InvalidMagic { found: u32 },

    #[error("DSON header integrity check failed: {detail}")]
    IntegrityMismatch { detail: String },

    #[error("Out-of-bounds read while decoding {context}")]
    OutOfBounds { context: String },

    #[error("Invalid metadata index while decoding {context}")]
    InvalidMetaIndex { context: String },

    #[error("Malformed DSON structure: {detail}")]
    MalformedStructure { detail: String },

    #[error("Plaintext JSON parse error: {0}")]
    PlaintextJson(#[from] serde_json::Error),
}
