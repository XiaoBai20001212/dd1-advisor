use crate::error::DsonError;
use crate::hash::escape_lossless_bytes;
use crate::header::{
    parse_meta1_table, parse_meta2_table, read_f32_le, read_i32_le, read_u32_le, DsonHeader,
    Meta1Entry, Meta2Entry, DSON_MAGIC,
};
use crate::parse_bytes;
use crate::types::{lookup_field_type, FieldTypeHint};
use crate::value::{DsonDocument, DsonValue, SourceFormat};

const MAX_NESTING_DEPTH: usize = 128;
const DSON_MAGIC_BYTES: [u8; 4] = DSON_MAGIC.to_le_bytes();

struct BinaryContext<'a> {
    meta1: Vec<Meta1Entry>,
    meta2: Vec<Meta2Entry>,
    payload: &'a [u8],
    sorted_offsets: Vec<u32>,
}

/// Parse a binary DSON byte slice into a lossless `DsonDocument`.
pub fn parse_binary(bytes: &[u8]) -> Result<DsonDocument, DsonError> {
    let header = DsonHeader::parse_and_validate(bytes)?;
    let meta1 = parse_meta1_table(bytes, &header)?;
    let meta2 = parse_meta2_table(bytes, &header)?;
    let payload =
        bytes
            .get(header.data_offset as usize..)
            .ok_or_else(|| DsonError::OutOfBounds {
                context: "payload start".to_string(),
            })?;

    if meta1.is_empty() || meta2.is_empty() {
        return Ok(DsonDocument {
            format: SourceFormat::BinaryDson,
            header: Some(header),
            root_name: None,
            root: DsonValue::Object(Vec::new()),
        });
    }

    let sorted_offsets = build_sorted_offsets(&meta2, payload.len())?;
    let ctx = BinaryContext {
        meta1,
        meta2,
        payload,
        sorted_offsets,
    };

    let root_m2 = ctx.meta2[0];
    if !root_m2.is_object() {
        return Err(DsonError::MalformedStructure {
            detail: "meta2[0] is not an object node".to_string(),
        });
    }

    let root_name = read_key_name(&ctx, root_m2)?;
    let mut cursor = 0usize;
    let mut path = Vec::new();
    let root = parse_object_node(&ctx, &mut cursor, &mut path, 0)?;

    Ok(DsonDocument {
        format: SourceFormat::BinaryDson,
        header: Some(header),
        root_name: Some(root_name),
        root,
    })
}

fn build_sorted_offsets(meta2: &[Meta2Entry], payload_len: usize) -> Result<Vec<u32>, DsonError> {
    let mut offsets = Vec::with_capacity(meta2.len());
    for entry in meta2 {
        if entry.data_rel_offset as usize > payload_len {
            return Err(DsonError::OutOfBounds {
                context: format!(
                    "meta2 data_rel_offset {} > payload_len {payload_len}",
                    entry.data_rel_offset
                ),
            });
        }
        offsets.push(entry.data_rel_offset);
    }
    offsets.sort_unstable();
    offsets.dedup();
    Ok(offsets)
}

fn parse_object_node(
    ctx: &BinaryContext<'_>,
    cursor: &mut usize,
    path: &mut Vec<String>,
    depth: usize,
) -> Result<DsonValue, DsonError> {
    if depth > MAX_NESTING_DEPTH {
        return Err(DsonError::MalformedStructure {
            detail: "exceeded maximum DSON nesting depth".to_string(),
        });
    }
    let obj_m2 = *ctx
        .meta2
        .get(*cursor)
        .ok_or_else(|| DsonError::InvalidMetaIndex {
            context: format!("meta2 cursor {}", *cursor),
        })?;
    let m1_idx = obj_m2.meta1_idx();
    let m1 = *ctx
        .meta1
        .get(m1_idx)
        .ok_or_else(|| DsonError::InvalidMetaIndex {
            context: format!("meta1 index {m1_idx}"),
        })?;
    if m1.num_direct_children < 0 {
        return Err(DsonError::MalformedStructure {
            detail: format!("negative num_direct_children {}", m1.num_direct_children),
        });
    }

    *cursor += 1;
    let child_count = m1.num_direct_children as usize;
    let mut children = Vec::with_capacity(child_count);
    for _ in 0..child_count {
        let child_m2 = *ctx
            .meta2
            .get(*cursor)
            .ok_or_else(|| DsonError::InvalidMetaIndex {
                context: format!("child meta2 cursor {}", *cursor),
            })?;
        let key = read_key_name(ctx, child_m2)?;
        path.push(key.clone());
        let val = if child_m2.is_object() {
            parse_object_node(ctx, cursor, path, depth + 1)?
        } else {
            let leaf = parse_leaf_node(ctx, child_m2, path)?;
            *cursor += 1;
            leaf
        };
        path.pop();
        children.push((key, val));
    }
    Ok(DsonValue::Object(children))
}

