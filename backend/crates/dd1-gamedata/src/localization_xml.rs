use std::collections::BTreeMap;

/// Strip `{?...}` translator comments and `{colour_start|...}` / `{colour_end}` colour tags.
#[must_use]
pub fn clean_localization_text(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut rest = raw;

    while let Some(open) = rest.find('{') {
        out.push_str(&rest[..open]);
        let after_open = &rest[open..];
        if let Some(close) = after_open.find('}') {
            let tag = &after_open[..=close];
            if should_strip_brace_tag(tag) {
                rest = &after_open[close + 1..];
                continue;
            }
            out.push_str(tag);
            rest = &after_open[close + 1..];
        } else {
            out.push_str(after_open);
            return out;
        }
    }
    out.push_str(rest);
    out
}

/// Include only PC single-player `*.string_table.xml` files; exclude PVP arena and console/mobile tables.
pub(crate) fn is_pc_campaign_string_table_xml(file_name: &str) -> bool {
    let lower = file_name.to_ascii_lowercase();
    let Some(stem) = lower.strip_suffix(".string_table.xml") else {
        return false;
    };
    if stem == "arena_base" || stem.starts_with("arena_") {
        return false;
    }
    const EXCLUDED_PLATFORM_STEMS: &[&str] =
        &["psn", "ps4", "vita", "switch", "xb1", "ios", "apple_inapps"];
    if EXCLUDED_PLATFORM_STEMS.contains(&stem) {
        return false;
    }
    !EXCLUDED_PLATFORM_STEMS
        .iter()
        .any(|p| stem.contains(&format!("_{p}")) || stem.starts_with(&format!("{p}_")))
}

pub(crate) fn parse_schinese_xml(
    xml: &str,
    base_entries: &mut BTreeMap<String, Vec<String>>,
    pc_overrides: &mut BTreeMap<String, Vec<String>>,
) {
    let content = xml.strip_prefix('\u{feff}').unwrap_or(xml);
    let mut cursor = content;

    while let Some(lang_start) = find_schinese_open_tag(cursor) {
        let after_open = &cursor[lang_start..];
        let Some(tag_end) = after_open.find('>') else {
            break;
        };
        let body_start = &after_open[tag_end + 1..];
        let Some(lang_close) = body_start.find("</language>") else {
            break;
        };
        parse_language_entries(&body_start[..lang_close], base_entries, pc_overrides);
        cursor = &body_start[lang_close + "</language>".len()..];
    }
}

fn should_strip_brace_tag(tag: &str) -> bool {
    tag.starts_with("{?")
        || tag.starts_with("{colour_start|")
        || tag == "{colour_end}"
        || tag == "{/colour}"
}

fn find_schinese_open_tag(input: &str) -> Option<usize> {
    let mut offset = 0;
    while let Some(pos) = input[offset..].find("<language") {
        let abs = offset + pos;
        let tail = &input[abs..];
        let end = tail.find('>')?;
        let header = &tail[..=end];
        if header.contains("id=\"schinese\"") || header.contains("id='schinese'") {
            return Some(abs);
        }
        offset = abs + end + 1;
    }
    None
}

fn parse_language_entries(
    body: &str,
    base_entries: &mut BTreeMap<String, Vec<String>>,
    pc_overrides: &mut BTreeMap<String, Vec<String>>,
) {
    let mut cursor = body;
    while !cursor.is_empty() {
        let Some(lt_pos) = cursor.find('<') else {
            break;
        };
        let tail = &cursor[lt_pos..];
        if let Some(after_comment) = tail.strip_prefix("<!--") {
            let Some(end_c) = after_comment.find("-->") else {
                break;
            };
            cursor = &after_comment[end_c + 3..];
            continue;
        }
        if !is_entry_open_tag(tail) {
            cursor = &tail[1..];
            continue;
        }
        let Some(open_end) = find_tag_close_gt(tail) else {
            break;
        };
        let open_tag = &tail[..=open_end];
        let after_tag = &tail[open_end + 1..];
        if is_self_closing_tag(open_tag) {
            // Self-closing `<entry id="..." />`: advance past tag without eating following entries.
            cursor = after_tag;
            continue;
        }
        let Some((raw_body, rest)) = read_until_entry_close(after_tag) else {
            break;
        };
        if let Some(id) = extract_xml_attr(open_tag, "id") {
            let text = clean_localization_text(&extract_entry_text(raw_body));
            insert_localized_entry(&id, text, base_entries, pc_overrides);
        }
        cursor = rest;
    }
}

