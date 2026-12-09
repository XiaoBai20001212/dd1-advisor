use std::fmt::Write;

/// Darkest Dungeon 1 string hash function (multiplier 53 over raw bytes, wrapping 32-bit signed).
///
/// Matches the verified engine hash used across `Meta2.name_hash` and `persist.upgrades.json`
/// `tree_id` fields (including non-UTF-8 raw map room keys such as `b"roo\x80"`).
#[must_use]
pub fn dd_hash(bytes: &[u8]) -> i32 {
    let mut h: i32 = 0;
    for &b in bytes {
        h = h.wrapping_mul(53).wrapping_add(i32::from(b));
    }
    h
}

/// Convert raw key/string bytes into a UTF-8 `String` without panicking or losing invalid bytes.
///
/// Valid UTF-8 sequences are preserved verbatim; invalid bytes are escaped as `\xNN`
/// (for example, `b"roo\x80"` becomes `"roo\\x80"`).
#[must_use]
pub fn escape_lossless_bytes(bytes: &[u8]) -> String {
    if let Ok(valid) = std::str::from_utf8(bytes) {
        return valid.to_owned();
    }

    let mut out = String::with_capacity(bytes.len() + 8);
    let mut rest = bytes;
    while !rest.is_empty() {
        match std::str::from_utf8(rest) {
            Ok(valid) => {
                out.push_str(valid);
                break;
            }
            Err(err) => {
                let valid_len = err.valid_up_to();
                if valid_len > 0 {
                    if let Ok(prefix) = std::str::from_utf8(&rest[..valid_len]) {
                        out.push_str(prefix);
                    }
                }
                let invalid_len = err.error_len().unwrap_or(rest.len() - valid_len);
                for &b in &rest[valid_len..valid_len + invalid_len] {
                    let _ = write!(&mut out, "\\x{b:02x}");
                }
                rest = &rest[valid_len + invalid_len..];
            }
        }
    }
    out
}
