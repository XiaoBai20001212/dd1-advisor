use dd1_dson::{
    dd_hash, escape_lossless_bytes, parse_bytes, DsonError, DsonValue, Meta2Entry, SourceFormat,
    DSON_HEADER_LEN, DSON_MAGIC,
};

type TestResult = Result<(), Box<dyn std::error::Error>>;

/// Minimal builder for synthetic DSON binary test fixtures.
struct RawDsonBuilder {
    meta1: Vec<[i32; 4]>,
    meta2: Vec<(i32, u32, u32)>,
    payload: Vec<u8>,
}

impl RawDsonBuilder {
    fn new() -> Self {
        Self {
            meta1: Vec::new(),
            meta2: Vec::new(),
            payload: Vec::new(),
        }
    }

    fn push_object(
        &mut self,
        key: &[u8],
        parent_m1: i32,
        direct_children: i32,
        all_descendants: i32,
        set_bit31_garbage: bool,
    ) -> usize {
        let m1_idx = self.meta1.len();
        let m2_idx = self.meta2.len();
        self.meta1
            .push([parent_m1, m2_idx as i32, direct_children, all_descendants]);
        let offset = self.payload.len() as u32;
        self.payload.extend_from_slice(key);
        self.payload.push(0);
        let name_len = (key.len() + 1) as u32;
        let mut field_info = 1u32 | (name_len << 2) | ((m1_idx as u32) << 11);
        if set_bit31_garbage {
            field_info |= 0x8000_0000;
        }
        self.meta2.push((dd_hash(key), offset, field_info));
        m1_idx
    }

    fn push_leaf_raw(&mut self, key: &[u8], raw_value: &[u8]) {
        let offset = self.payload.len() as u32;
        self.payload.extend_from_slice(key);
        self.payload.push(0);
        self.payload.extend_from_slice(raw_value);
        let name_len = (key.len() + 1) as u32;
        let field_info = name_len << 2;
        self.meta2.push((dd_hash(key), offset, field_info));
    }

    fn push_leaf_aligned_with_garbage(&mut self, key: &[u8], aligned_value: &[u8], garbage: u8) {
        let offset = self.payload.len() as u32;
        self.payload.extend_from_slice(key);
        self.payload.push(0);
        let unaligned = self.payload.len();
        let pad = (4 - (unaligned % 4)) % 4;
        self.payload.extend(std::iter::repeat_n(garbage, pad));
        self.payload.extend_from_slice(aligned_value);
        let name_len = (key.len() + 1) as u32;
        let field_info = name_len << 2;
        self.meta2.push((dd_hash(key), offset, field_info));
    }

    fn build(self) -> Vec<u8> {
        let m1_count = self.meta1.len() as u32;
        let m1_size = m1_count * 16;
        let m1_offset = DSON_HEADER_LEN as u32;
        let m2_count = self.meta2.len() as u32;
        let m2_offset = m1_offset + m1_size;
        let data_offset = m2_offset + m2_count * 12;
        let data_size = self.payload.len() as u32;

        let mut header = [0u32; 16];
        header[0] = DSON_MAGIC;
        header[1] = 28385u32 << 16;
        header[2] = DSON_HEADER_LEN as u32;
        header[4] = m1_size;
        header[5] = m1_count;
        header[6] = m1_offset;
        header[11] = m2_count;
        header[12] = m2_offset;
        header[14] = data_size;
        header[15] = data_offset;

        let mut out = Vec::with_capacity((data_offset + data_size) as usize);
        for w in header {
            out.extend_from_slice(&w.to_le_bytes());
        }
        for m1 in self.meta1 {
            for v in m1 {
                out.extend_from_slice(&v.to_le_bytes());
            }
        }
        for (h, off, info) in self.meta2 {
            out.extend_from_slice(&h.to_le_bytes());
            out.extend_from_slice(&off.to_le_bytes());
            out.extend_from_slice(&info.to_le_bytes());
        }
        out.extend_from_slice(&self.payload);
        out
    }
}