fn is_entry_open_tag(s: &str) -> bool {
    let Some(rest) = s.strip_prefix("<entry") else {
        return false;
    };
    rest.as_bytes()
        .first()
        .is_some_and(|b| b.is_ascii_whitespace() || *b == b'>' || *b == b'/')
}

/// Find the closing `>` of an XML start tag while ignoring `>` inside quoted attribute values.
fn find_tag_close_gt(tag_slice: &str) -> Option<usize> {
    let bytes = tag_slice.as_bytes();
    let mut quote: Option<u8> = None;
    for (idx, &b) in bytes.iter().enumerate() {
        match quote {
            Some(q) if b == q => quote = None,
            Some(_) => {}
            None if b == b'"' || b == b'\'' => quote = Some(b),
            None if b == b'>' => return Some(idx),
            None => {}
        }
    }
    None
}

fn is_self_closing_tag(open_tag: &str) -> bool {
    open_tag
        .strip_suffix('>')
        .is_some_and(|inner| inner.trim_end().ends_with('/'))
}

/// Locate `</entry>` while skipping any `<![CDATA[ ... ]]>` spans cleanly.
fn read_until_entry_close(after_tag: &str) -> Option<(&str, &str)> {
    const CLOSE_TAG: &str = "</entry>";
    const CDATA_OPEN: &str = "<![CDATA[";
    const CDATA_CLOSE: &str = "]]>";

    let mut pos = 0usize;
    while pos < after_tag.len() {
        let slice = &after_tag[pos..];
        let next_close = slice.find(CLOSE_TAG)?;
        if let Some(next_cdata) = slice.find(CDATA_OPEN) {
            if next_cdata < next_close {
                let cdata_body = &slice[next_cdata + CDATA_OPEN.len()..];
                let cdata_end = cdata_body.find(CDATA_CLOSE)?;
                pos += next_cdata + CDATA_OPEN.len() + cdata_end + CDATA_CLOSE.len();
                continue;
            }
        }
        let close_abs = pos + next_close;
        return Some((
            &after_tag[..close_abs],
            &after_tag[close_abs + CLOSE_TAG.len()..],
        ));
    }
    None
}

fn insert_localized_entry(
    raw_id: &str,
    value: String,
    base_entries: &mut BTreeMap<String, Vec<String>>,
    pc_overrides: &mut BTreeMap<String, Vec<String>>,
) {
    if let Some(stripped) = raw_id.strip_prefix("[pc]") {
        pc_overrides
            .entry(stripped.to_owned())
            .or_default()
            .push(value);
        return;
    }
    if raw_id.starts_with('[') && raw_id.contains(']') {
        return;
    }
    base_entries
        .entry(raw_id.to_owned())
        .or_default()
        .push(value);
}

fn extract_xml_attr(open_tag: &str, attr_name: &str) -> Option<String> {
    let double_pat = format!("{attr_name}=\"");
    if let Some(idx) = open_tag.find(&double_pat) {
        let rest = &open_tag[idx + double_pat.len()..];
        let end = rest.find('"')?;
        return Some(rest[..end].to_owned());
    }
    let single_pat = format!("{attr_name}='");
    if let Some(idx) = open_tag.find(&single_pat) {
        let rest = &open_tag[idx + single_pat.len()..];
        let end = rest.find('\'')?;
        return Some(rest[..end].to_owned());
    }
    None
}

fn extract_entry_text(raw: &str) -> String {
    let trimmed = raw.trim();
    if let Some(start) = trimmed.find("<![CDATA[") {
        let body = &trimmed[start + "<![CDATA[".len()..];
        if let Some(end) = body.find("]]>") {
            return body[..end].to_owned();
        }
    }
    unescape_xml_entities(trimmed)
}

fn unescape_xml_entities(text: &str) -> String {
    text.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&apos;", "'")
        .replace("&amp;", "&")
}
