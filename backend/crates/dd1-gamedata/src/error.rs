use std::path::PathBuf;
use thiserror::Error;

/// Unified error type for static game-data extraction and read-only save snapshot assembly.
#[derive(Debug, Error)]
pub enum GamedataError {
    #[error("I/O error at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },

    #[error("JSON parse error at {path}: {source}")]
    Json {
        path: PathBuf,
        #[source]
        source: serde_json::Error,
    },

    #[error("DSON decode error at {path}: {source}")]
    Dson {
        path: PathBuf,
        #[source]
        source: dd1_dson::DsonError,
    },

    #[error("model persistence error: {0}")]
    Model(#[from] dd1_model::ModelError),

    #[error("invalid Darkest Dungeon game directory: {path}")]
    InvalidGameDir { path: PathBuf },

    #[error("invalid Darkest Dungeon save directory: {path}")]
    InvalidSaveDir { path: PathBuf },

    #[error("missing required file: {path}")]
    MissingFile { path: PathBuf },

    #[error("parse error in {path}: {message}")]
    Parse { path: PathBuf, message: String },
}