#[test]
fn dd_hash_matches_engine_verified_values() {
    assert_eq!(dd_hash(b""), 0);
    assert_eq!(dd_hash(b"base_root"), 1_183_861_218);
    // Non-UTF-8 raw byte hashing must match wrapping multiplier 53 without panicking.
    let expected = i32::from(b'r')
        .wrapping_mul(53)
        .wrapping_add(i32::from(b'o'))
        .wrapping_mul(53)
        .wrapping_add(i32::from(b'o'))
        .wrapping_mul(53)
        .wrapping_add(0x80);
    assert_eq!(dd_hash(b"roo\x80"), expected);
    assert_eq!(escape_lossless_bytes(b"roo\x80"), "roo\\x80");
}

#[test]
fn header_integrity_rejects_truncated_and_corrupt_buffers() {
    assert!(matches!(
        parse_bytes(&[0x01, 0xB1, 0x00]),
        Err(DsonError::TruncatedHeader { actual: 3 })
    ));

    let mut b = RawDsonBuilder::new();
    b.push_object(b"base_root", -1, 0, 0, false);
    let valid = b.build();

    let mut bad_magic = valid.clone();
    bad_magic[0] = 0xFF;
    assert!(matches!(
        parse_bytes(&bad_magic),
        Err(DsonError::InvalidMagic { .. })
    ));

    let torn = &valid[..valid.len() - 1];
    assert!(matches!(
        parse_bytes(torn),
        Err(DsonError::IntegrityMismatch { .. })
    ));
}

#[test]
fn non_monotonic_offsets_bit31_mask_and_nonzero_padding() -> TestResult {
    let mut b = RawDsonBuilder::new();
    b.push_object(b"base_root", -1, 3, 4, true);
    // Child 1: nested object with bit 31 garbage set
    let child_m1 = b.push_object(b"sub", 0, 1, 1, true);
    assert_eq!(child_m1, 1);
    b.push_leaf_aligned_with_garbage(b"m_Stress", &42.5f32.to_le_bytes(), 0xCC);
    // Child 2 & Child 3: write payload in reverse order so meta2 offsets are non-monotonic!
    let off_b = b.payload.len() as u32;
    b.payload.extend_from_slice(b"second\0");
    let pad_b = (4 - (b.payload.len() % 4)) % 4;
    b.payload.extend(std::iter::repeat_n(0xDE, pad_b));
    b.payload.extend_from_slice(&200i32.to_le_bytes());

    let off_a = b.payload.len() as u32;
    b.payload.extend_from_slice(b"first\0");
    let pad_a = (4 - (b.payload.len() % 4)) % 4;
    b.payload.extend(std::iter::repeat_n(0xAD, pad_a));
    b.payload.extend_from_slice(&100i32.to_le_bytes());

    // Push `first` (higher offset) BEFORE `second` (lower offset) in meta2!
    b.meta2.push((dd_hash(b"first"), off_a, 6u32 << 2));
    b.meta2.push((dd_hash(b"second"), off_b, 7u32 << 2));

    let entry_with_bit31 = Meta2Entry {
        name_hash: 0,
        data_rel_offset: 0,
        field_info: 0x8000_0000 | (5u32 << 11) | (4u32 << 2) | 1,
    };
    assert_eq!(entry_with_bit31.meta1_idx(), 5);

    let doc = parse_bytes(&b.build())?;
    assert_eq!(doc.format, SourceFormat::BinaryDson);
    assert_eq!(
        doc.get_path(&["sub", "m_Stress"])
            .and_then(DsonValue::as_f32),
        Some(42.5)
    );
    assert_eq!(doc.get("first").and_then(DsonValue::as_i32), Some(100));
    assert_eq!(doc.get("second").and_then(DsonValue::as_i32), Some(200));
    Ok(())
}