fn read_key_name(ctx: &BinaryContext<'_>, entry: Meta2Entry) -> Result<String, DsonError> {
    let offset = entry.data_rel_offset as usize;
    let name_len = entry.name_len();
    if name_len == 0 {
        return Err(DsonError::MalformedStructure {
            detail: format!("zero name_len at payload offset {offset}"),
        });
    }
    let raw_end = offset + name_len;
    let key_bytes = ctx
        .payload
        .get(offset..raw_end - 1)
        .ok_or_else(|| DsonError::OutOfBounds {
            context: format!("key name at offset {offset} len {name_len}"),
        })?;
    Ok(escape_lossless_bytes(key_bytes))
}

fn next_field_end(ctx: &BinaryContext<'_>, offset: u32) -> usize {
    match ctx.sorted_offsets.binary_search(&offset) {
        Ok(idx) if idx + 1 < ctx.sorted_offsets.len() => ctx.sorted_offsets[idx + 1] as usize,
        _ => ctx.payload.len(),
    }
}

fn parse_leaf_node(
    ctx: &BinaryContext<'_>,
    entry: Meta2Entry,
    path: &[String],
) -> Result<DsonValue, DsonError> {
    let offset = entry.data_rel_offset as usize;
    let end = next_field_end(ctx, entry.data_rel_offset);
    let val_unaligned = offset + entry.name_len();
    if val_unaligned > end || end > ctx.payload.len() {
        return Err(DsonError::OutOfBounds {
            context: format!(
                "leaf slice {val_unaligned}..{end} for path {}",
                path.join("/")
            ),
        });
    }

    let raw = &ctx.payload[val_unaligned..end];
    let hint = lookup_field_type(path);
    if raw.is_empty() {
        return Ok(DsonValue::Opaque(Vec::new()));
    }
    if raw.len() == 1 {
        return Ok(match hint {
            Some(FieldTypeHint::Char) => DsonValue::Char(char::from(raw[0])),
            _ => DsonValue::Bool(raw[0] != 0),
        });
    }

    let pad = (4 - (val_unaligned % 4)) % 4;
    if pad >= raw.len() {
        return Ok(DsonValue::Opaque(raw.to_vec()));
    }
    let aligned = &raw[pad..];
    decode_aligned_leaf(aligned, hint)
}

fn decode_aligned_leaf(
    aligned: &[u8],
    hint: Option<FieldTypeHint>,
) -> Result<DsonValue, DsonError> {
    if is_embedded_file(aligned, hint) {
        return decode_embedded_file(aligned);
    }
    if let Some(typed) = decode_with_hint(aligned, hint)? {
        return Ok(typed);
    }
    Ok(decode_heuristic(aligned))
}

fn is_embedded_file(aligned: &[u8], hint: Option<FieldTypeHint>) -> bool {
    matches!(hint, Some(FieldTypeHint::File))
        || (aligned.len() >= 8 && aligned[4..8] == DSON_MAGIC_BYTES)
}

fn decode_embedded_file(aligned: &[u8]) -> Result<DsonValue, DsonError> {
    if aligned.len() < 4 {
        return Ok(DsonValue::Opaque(aligned.to_vec()));
    }
    let byte_len = read_u32_le(aligned, 0)? as usize;
    if byte_len == 0 {
        return Ok(DsonValue::File(Box::new(DsonDocument {
            format: SourceFormat::BinaryDson,
            header: None,
            root_name: None,
            root: DsonValue::Object(Vec::new()),
        })));
    }
    let end = 4usize
        .checked_add(byte_len)
        .ok_or_else(|| DsonError::OutOfBounds {
            context: "embedded DSON length overflow".to_string(),
        })?;
    let sub_bytes = aligned.get(4..end).ok_or_else(|| DsonError::OutOfBounds {
        context: format!(
            "embedded DSON slice 4..{end} (aligned len {})",
            aligned.len()
        ),
    })?;
    let doc = parse_bytes(sub_bytes)?;
    Ok(DsonValue::File(Box::new(doc)))
}

