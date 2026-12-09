use serde::{Deserialize, Serialize};

/// Recommended party member placement, skills, and trinkets for a quest.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct PartyMemberPlan {
    pub position: u8,
    pub hero_guid: u32,
    pub name: String,
    pub hero_class: String,
    pub class_name_zh: String,
    pub is_recruit_from_coach: bool,
    #[serde(default)]
    pub recommended_skills: Vec<SkillPlanItem>,
    #[serde(default)]
    pub recommended_trinkets: Vec<TrinketRef>,
    pub role_note: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct SkillPlanItem {
    pub id: String,
    pub name_zh: String,
    pub already_unlocked: bool,
    pub unlock_cost: u32,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct TrinketRef {
    pub id: String,
    pub name_zh: String,
}

/// Steady and budget provisioning plans plus curio cheatsheet for a quest.
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct ProvisionPlanSet {
    #[serde(default)]
    pub free_from_heroes: Vec<FreeHeroItem>,
    pub steady_plan: ProvisionPlan,
    pub budget_plan: ProvisionPlan,
    pub curio_cheatsheet: CurioCheatsheet,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct FreeHeroItem {
    pub item_id: String,
    pub name_zh: String,
    pub qty: u32,
    pub source: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct ProvisionPlan {
    pub total_cost: u32,
    #[serde(default)]
    pub items: Vec<ProvisionItem>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct ProvisionItem {
    pub item_id: String,
    pub name_zh: String,
    pub qty: u32,
    pub unit_price: u32,
    pub reason: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct CurioCheatsheet {
    #[serde(default)]
    pub must_use_item: Vec<CurioItemTip>,
    #[serde(default)]
    pub safe_barehand: Vec<CurioBarehandTip>,
    #[serde(default)]
    pub avoid: Vec<CurioAvoidTip>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct CurioItemTip {
    pub curio_zh: String,
    pub item_zh: String,
    pub effect: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct CurioBarehandTip {
    pub curio_zh: String,
    pub effect: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct CurioAvoidTip {
    pub curio_zh: String,
    pub warning: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct BossCheckItem {
    pub name: String,
    pub passed: bool,
    pub detail: String,
}