#[test]
fn unaligned_1byte_string_vector_float_array_and_empty_vectors() -> TestResult {
    let mut b = RawDsonBuilder::new();
    b.push_object(b"base_root", -1, 9, 10, false);

    // 1-byte unaligned fields: requirement_code -> Char, flag -> Bool
    b.push_leaf_raw(b"requirement_code", b"2");
    b.push_leaf_raw(b"is_purchased", &[1]);

    // Multi-element StringVector with per-element 4B alignment + non-zero padding
    let mut sv = Vec::new();
    sv.extend_from_slice(&3u32.to_le_bytes());
    // elem 0: "a\0" (slen = 2) + 2 bytes garbage pad
    sv.extend_from_slice(&2u32.to_le_bytes());
    sv.extend_from_slice(b"a\0");
    sv.extend_from_slice(&[0xFE, 0xED]);
    // elem 1: "\0" (empty string, slen = 1) + 3 bytes garbage pad
    sv.extend_from_slice(&1u32.to_le_bytes());
    sv.extend_from_slice(b"\0");
    sv.extend_from_slice(&[0xAA, 0xBB, 0xCC]);
    // elem 2: "hero_quest\0" (slen = 11)
    sv.extend_from_slice(&11u32.to_le_bytes());
    sv.extend_from_slice(b"hero_quest\0");
    b.push_leaf_aligned_with_garbage(b"goal_ids", &sv, 0x77);

    // Headerless FloatArray under map/bounds
    b.push_object(b"map", 0, 1, 1, false);
    let mut fa = Vec::new();
    for v in [1.5f32, -2.25, 10.0, 20.5] {
        fa.extend_from_slice(&v.to_le_bytes());
    }
    b.push_leaf_aligned_with_garbage(b"bounds", &fa, 0x55);

    // Empty IntVector vs plain Int(0)
    b.push_leaf_aligned_with_garbage(b"dungeon_history", &0u32.to_le_bytes(), 0x11);
    b.push_leaf_aligned_with_garbage(b"plain_zero", &0i32.to_le_bytes(), 0x11);

    // Non-UTF-8 key + TwoInt + Opaque fallback
    b.push_leaf_aligned_with_garbage(b"roo\x80", &7i32.to_le_bytes(), 0x22);
    let mut two_int = Vec::new();
    two_int.extend_from_slice(&3i32.to_le_bytes());
    two_int.extend_from_slice(&9i32.to_le_bytes());
    b.push_leaf_aligned_with_garbage(b"killRange", &two_int, 0x33);
    b.push_leaf_aligned_with_garbage(b"mystery_blob", &[0x99, 0x88, 0x77, 0x66, 0x55, 0x44], 0x44);

    let doc = parse_bytes(&b.build())?;
    assert_eq!(
        doc.get("requirement_code").and_then(DsonValue::as_char),
        Some('2')
    );
    assert_eq!(
        doc.get("is_purchased").and_then(DsonValue::as_bool),
        Some(true)
    );
    assert_eq!(
        doc.get("goal_ids").and_then(DsonValue::as_str_vec),
        Some(["a".to_string(), String::new(), "hero_quest".to_string()].as_slice())
    );
    assert_eq!(
        doc.get_path(&["map", "bounds"])
            .and_then(DsonValue::as_f32_slice),
        Some([1.5f32, -2.25, 10.0, 20.5].as_slice())
    );
    assert_eq!(
        doc.get("dungeon_history").and_then(DsonValue::as_i32_vec),
        Some([].as_slice())
    );
    assert_eq!(doc.get("plain_zero").and_then(DsonValue::as_i32), Some(0));
    assert_eq!(doc.get("roo\\x80").and_then(DsonValue::as_i32), Some(7));
    assert_eq!(
        doc.get("killRange").and_then(DsonValue::as_two_int),
        Some((3, 9))
    );
    assert_eq!(
        doc.get("mystery_blob").and_then(DsonValue::as_opaque),
        Some([0x99u8, 0x88, 0x77, 0x66, 0x55, 0x44].as_slice())
    );
    Ok(())
}

