use crate::error::DsonError;
use serde::{Deserialize, Serialize};

/// Binary DSON magic word (`\x01\xb1\x00\x00` little-endian).
pub const DSON_MAGIC: u32 = 0x0000_B101;

/// Fixed DSON binary header size in bytes (16 x `u32` LE).
pub const DSON_HEADER_LEN: usize = 64;

/// Size of one `Meta1` table entry in bytes (4 x `i32` LE).
pub const META1_ENTRY_LEN: usize = 16;

/// Size of one `Meta2` table entry in bytes (3 x `u32` LE).
pub const META2_ENTRY_LEN: usize = 12;

/// Parsed and integrity-checked 64-byte DSON file header.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct DsonHeader {
    pub magic: u32,
    pub revision_build: u32,
    pub header_length: u32,
    pub meta1_size: u32,
    pub meta1_count: u32,
    pub meta1_offset: u32,
    pub meta2_count: u32,
    pub meta2_offset: u32,
    pub data_size: u32,
    pub data_offset: u32,
}

impl DsonHeader {
    /// Extract the engine build number stored in the upper 16 bits of `revision_build`.
    #[must_use]
    pub const fn build_number(&self) -> u16 {
        (self.revision_build >> 16) as u16
    }

    /// Parse and strictly validate the 64-byte header against the total buffer length.
    ///
    /// Guards against torn/partial writes from the game process.
    pub fn parse_and_validate(bytes: &[u8]) -> Result<Self, DsonError> {
        if bytes.len() < DSON_HEADER_LEN {
            return Err(DsonError::TruncatedHeader {
                actual: bytes.len(),
            });
        }

        let header = Self {
            magic: read_u32_le(bytes, 0x00)?,
            revision_build: read_u32_le(bytes, 0x04)?,
            header_length: read_u32_le(bytes, 0x08)?,
            meta1_size: read_u32_le(bytes, 0x10)?,
            meta1_count: read_u32_le(bytes, 0x14)?,
            meta1_offset: read_u32_le(bytes, 0x18)?,
            meta2_count: read_u32_le(bytes, 0x2C)?,
            meta2_offset: read_u32_le(bytes, 0x30)?,
            data_size: read_u32_le(bytes, 0x38)?,
            data_offset: read_u32_le(bytes, 0x3C)?,
        };
        header.validate(bytes.len())?;
        Ok(header)
    }

    fn validate(&self, file_len: usize) -> Result<(), DsonError> {
        if self.magic != DSON_MAGIC {
            return Err(DsonError::InvalidMagic { found: self.magic });
        }
        if self.header_length as usize != DSON_HEADER_LEN {
            return Err(integrity_err(format!(
                "header_length {} != 64",
                self.header_length
            )));
        }
        if self.meta1_offset as usize != DSON_HEADER_LEN {
            return Err(integrity_err(format!(
                "meta1_offset {} != 64",
                self.meta1_offset
            )));
        }

        let expected_m1_size = self
            .meta1_count
            .checked_mul(META1_ENTRY_LEN as u32)
            .ok_or_else(|| integrity_err("meta1_count * 16 overflow".to_string()))?;
        if self.meta1_size != expected_m1_size {
            return Err(integrity_err(format!(
                "meta1_size {} != meta1_count({}) * 16",
                self.meta1_size, self.meta1_count
            )));
        }

        let expected_m2_offset = self
            .meta1_offset
            .checked_add(self.meta1_size)
            .ok_or_else(|| integrity_err("meta2_offset overflow".to_string()))?;
        if self.meta2_offset != expected_m2_offset {
            return Err(integrity_err(format!(
                "meta2_offset {} != meta1_offset + meta1_size ({expected_m2_offset})",
                self.meta2_offset
            )));
        }

        let m2_bytes = self
            .meta2_count
            .checked_mul(META2_ENTRY_LEN as u32)
            .ok_or_else(|| integrity_err("meta2_count * 12 overflow".to_string()))?;
        let expected_data_offset = self
            .meta2_offset
            .checked_add(m2_bytes)
            .ok_or_else(|| integrity_err("data_offset overflow".to_string()))?;
        if self.data_offset != expected_data_offset {
            return Err(integrity_err(format!(
                "data_offset {} != meta2_offset + meta2_count*12 ({expected_data_offset})",
                self.data_offset
            )));
        }

        let expected_file_len = (self.data_offset as usize)
            .checked_add(self.data_size as usize)
            .ok_or_else(|| integrity_err("file length overflow".to_string()))?;
        if file_len != expected_file_len {
            return Err(integrity_err(format!(
                "file_len {file_len} != data_offset + data_size ({expected_file_len})"
            )));
        }
        Ok(())
    }
}

