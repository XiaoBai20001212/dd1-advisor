use std::collections::BTreeMap;

/// Typed scalar value parsed from a `.darkest` line record.
#[derive(Debug, Clone, PartialEq)]
pub enum DarkestValue {
    Bool(bool),
    Int(i64),
    Float(f64),
    String(String),
}

impl DarkestValue {
    #[must_use]
    pub fn as_bool(&self) -> Option<bool> {
        match self {
            Self::Bool(b) => Some(*b),
            Self::Int(i) => Some(*i != 0),
            Self::String(s) if s.eq_ignore_ascii_case("true") => Some(true),
            Self::String(s) if s.eq_ignore_ascii_case("false") => Some(false),
            _ => None,
        }
    }

    #[must_use]
    pub fn as_i64(&self) -> Option<i64> {
        match self {
            Self::Int(i) => Some(*i),
            Self::Float(f) => Some(f.round() as i64),
            Self::String(s) => s.parse::<i64>().ok(),
            Self::Bool(_) => None,
        }
    }

    #[must_use]
    pub fn as_i32(&self) -> Option<i32> {
        self.as_i64().and_then(|v| i32::try_from(v).ok())
    }

    #[must_use]
    pub fn as_u32(&self) -> Option<u32> {
        self.as_i64().and_then(|v| u32::try_from(v).ok())
    }

    #[must_use]
    pub fn as_f64(&self) -> Option<f64> {
        match self {
            Self::Float(f) => Some(*f),
            Self::Int(i) => Some(*i as f64),
            Self::String(s) => parse_percent_or_float(s),
            Self::Bool(_) => None,
        }
    }

    #[must_use]
    pub fn to_text(&self) -> String {
        match self {
            Self::String(s) => s.clone(),
            Self::Int(i) => i.to_string(),
            Self::Float(f) => f.to_string(),
            Self::Bool(b) => b.to_string(),
        }
    }

    #[must_use]
    pub fn to_json_value(&self) -> serde_json::Value {
        match self {
            Self::Bool(b) => serde_json::Value::Bool(*b),
            Self::Int(i) => serde_json::Value::from(*i),
            Self::Float(f) => serde_json::Number::from_f64(*f)
                .map_or(serde_json::Value::Null, serde_json::Value::Number),
            Self::String(s) => serde_json::Value::String(s.clone()),
        }
    }
}

/// One parsed record line from a `.darkest` file (`section: .key val1 val2 ...`).
#[derive(Debug, Clone, PartialEq)]
pub struct DarkestLine {
    pub section: String,
    pub fields: BTreeMap<String, Vec<DarkestValue>>,
}

impl DarkestLine {
    #[must_use]
    pub fn values(&self, key: &str) -> &[DarkestValue] {
        self.fields.get(key).map_or(&[], Vec::as_slice)
    }

    #[must_use]
    pub fn first_str(&self, key: &str) -> Option<String> {
        self.values(key).first().map(DarkestValue::to_text)
    }

    #[must_use]
    pub fn first_f64(&self, key: &str) -> Option<f64> {
        self.values(key).first().and_then(DarkestValue::as_f64)
    }

    #[must_use]
    pub fn first_i32(&self, key: &str) -> Option<i32> {
        self.values(key).first().and_then(DarkestValue::as_i32)
    }

    #[must_use]
    pub fn first_u32(&self, key: &str) -> Option<u32> {
        self.values(key).first().and_then(DarkestValue::as_u32)
    }

    #[must_use]
    pub fn first_bool(&self, key: &str) -> Option<bool> {
        self.values(key).first().and_then(DarkestValue::as_bool)
    }

    #[must_use]
    pub fn all_strings(&self, key: &str) -> Vec<String> {
        self.values(key).iter().map(DarkestValue::to_text).collect()
    }

