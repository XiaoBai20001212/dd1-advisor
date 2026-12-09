use crate::error::DsonError;
use crate::value::{DsonDocument, DsonValue, SourceFormat};

/// Detect whether raw file bytes represent a plaintext JSON save file (first non-WS byte is `{`).
#[must_use]
pub fn is_plaintext_json(bytes: &[u8]) -> bool {
    let stripped = strip_utf8_bom(bytes);
    stripped
        .iter()
        .copied()
        .find(|b| !b.is_ascii_whitespace())
        .is_some_and(|b| b == b'{')
}

/// Parse a plaintext JSON save file into the unified `DsonDocument` representation.
pub fn parse_plaintext(bytes: &[u8]) -> Result<DsonDocument, DsonError> {
    let stripped = strip_utf8_bom(bytes);
    let json: serde_json::Value = serde_json::from_slice(stripped)?;
    Ok(DsonDocument {
        format: SourceFormat::PlaintextJson,
        header: None,
        root_name: None,
        root: convert_json_value(json),
    })
}

fn strip_utf8_bom(bytes: &[u8]) -> &[u8] {
    bytes.strip_prefix(&[0xEF, 0xBB, 0xBF]).unwrap_or(bytes)
}

fn convert_json_value(value: serde_json::Value) -> DsonValue {
    match value {
        serde_json::Value::Null => DsonValue::Null,
        serde_json::Value::Bool(b) => DsonValue::Bool(b),
        serde_json::Value::Number(n) => convert_number(&n),
        serde_json::Value::String(s) => DsonValue::String(s),
        serde_json::Value::Array(arr) => convert_array(arr),
        serde_json::Value::Object(map) => {
            let entries = map
                .into_iter()
                .map(|(k, v)| (k, convert_json_value(v)))
                .collect();
            DsonValue::Object(entries)
        }
    }
}

fn convert_number(n: &serde_json::Number) -> DsonValue {
    if let Some(i32_val) = number_as_dson_i32(n) {
        return DsonValue::Int(i32_val);
    }
    DsonValue::Float(n.as_f64().unwrap_or(0.0) as f32)
}

fn number_as_dson_i32(n: &serde_json::Number) -> Option<i32> {
    if let Some(i) = n.as_i64() {
        if let Ok(v) = i32::try_from(i) {
            return Some(v);
        }
        if let Ok(u) = u32::try_from(i) {
            return Some(u as i32);
        }
    }
    if let Some(u) = n.as_u64() {
        if let Ok(u32_val) = u32::try_from(u) {
            return Some(u32_val as i32);
        }
    }
    None
}

fn convert_array(arr: Vec<serde_json::Value>) -> DsonValue {
    if arr.is_empty() {
        return DsonValue::Array(Vec::new());
    }
    if arr
        .iter()
        .all(|v| v.as_number().and_then(number_as_dson_i32).is_some())
    {
        let ints = arr
            .into_iter()
            .filter_map(|v| v.as_number().and_then(number_as_dson_i32))
            .collect();
        return DsonValue::IntVector(ints);
    }
    if arr.iter().all(serde_json::Value::is_string) {
        let strs = arr
            .into_iter()
            .filter_map(|v| v.as_str().map(str::to_owned))
            .collect();
        return DsonValue::StringVector(strs);
    }
    if arr.iter().all(serde_json::Value::is_number) {
        let floats = arr
            .into_iter()
            .filter_map(|v| v.as_f64().map(|f| f as f32))
            .collect();
        return DsonValue::FloatArray(floats);
    }
    DsonValue::Array(arr.into_iter().map(convert_json_value).collect())
}
