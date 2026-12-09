use std::path::PathBuf;
use thiserror::Error;

/// Errors produced by `dd1-model` IO and serialization helpers.
#[derive(Debug, Error)]
pub enum ModelError {
    #[error("I/O error at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },

    #[error("JSON serialization/deserialization error at {path}: {source}")]
    Json {
        path: PathBuf,
        #[source]
        source: serde_json::Error,
    },

    #[error("Target path has no valid file name: {path}")]
    InvalidPath { path: PathBuf },
}