#[test]
fn embedded_dson_duplicate_keys_and_plaintext_json() -> TestResult {
    // Build inner DSON representing a hero's raw_data
    let mut inner = RawDsonBuilder::new();
    inner.push_object(b"base_root", -1, 1, 1, false);
    let mut name_str = Vec::new();
    name_str.extend_from_slice(&9u32.to_le_bytes());
    name_str.extend_from_slice(b"Reynauld\0");
    inner.push_leaf_aligned_with_garbage(b"hero_name", &name_str, 0x12);
    let inner_bytes = inner.build();

    // Build outer DSON embedding inner DSON under `raw_data` plus duplicate sibling keys
    let mut outer = RawDsonBuilder::new();
    outer.push_object(b"base_root", -1, 3, 3, false);
    let mut embedded = Vec::with_capacity(4 + inner_bytes.len());
    embedded.extend_from_slice(&(inner_bytes.len() as u32).to_le_bytes());
    embedded.extend_from_slice(&inner_bytes);
    outer.push_leaf_aligned_with_garbage(b"raw_data", &embedded, 0x99);
    outer.push_leaf_aligned_with_garbage(b"dup", &1i32.to_le_bytes(), 0x00);
    outer.push_leaf_aligned_with_garbage(b"dup", &2i32.to_le_bytes(), 0x00);

    let doc = parse_bytes(&outer.build())?;
    assert!(doc.get("raw_data").and_then(DsonValue::as_file).is_some());
    assert_eq!(
        doc.get_path(&["raw_data", "hero_name"])
            .and_then(DsonValue::as_str),
        Some("Reynauld")
    );
    let dups: Vec<i32> = doc
        .get_all("dup")
        .into_iter()
        .filter_map(DsonValue::as_i32)
        .collect();
    assert_eq!(dups, vec![1, 2]);

    // Plaintext JSON with UTF-8 BOM
    let json = b"\xEF\xBB\xBF{\"version\":2,\"data\":{\"estatename\":\"Darkest\",\"inraid\":true,\"ids\":[1,2]}}";
    let pdoc = parse_bytes(json)?;
    assert_eq!(pdoc.format, SourceFormat::PlaintextJson);
    assert_eq!(
        pdoc.get_path(&["data", "estatename"])
            .and_then(DsonValue::as_str),
        Some("Darkest")
    );
    assert_eq!(
        pdoc.get_path(&["data", "ids"])
            .and_then(DsonValue::as_i32_vec),
        Some([1, 2].as_slice())
    );
    Ok(())
}

#[test]
fn profile_options_two_bool_vs_string_siblings() -> TestResult {
    let mut b = RawDsonBuilder::new();
    b.push_object(b"base_root", -1, 1, 4, false);
    b.push_object(b"profile_options", 0, 1, 3, false);
    b.push_object(b"values", 1, 2, 2, false);

    let mut tb = Vec::new();
    tb.extend_from_slice(&1u32.to_le_bytes());
    tb.extend_from_slice(&0u32.to_le_bytes());
    b.push_leaf_aligned_with_garbage(b"corpses", &tb, 0xAB);

    let mut te = Vec::new();
    te.extend_from_slice(&5u32.to_le_bytes());
    te.extend_from_slice(b"true\0");
    b.push_leaf_aligned_with_garbage(b"town_events", &te, 0xCD);

    let doc = parse_bytes(&b.build())?;
    assert_eq!(
        doc.get_path(&["profile_options", "values", "corpses"])
            .and_then(DsonValue::as_two_bool),
        Some((true, false))
    );
    assert_eq!(
        doc.get_path(&["profile_options", "values", "town_events"])
            .and_then(DsonValue::as_str),
        Some("true")
    );
    Ok(())
}

