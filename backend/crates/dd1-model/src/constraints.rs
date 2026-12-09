use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

const VALID_HEIRLOOM_TYPES: [&str; 4] = ["bust", "portrait", "deed", "crest"];
const MIN_AMORTIZATION_WEEKS: f64 = 8.0;
const MAX_AMORTIZATION_WEEKS: f64 = 16.0;

/// Expedition light strategy controlling combat simulation and loot/provision curves.
#[derive(Debug, Clone, Copy, Default, Serialize, Deserialize, PartialEq, Eq, Hash)]
#[serde(rename_all = "snake_case")]
pub enum TorchStrategy {
    #[default]
    Radiant,
    Dim,
    Torchless,
}

impl TorchStrategy {
    /// Canonical lowercase wire name (`radiant` / `dim` / `torchless`).
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Radiant => "radiant",
            Self::Dim => "dim",
            Self::Torchless => "torchless",
        }
    }

    /// Representative torch level (`85.0` / `35.0` / `0.0`).
    #[must_use]
    pub const fn torch_level(self) -> f64 {
        match self {
            Self::Radiant => 85.0,
            Self::Dim => 35.0,
            Self::Torchless => 0.0,
        }
    }
}

/// Hypothetical heirloom exchange forced during a What-if simulation (`z_{e,0} >= count`).
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct HypotheticalExchange {
    pub from_type: String,
    pub to_type: String,
    pub count: u32,
}

/// Unified What-if scenario constraints shared across Rust, Python, and Web (`WAVE2_DESIGN.md` §4.4).
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct ScenarioConstraints {
    pub pin_quest_index: Option<u32>,
    pub pin_heroes: Vec<u32>,
    pub ban_heroes: Vec<u32>,
    pub keep_heroes: Vec<u32>,
    pub torch_strategy: Option<TorchStrategy>,
    pub gold_reserve_floor: Option<u32>,
    pub pin_actions: Vec<String>,
    pub ban_actions: Vec<String>,
    pub hypothetical_exchanges: Vec<HypotheticalExchange>,
    pub amortization_weeks: Option<f64>,
    pub skip_town_spending: bool,
}

impl ScenarioConstraints {
    /// Whether no What-if constraint is active.
    #[must_use]
    pub fn is_empty(&self) -> bool {
        *self == Self::default()
    }

    /// Sort and deduplicate collection fields in place for deterministic hashing and comparison.
    pub fn normalize(&mut self) {
        for ids in [
            &mut self.pin_heroes,
            &mut self.ban_heroes,
            &mut self.keep_heroes,
        ] {
            ids.sort_unstable();
            ids.dedup();
        }
        for actions in [&mut self.pin_actions, &mut self.ban_actions] {
            actions.iter_mut().for_each(|s| {
                let t = s.trim();
                if t.len() != s.len() {
                    *s = t.to_string();
                }
            });
            actions.sort();
            actions.dedup();
        }
        self.hypothetical_exchanges.sort();
        self.hypothetical_exchanges.dedup();
    }

    /// Return a canonically sorted and deduplicated copy.
    #[must_use]
    pub fn normalized(&self) -> Self {
        let mut copy = self.clone();
        copy.normalize();
        copy
    }

    /// Run static conflict checks independent of any live save snapshot.
    pub fn validate(&self) -> Result<(), String> {
        let norm = self.normalized();
        if norm.pin_heroes.len() > 4 {
            return Err("锁定出征英雄不能超过 4 名".to_string());
        }
        let banned: BTreeSet<u32> = norm.ban_heroes.iter().copied().collect();
        if let Some(guid) = norm.pin_heroes.iter().find(|g| banned.contains(g)) {
            return Err(format!("英雄 #{guid} 不能同时锁定出征和排除出征"));
        }
        if norm.pin_actions.iter().any(String::is_empty)
            || norm.ban_actions.iter().any(String::is_empty)
        {
            return Err("城镇动作 ID 不能为空".to_string());
        }
        let banned_act: BTreeSet<&str> = norm.ban_actions.iter().map(String::as_str).collect();
        if let Some(a) = norm
            .pin_actions
            .iter()
            .find(|x| banned_act.contains(x.as_str()))
        {
            return Err(format!("城镇动作 {a} 不能同时强制执行和禁止执行"));
        }
        validate_exchanges(&norm.hypothetical_exchanges)?;
        if let Some(w) = norm.amortization_weeks {
            if !w.is_finite() || !(MIN_AMORTIZATION_WEEKS..=MAX_AMORTIZATION_WEEKS).contains(&w) {
                return Err("折旧窗口 amortization_weeks 须在 8 到 16 周之间".to_string());
            }
        }
        Ok(())
    }
}

fn validate_exchanges(exchanges: &[HypotheticalExchange]) -> Result<(), String> {
    for ex in exchanges {
        let (from, to) = (ex.from_type.as_str(), ex.to_type.as_str());
        if ex.count == 0 {
            return Err("模拟传家宝兑换次数必须大于 0".to_string());
        }
        if !VALID_HEIRLOOM_TYPES.contains(&from) || !VALID_HEIRLOOM_TYPES.contains(&to) {
            return Err(format!("不支持的传家宝兑换类型：{from} -> {to}"));
        }
        if from == to {
            return Err(format!("传家宝兑换源与目标不能相同：{from}"));
        }
    }
    Ok(())
}