fn decode_with_hint(
    aligned: &[u8],
    hint: Option<FieldTypeHint>,
) -> Result<Option<DsonValue>, DsonError> {
    let Some(hint) = hint else {
        return Ok(None);
    };
    let parsed = match hint {
        FieldTypeHint::Float if aligned.len() == 4 => {
            Some(DsonValue::Float(read_f32_le(aligned, 0)?))
        }
        FieldTypeHint::IntVector => decode_int_vector(aligned),
        FieldTypeHint::StringVector => decode_string_vector(aligned),
        FieldTypeHint::FloatArray => decode_float_array(aligned),
        FieldTypeHint::TwoInt if aligned.len() == 8 => Some(DsonValue::TwoInt(
            read_i32_le(aligned, 0)?,
            read_i32_le(aligned, 4)?,
        )),
        FieldTypeHint::TwoBool => decode_two_bool(aligned),
        FieldTypeHint::Char
        | FieldTypeHint::File
        | FieldTypeHint::Float
        | FieldTypeHint::TwoInt => None,
    };
    Ok(parsed)
}

fn decode_heuristic(aligned: &[u8]) -> DsonValue {
    if aligned.len() == 4 {
        if let Ok(v) = read_i32_le(aligned, 0) {
            return DsonValue::Int(v);
        }
    }
    if let Some(s) = decode_nul_string(aligned) {
        return DsonValue::String(s);
    }
    DsonValue::Opaque(aligned.to_vec())
}

fn decode_int_vector(aligned: &[u8]) -> Option<DsonValue> {
    if aligned.len() < 4 {
        return None;
    }
    let count = read_u32_le(aligned, 0).ok()? as usize;
    let needed = count.checked_mul(4)?.checked_add(4)?;
    if needed > aligned.len() || aligned.len() - needed >= 4 {
        return None;
    }
    let mut out = Vec::with_capacity(count);
    for i in 0..count {
        out.push(read_i32_le(aligned, 4 + i * 4).ok()?);
    }
    Some(DsonValue::IntVector(out))
}

fn decode_string_vector(aligned: &[u8]) -> Option<DsonValue> {
    if aligned.len() < 4 {
        return None;
    }
    let count = read_u32_le(aligned, 0).ok()? as usize;
    let mut pos = 4usize;
    let mut out = Vec::with_capacity(count);
    for _ in 0..count {
        pos = pos.checked_add(3)? & !3;
        let slen = read_u32_le(aligned, pos).ok()? as usize;
        pos = pos.checked_add(4)?;
        let end = pos.checked_add(slen)?;
        if slen == 0 || end > aligned.len() {
            return None;
        }
        let raw_str = &aligned[pos..end];
        let trimmed = raw_str.strip_suffix(&[0])?;
        out.push(escape_lossless_bytes(trimmed));
        pos = end;
    }
    if aligned.len().checked_sub(pos)? >= 4 {
        return None;
    }
    Some(DsonValue::StringVector(out))
}

fn decode_float_array(aligned: &[u8]) -> Option<DsonValue> {
    if !aligned.len().is_multiple_of(4) {
        return None;
    }
    let count = aligned.len() / 4;
    let mut out = Vec::with_capacity(count);
    for i in 0..count {
        out.push(read_f32_le(aligned, i * 4).ok()?);
    }
    Some(DsonValue::FloatArray(out))
}

fn decode_two_bool(aligned: &[u8]) -> Option<DsonValue> {
    if aligned.len() != 8 {
        return None;
    }
    let a = read_u32_le(aligned, 0).ok()?;
    let b = read_u32_le(aligned, 4).ok()?;
    if a <= 1 && b <= 1 {
        Some(DsonValue::TwoBool(a != 0, b != 0))
    } else {
        None
    }
}

fn decode_nul_string(aligned: &[u8]) -> Option<String> {
    if aligned.len() < 5 {
        return None;
    }
    let slen = read_u32_le(aligned, 0).ok()? as usize;
    if slen == 0 {
        return None;
    }
    let end = 4usize.checked_add(slen)?;
    if end > aligned.len() || aligned.len() - end >= 4 {
        return None;
    }
    if aligned[end - 1] != 0 {
        return None;
    }
    let body = &aligned[4..end - 1];
    if body.contains(&0) {
        return None;
    }
    // Guard against misclassifying unknown 8-byte integer pairs/vectors (e.g. `(1, 0)` or `(2, 1)`)
    // as padded short strings when trailing alignment bytes are present.
    if aligned.len() > end {
        if slen == 1 && aligned.len() == 8 && aligned[4..8] == [0, 0, 0, 0] {
            return None;
        }
        if body
            .iter()
            .any(|&b| b < 0x20 && !matches!(b, b'\t' | b'\n' | b'\r'))
        {
            return None;
        }
    }
    Some(escape_lossless_bytes(body))
}
