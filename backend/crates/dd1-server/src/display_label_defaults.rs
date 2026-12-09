//! Official Simplified Chinese fallback label tables used by `display_labels.rs` when synthetic
//! test `GameData` lacks full `localization_zh` XML entries (`WAVE2_DESIGN.md` §4.1).

pub(crate) const BASE_BUILDINGS: &[(&str, &str)] = &[
    ("abbey", "教堂"),
    ("blacksmith", "铁匠铺"),
    ("camping_trainer", "生存大师"),
    ("graveyard", "墓园"),
    ("guild", "公会"),
    ("nomad_wagon", "游牧民货车"),
    ("sanitarium", "疗养院"),
    ("stage_coach", "驿站马车"),
    ("statue", "先祖回忆录"),
    ("tavern", "酒馆"),
];

pub(crate) const BASE_DUNGEONS: &[(&str, &str)] = &[
    ("crypts", "遗迹"),
    ("weald", "荒野"),
    ("warrens", "兽窟"),
    ("cove", "海湾"),
    ("darkestdungeon", "极暗地牢"),
    ("town", "小镇"),
    ("tutorial", "老路"),
];

pub(crate) const BASE_HEIRLOOMS: &[(&str, &str, &str)] = &[
    ("bust", "雕像", "雕"),
    ("portrait", "画像", "画"),
    ("deed", "地契", "契"),
    ("crest", "纹章", "纹"),
];

pub(crate) const BASE_TRINKET_RARITIES: &[(&str, &str)] = &[
    ("darkest_dungeon", "极暗地牢"),
    ("ancestral", "先祖"),
    ("ancestral_shambler", "先祖"),
    ("trophy", "猎获"),
    ("crow", "尖叫魔"),
    ("very_rare", "非常稀有"),
    ("collector", "非常稀有"),
    ("courtier", "非常稀有"),
    ("madman", "非常稀有"),
    ("rare", "稀有"),
    ("uncommon", "优良"),
    ("common", "普通"),
    ("very_common", "普通"),
    ("kickstarter", "Kickstarter赞助者"),
];

pub(crate) const BASE_UPGRADE_TREES: &[(&str, &str)] = &[
    ("abbey.flagellation", "忏悔室"),
    ("abbey.meditation", "回廊"),
    ("abbey.prayer", "布道厅"),
    ("blacksmith.armour", "护甲工匠"),
    ("blacksmith.cost", "煅炉"),
    ("blacksmith.weapon", "武器工匠"),
    ("camping_trainer.cost", "篝火"),
    ("guild.cost", "训练技法"),
    ("guild.skill_levels", "导师水平"),
    ("nomad_wagon.cost", "贸易网络"),
    ("nomad_wagon.numitems", "货车容量"),
    ("sanitarium.cost", "医学藏书"),
    ("sanitarium.disease_quirk_cost", "医疗设备"),
    ("sanitarium.slots", "病房"),
    ("stage_coach.numrecruits", "驿站马车网络"),
    ("stage_coach.rostersize", "英雄兵舍"),
    ("stage_coach.upgraded_recruits", "熟手招募"),
    ("tavern.bar", "吧台"),
    ("tavern.brothel", "妓院"),
    ("tavern.gambling", "赌场"),
];

pub(crate) const BASE_RESISTANCES: &[(&str, &str)] = &[
    ("bleed", "流血"),
    ("poison", "腐蚀"),
    ("stun", "眩晕"),
    ("debuff", "减益"),
    ("move", "位移"),
    ("disease", "疾病"),
    ("death_blow", "致死"),
    ("trap", "陷阱"),
];

pub(crate) const BASE_QUEST_TYPES: &[(&str, &str)] = &[
    ("cleanse", "清理战斗"),
    ("explore", "探索房间"),
    ("kill_boss", "讨伐首领"),
    ("boss", "讨伐首领"),
    ("gather", "收集物资"),
    ("collect", "收集物资"),
    ("activate", "激活奇物"),
    ("inventory_activate", "激活奇物"),
    ("plot_quest", "剧情首领"),
    ("tutorial", "教学任务"),
    ("town_invasion", "城镇保卫"),
    ("endless", "无尽收割"),
];
