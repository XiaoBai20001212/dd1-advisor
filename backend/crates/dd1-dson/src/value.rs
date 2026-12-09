use crate::header::DsonHeader;
use serde::{Deserialize, Serialize};

/// Format detected while decoding a Darkest Dungeon 1 save file.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SourceFormat {
    BinaryDson,
    PlaintextJson,
}

/// Decoded read-only DSON/JSON save document.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DsonDocument {
    pub format: SourceFormat,
    pub header: Option<DsonHeader>,
    pub root_name: Option<String>,
    pub root: DsonValue,
}

impl DsonDocument {
    #[must_use]
    pub fn get(&self, key: &str) -> Option<&DsonValue> {
        self.root.get(key)
    }

    #[must_use]
    pub fn get_all(&self, key: &str) -> Vec<&DsonValue> {
        self.root.get_all(key)
    }

    #[must_use]
    pub fn get_path(&self, path: &[&str]) -> Option<&DsonValue> {
        self.root.get_path(path)
    }

    #[must_use]
    pub fn entries(&self) -> Option<&[(String, DsonValue)]> {
        self.root.entries()
    }
}

/// Lossless AST value representing any binary DSON or plaintext JSON node.
///
/// Object nodes use `Vec<(String, DsonValue)>` to preserve duplicate sibling keys
/// (such as in `persist.progression.json`) and original declaration order.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub enum DsonValue {
    Object(Vec<(String, DsonValue)>),
    Bool(bool),
    Char(char),
    Int(i32),
    Float(f32),
    String(String),
    IntVector(Vec<i32>),
    StringVector(Vec<String>),
    FloatArray(Vec<f32>),
    TwoInt(i32, i32),
    TwoBool(bool, bool),
    File(Box<DsonDocument>),
    Array(Vec<DsonValue>),
    Null,
    Opaque(Vec<u8>),
}

impl DsonValue {
    /// Look up the first child matching `key` on an `Object` (or transparently inside a `File`).
    #[must_use]
    pub fn get(&self, key: &str) -> Option<&Self> {
        match self {
            Self::Object(entries) => entries.iter().find(|(k, _)| k == key).map(|(_, v)| v),
            Self::File(doc) => doc.root.get(key),
            _ => None,
        }
    }

    /// Return all sibling entries with the given `key` (for files with duplicate keys).
    #[must_use]
    pub fn get_all(&self, key: &str) -> Vec<&Self> {
        match self {
            Self::Object(entries) => entries
                .iter()
                .filter(|(k, _)| k == key)
                .map(|(_, v)| v)
                .collect(),
            Self::File(doc) => doc.root.get_all(key),
            _ => Vec::new(),
        }
    }

    /// Traverse a multi-segment key path, stepping seamlessly through nested `File` nodes.
    #[must_use]
    pub fn get_path(&self, path: &[&str]) -> Option<&Self> {
        let mut current = self;
        for &segment in path {
            current = current.get(segment)?;
        }
        Some(current)
    }

    /// Return raw ordered key-value pairs if this node is an `Object` (or embedded `File`).
    #[must_use]
    pub fn entries(&self) -> Option<&[(String, Self)]> {
        match self {
            Self::Object(entries) => Some(entries.as_slice()),
            Self::File(doc) => doc.root.entries(),
            _ => None,
        }
    }

    #[must_use]
    pub const fn as_i32(&self) -> Option<i32> {
        match self {
            Self::Int(v) => Some(*v),
            _ => None,
        }
    }

    #[must_use]
    pub const fn as_f32(&self) -> Option<f32> {
        match self {
            Self::Float(v) => Some(*v),
            Self::Int(v) => Some(*v as f32),
            _ => None,
        }
    }

    #[must_use]
    pub const fn as_bool(&self) -> Option<bool> {
        match self {
            Self::Bool(v) => Some(*v),
            _ => None,
        }
    }

    #[must_use]
    pub fn as_char(&self) -> Option<char> {
        match self {
            Self::Char(c) => Some(*c),
            Self::String(s) => {
                let mut chars = s.chars();
                match (chars.next(), chars.next()) {
                    (Some(c), None) => Some(c),
                    _ => None,
                }
            }
            _ => None,
        }
    }

    #[must_use]
    pub fn as_str(&self) -> Option<&str> {
        match self {
            Self::String(s) => Some(s.as_str()),
            _ => None,
        }
    }

    #[must_use]
    pub fn as_i32_vec(&self) -> Option<&[i32]> {
        match self {
            Self::IntVector(v) => Some(v.as_slice()),
            Self::Array(v) if v.is_empty() => Some(&[]),
            _ => None,
        }
    }

    #[must_use]
    pub fn as_f32_slice(&self) -> Option<&[f32]> {
        match self {
            Self::FloatArray(v) => Some(v.as_slice()),
            Self::Array(v) if v.is_empty() => Some(&[]),
            _ => None,
        }
    }

    #[must_use]
    pub fn as_str_vec(&self) -> Option<&[String]> {
        match self {
            Self::StringVector(v) => Some(v.as_slice()),
            Self::Array(v) if v.is_empty() => Some(&[]),
            _ => None,
        }
    }

    #[must_use]
    pub fn as_file(&self) -> Option<&DsonDocument> {
        match self {
            Self::File(doc) => Some(doc.as_ref()),
            _ => None,
        }
    }

    #[must_use]
    pub fn as_opaque(&self) -> Option<&[u8]> {
        match self {
            Self::Opaque(bytes) => Some(bytes.as_slice()),
            _ => None,
        }
    }

    #[must_use]
    pub const fn as_two_int(&self) -> Option<(i32, i32)> {
        match self {
            Self::TwoInt(a, b) => Some((*a, *b)),
            _ => None,
        }
    }

    #[must_use]
    pub const fn as_two_bool(&self) -> Option<(bool, bool)> {
        match self {
            Self::TwoBool(a, b) => Some((*a, *b)),
            _ => None,
        }
    }

    /// Collect paths and byte lengths of any `Opaque` leaf nodes (including inside embedded files).
    #[must_use]
    pub fn collect_opaque_paths(&self) -> Vec<(String, usize)> {
        let mut out = Vec::new();
        self.collect_opaque_inner("", &mut out);
        out
    }

    fn collect_opaque_inner(&self, prefix: &str, out: &mut Vec<(String, usize)>) {
        match self {
            Self::Opaque(bytes) => out.push((prefix.to_owned(), bytes.len())),
            Self::Object(entries) => {
                for (k, v) in entries {
                    let next = if prefix.is_empty() {
                        k.clone()
                    } else {
                        format!("{prefix}/{k}")
                    };
                    v.collect_opaque_inner(&next, out);
                }
            }
            Self::File(doc) => doc.root.collect_opaque_inner(prefix, out),
            Self::Array(items) => {
                for (idx, item) in items.iter().enumerate() {
                    item.collect_opaque_inner(&format!("{prefix}[{idx}]"), out);
                }
            }
            _ => {}
        }
    }
}