#[test]
fn precision_fixes_float_paths_unknown_8b_opaque_padded_string_and_plaintext_u32() -> TestResult {
    let mut b = RawDsonBuilder::new();
    b.push_object(b"base_root", -1, 5, 6, false);

    // 1. Float path: roster.timestamp & party/scoutChance_all
    b.push_leaf_aligned_with_garbage(b"roster.timestamp", &1234.5f32.to_le_bytes(), 0x11);
    b.push_object(b"party", 0, 1, 1, false);
    b.push_leaf_aligned_with_garbage(b"scoutChance_all", &0.33f32.to_le_bytes(), 0x22);

    // 2. Unknown 8B vector (1, 0) must stay Opaque instead of being swallowed as TwoBool or ""
    let mut unknown_vec = Vec::new();
    unknown_vec.extend_from_slice(&1u32.to_le_bytes());
    unknown_vec.extend_from_slice(&0u32.to_le_bytes());
    b.push_leaf_aligned_with_garbage(b"unknown_8b_flags", &unknown_vec, 0x33);

    // 3. String with 2-byte trailing alignment padding (4 + 6 = 10 -> padded to 12)
    let mut padded_str = Vec::new();
    padded_str.extend_from_slice(&6u32.to_le_bytes());
    padded_str.extend_from_slice(b"hello\0");
    padded_str.extend_from_slice(&[0xAA, 0xBB]);
    b.push_leaf_aligned_with_garbage(b"padded_note", &padded_str, 0x44);

    // 4. Malformed StringVector missing trailing NUL must fall back to Opaque
    let mut bad_sv = Vec::new();
    bad_sv.extend_from_slice(&1u32.to_le_bytes());
    bad_sv.extend_from_slice(&3u32.to_le_bytes());
    bad_sv.extend_from_slice(b"abc"); // missing \0
    b.push_leaf_aligned_with_garbage(b"goal_ids", &bad_sv, 0x55);

    let doc = parse_bytes(&b.build())?;
    assert_eq!(
        doc.get("roster.timestamp").and_then(DsonValue::as_f32),
        Some(1234.5)
    );
    assert!(
        (doc.get_path(&["party", "scoutChance_all"])
            .and_then(DsonValue::as_f32)
            .ok_or("missing scoutChance_all")?
            - 0.33)
            .abs()
            < 1e-6
    );
    assert!(
        doc.get("unknown_8b_flags")
            .and_then(DsonValue::as_opaque)
            .is_some(),
        "unknown 8B vector must stay Opaque"
    );
    assert_eq!(
        doc.get("padded_note").and_then(DsonValue::as_str),
        Some("hello")
    );
    assert!(
        doc.get("goal_ids").and_then(DsonValue::as_opaque).is_some(),
        "StringVector missing trailing NUL must not decode as StringVector"
    );

    // 5. Plaintext JSON: u32 > i32::MAX hash -> bitwise i32, single-char string -> as_char(), empty [] -> vec
    let unsigned_hash: u32 = 3_000_000_000;
    let json = format!(
        r#"{{"tree_id": {unsigned_hash}, "requirement_code": "3", "empty_list": [], "hashes": [{unsigned_hash}, 42]}}"#
    );
    let pdoc = parse_bytes(json.as_bytes())?;
    assert_eq!(
        pdoc.get("tree_id").and_then(DsonValue::as_i32),
        Some(unsigned_hash as i32)
    );
    assert_eq!(
        pdoc.get("requirement_code").and_then(DsonValue::as_char),
        Some('3')
    );
    assert_eq!(
        pdoc.get("empty_list").and_then(DsonValue::as_i32_vec),
        Some([].as_slice())
    );
    assert_eq!(
        pdoc.get("empty_list").and_then(DsonValue::as_str_vec),
        Some([].as_slice())
    );
    assert_eq!(
        pdoc.get("hashes").and_then(DsonValue::as_i32_vec),
        Some([unsigned_hash as i32, 42].as_slice())
    );
    Ok(())
}