/// Object-node metadata table entry (16 bytes: 4 x `i32` LE).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Meta1Entry {
    pub parent_m1_idx: i32,
    pub m2_idx: i32,
    pub num_direct_children: i32,
    pub num_all_descendants: i32,
}

/// Field/node metadata table entry (12 bytes: `i32` hash + `u32` offset + `u32` bitfield).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Meta2Entry {
    pub name_hash: i32,
    pub data_rel_offset: u32,
    pub field_info: u32,
}

impl Meta2Entry {
    #[must_use]
    pub const fn is_object(&self) -> bool {
        (self.field_info & 0x1) != 0
    }

    /// Length of the inline NUL-terminated key name in payload bytes (includes trailing `\0`).
    #[must_use]
    pub const fn name_len(&self) -> usize {
        ((self.field_info >> 2) & 0x1FF) as usize
    }

    /// Object's index into `Meta1`, explicitly masking off garbage bit 31 (`0x80000000`).
    #[must_use]
    pub const fn meta1_idx(&self) -> usize {
        ((self.field_info >> 11) & 0x000F_FFFF) as usize
    }
}

pub(crate) fn parse_meta1_table(
    bytes: &[u8],
    header: &DsonHeader,
) -> Result<Vec<Meta1Entry>, DsonError> {
    let start = header.meta1_offset as usize;
    let count = header.meta1_count as usize;
    let mut out = Vec::with_capacity(count);
    for i in 0..count {
        let base = start + i * META1_ENTRY_LEN;
        out.push(Meta1Entry {
            parent_m1_idx: read_i32_le(bytes, base)?,
            m2_idx: read_i32_le(bytes, base + 4)?,
            num_direct_children: read_i32_le(bytes, base + 8)?,
            num_all_descendants: read_i32_le(bytes, base + 12)?,
        });
    }
    Ok(out)
}

pub(crate) fn parse_meta2_table(
    bytes: &[u8],
    header: &DsonHeader,
) -> Result<Vec<Meta2Entry>, DsonError> {
    let start = header.meta2_offset as usize;
    let count = header.meta2_count as usize;
    let mut out = Vec::with_capacity(count);
    for i in 0..count {
        let base = start + i * META2_ENTRY_LEN;
        out.push(Meta2Entry {
            name_hash: read_i32_le(bytes, base)?,
            data_rel_offset: read_u32_le(bytes, base + 4)?,
            field_info: read_u32_le(bytes, base + 8)?,
        });
    }
    Ok(out)
}

pub(crate) fn read_u32_le(bytes: &[u8], offset: usize) -> Result<u32, DsonError> {
    let slice = bytes
        .get(offset..offset + 4)
        .ok_or_else(|| DsonError::OutOfBounds {
            context: format!("u32 at offset {offset}"),
        })?;
    let arr: [u8; 4] = slice.try_into().map_err(|_| DsonError::OutOfBounds {
        context: format!("u32 array at offset {offset}"),
    })?;
    Ok(u32::from_le_bytes(arr))
}

pub(crate) fn read_i32_le(bytes: &[u8], offset: usize) -> Result<i32, DsonError> {
    Ok(read_u32_le(bytes, offset)? as i32)
}

pub(crate) fn read_f32_le(bytes: &[u8], offset: usize) -> Result<f32, DsonError> {
    Ok(f32::from_bits(read_u32_le(bytes, offset)?))
}

fn integrity_err(detail: String) -> DsonError {
    DsonError::IntegrityMismatch { detail }
}