    #[must_use]
    pub fn all_i32(&self, key: &str) -> Vec<i32> {
        self.values(key)
            .iter()
            .filter_map(DarkestValue::as_i32)
            .collect()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum RawToken {
    Key(String),
    Quoted(String),
    Unquoted(String),
}

/// Parse an entire `.darkest` file into typed section records, skipping blanks and `//` comments.
#[must_use]
pub fn parse_darkest_str(input: &str) -> Vec<DarkestLine> {
    let content = input.strip_prefix('\u{feff}').unwrap_or(input);
    content.lines().filter_map(parse_darkest_line).collect()
}

/// Parse a single `.darkest` line (`section: .key val1 val2 ...`).
#[must_use]
pub fn parse_darkest_line(line: &str) -> Option<DarkestLine> {
    let cleaned = strip_line_comment(line).trim();
    if cleaned.is_empty() {
        return None;
    }

    let colon = cleaned.find(':')?;
    let section = cleaned[..colon].trim();
    if section.is_empty() || section.contains(char::is_whitespace) {
        return None;
    }

    let tokens = tokenize_rest(&cleaned[colon + 1..]);
    let mut fields: BTreeMap<String, Vec<DarkestValue>> = BTreeMap::new();
    let mut current_key: Option<String> = None;

    for token in tokens {
        match token {
            RawToken::Key(k) => {
                fields.entry(k.clone()).or_default();
                current_key = Some(k);
            }
            RawToken::Quoted(s) => {
                if let Some(ref key) = current_key {
                    fields
                        .entry(key.clone())
                        .or_default()
                        .push(DarkestValue::String(s));
                }
            }
            RawToken::Unquoted(raw) => {
                if let Some(ref key) = current_key {
                    fields
                        .entry(key.clone())
                        .or_default()
                        .push(parse_unquoted_value(&raw));
                }
            }
        }
    }

    Some(DarkestLine {
        section: section.to_owned(),
        fields,
    })
}

/// Parse rank digits such as `"4321"` or `"21"` into ordered ranks `[4, 3, 2, 1]`.
#[must_use]
pub fn parse_launch_ranks(spec: &str) -> Vec<u8> {
    spec.bytes()
        .filter_map(|b| match b {
            b'1'..=b'4' => Some(b - b'0'),
            _ => None,
        })
        .collect()
}

fn strip_line_comment(line: &str) -> &str {
    let bytes = line.as_bytes();
    let mut in_quotes = false;
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'"' {
            in_quotes = !in_quotes;
        } else if !in_quotes && i + 1 < bytes.len() && bytes[i] == b'/' && bytes[i + 1] == b'/' {
            return &line[..i];
        }
        i += 1;
    }
    line
}

fn tokenize_rest(rest: &str) -> Vec<RawToken> {
    let mut tokens = Vec::new();
    let bytes = rest.as_bytes();
    let mut i = 0;

    while i < bytes.len() {
        while i < bytes.len() && bytes[i].is_ascii_whitespace() {
            i += 1;
        }
        if i >= bytes.len() {
            break;
        }

        if bytes[i] == b'"' {
            let (quoted, next_idx) = read_quoted(rest, i);
            tokens.push(RawToken::Quoted(quoted));
            i = next_idx;
        } else {
            let start = i;
            while i < bytes.len() && !bytes[i].is_ascii_whitespace() && bytes[i] != b'"' {
                i += 1;
            }
            split_dirty_token(&rest[start..i], &mut tokens);
        }
    }
    tokens
}

fn read_quoted(input: &str, start_quote: usize) -> (String, usize) {
    let mut out = String::new();
    let mut chars = input[start_quote + 1..].char_indices();
    let mut end_rel = input.len() - (start_quote + 1);

    while let Some((idx, ch)) = chars.next() {
        if ch == '\\' {
            if let Some((_, escaped)) = chars.next() {
                out.push(escaped);
            }
            continue;
        }
        if ch == '"' {
            end_rel = idx + 1;
            break;
        }
        out.push(ch);
    }
    (out, start_quote + 1 + end_rel)
}

/// Split concatenated dirty tokens such as `1234.is_user_selected_targets`, `false.queue`,
/// or `-33%.on_hit` without breaking decimal numbers like `12.5%` or `223.75%`.
fn split_dirty_token(raw: &str, out: &mut Vec<RawToken>) {
    let bytes = raw.as_bytes();
    let mut seg_start = 0;
    let mut i = 0;

    while i < bytes.len() {
        if bytes[i] == b'.' && is_key_start(bytes, i) && i > seg_start {
            push_segment(&raw[seg_start..i], out);
            seg_start = i;
        }
        i += 1;
    }
    if seg_start < raw.len() {
        push_segment(&raw[seg_start..], out);
    }
}

fn is_key_start(bytes: &[u8], dot_idx: usize) -> bool {
    dot_idx + 1 < bytes.len()
        && (bytes[dot_idx + 1].is_ascii_alphabetic() || bytes[dot_idx + 1] == b'_')
}

fn push_segment(seg: &str, out: &mut Vec<RawToken>) {
    let bytes = seg.as_bytes();
    if seg.len() > 1 && bytes[0] == b'.' && is_key_start(bytes, 0) {
        out.push(RawToken::Key(seg[1..].to_owned()));
    } else if !seg.is_empty() {
        out.push(RawToken::Unquoted(seg.to_owned()));
    }
}

fn parse_unquoted_value(raw: &str) -> DarkestValue {
    if raw.eq_ignore_ascii_case("true") {
        return DarkestValue::Bool(true);
    }
    if raw.eq_ignore_ascii_case("false") {
        return DarkestValue::Bool(false);
    }
    if let Some(num) = raw.strip_suffix('%') {
        if let Ok(v) = num.parse::<f64>() {
            return DarkestValue::Float(v / 100.0);
        }
    }
    if let Ok(i) = raw.parse::<i64>() {
        return DarkestValue::Int(i);
    }
    if let Ok(f) = raw.parse::<f64>() {
        return DarkestValue::Float(f);
    }
    DarkestValue::String(raw.to_owned())
}

fn parse_percent_or_float(raw: &str) -> Option<f64> {
    if let Some(num) = raw.strip_suffix('%') {
        num.parse::<f64>().ok().map(|v| v / 100.0)
    } else {
        raw.parse::<f64>().ok()
    }
}
