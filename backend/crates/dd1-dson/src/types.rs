/// Hardcoded field type hints resolved by reverse-suffix path matching (`docs/SPECS.md` §1.5).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FieldTypeHint {
    Char,
    File,
    Float,
    IntVector,
    StringVector,
    FloatArray,
    TwoInt,
    TwoBool,
}

const CHAR_PATHS: &[&[&str]] = &[&["requirement_code"]];

const FILE_PATHS: &[&[&str]] = &[&["raw_data"], &["static_save"]];

const FLOAT_PATHS: &[&[&str]] = &[
    &["current_hp"],
    &["m_Stress"],
    &["roster.timestamp"],
    &["torchlight"],
    &["ambush_start_torchlight"],
    &["totalelapsed"],
    &["start_elapsed_time"],
    &["shard_consume_percent"],
    &["heirloom_gain_multiplier"],
    &["nomad_wagon_trinket_discount"],
    &["resolve_xp_per_wave_kill"],
    &["previous_monster_class_hp"],
    &["chance_of_loot"],
    &["chance_sum"],
    &["party", "scoutChance_all"],
    &["party", "scoutModifier_all"],
    &["party", "scoutChance_room"],
    &["party", "scoutModifier_room"],
    &["party", "scoutChance_corridor"],
    &["party", "scoutModifier_corridor"],
    &["actor", "stunned"],
    &["actor", "buff_group", "*", "amount"],
    &["battle", "initiative", "heroes", "*", "initiative"],
    &["battle", "initiative", "monsters", "*", "initiative"],
    &["chapters", "*", "*", "percent"],
    &["chapters", "*", "*", "stress"],
    &["non_rolled_additional_chances", "*", "chance"],
    &["rarity_table", "*", "chance"],
    &["chances", "*"],
    &["stat_database", "*", "entries", "*", "time_stamp"],
    &["stat_database", "*", "entries", "*", "value"],
    &["wave_logic", "waveDungeons", "*", "randomChance"],
    &["wave_logic", "waveDungeons", "*", "currentChance"],
    &["wave_logic", "waveDungeons", "*", "baseChance"],
    &["wave_logic", "shardRewardMultiplier"],
    &["wave_logic", "timeUntilTransition"],
    &["wave_logic", "elapsedTime"],
];

const INT_VECTOR_PATHS: &[&[&str]] = &[
    &["read_page_indexes"],
    &["raid_read_page_indexes"],
    &["raid_unread_page_indexes"],
    &["dungeons_unlocked"],
    &["played_video_list"],
    &["trinket_retention_ids"],
    &["last_party_guids"],
    &["dungeon_history"],
    &["buff_group_guids"],
    &["added_buffs"],
    &["result_event_history"],
    &["dead_hero_entries"],
    &["additional_mash_disabled_infestation_monster_class_ids"],
    &["mash", "valid_additional_mash_entry_indexes"],
    &["party", "heroes"],
    &["skill_cooldown_keys"],
    &["skill_cooldown_values"],
    &["bufferedSpawningSlotsAvailable"],
    &["curioGroups", "*", "curios"],
    &["curioGroups", "*", "curio_table_entries"],
    &["raid_finish_quirk_monster_class_ids"],
    &["narration_audio_event_queue_tags"],
    &["dispatched_events"],
    &["backer_heroes", "*", "combat_skills"],
    &["backer_heroes", "*", "camping_skills"],
    &["backer_heroes", "*", "quirks"],
];

const STRING_VECTOR_PATHS: &[&[&str]] = &[
    &["goal_ids"],
    &["progression_goal_ids"],
    &["roaming_dungeon_2_ids", "*", "s"],
    &["quirk_group"],
    &["backgroundNames"],
    &["backgroundGroups", "*", "backgrounds"],
    &["backgroundGroups", "*", "background_table_entries"],
];

const FLOAT_ARRAY_PATHS: &[&[&str]] = &[
    &["map", "bounds"],
    &["areas", "*", "bounds"],
    &["areas", "*", "tiles", "*", "mappos"],
    &["areas", "*", "tiles", "*", "sidepos"],
];

const TWO_INT_PATHS: &[&[&str]] = &[&["killRange"]];

/// Resolve a hardcoded DSON field type from the current object key path via reverse-suffix matching.
#[must_use]
pub fn lookup_field_type(path: &[String]) -> Option<FieldTypeHint> {
    if matches_any(path, CHAR_PATHS) {
        return Some(FieldTypeHint::Char);
    }
    if matches_any(path, FILE_PATHS) {
        return Some(FieldTypeHint::File);
    }
    if matches_any(path, FLOAT_ARRAY_PATHS) {
        return Some(FieldTypeHint::FloatArray);
    }
    if matches_any(path, TWO_INT_PATHS) {
        return Some(FieldTypeHint::TwoInt);
    }
    if matches_profile_option_two_bool(path) {
        return Some(FieldTypeHint::TwoBool);
    }
    if matches_any(path, FLOAT_PATHS) {
        return Some(FieldTypeHint::Float);
    }
    if matches_any(path, INT_VECTOR_PATHS) {
        return Some(FieldTypeHint::IntVector);
    }
    if matches_any(path, STRING_VECTOR_PATHS) {
        return Some(FieldTypeHint::StringVector);
    }
    None
}

fn matches_profile_option_two_bool(path: &[String]) -> bool {
    if !matches_suffix(path, &["profile_options", "values", "*"]) {
        return false;
    }
    match path.last().map(String::as_str) {
        Some("town_events" | "never_again") => false,
        Some(_) => true,
        None => false,
    }
}

fn matches_any(path: &[String], patterns: &[&[&str]]) -> bool {
    patterns.iter().any(|pat| matches_suffix(path, pat))
}

fn matches_suffix(path: &[String], pattern: &[&str]) -> bool {
    if path.len() < pattern.len() {
        return false;
    }
    let start = path.len() - pattern.len();
    path[start..]
        .iter()
        .zip(pattern.iter())
        .all(|(seg, pat)| *pat == "*" || seg == pat)
}
