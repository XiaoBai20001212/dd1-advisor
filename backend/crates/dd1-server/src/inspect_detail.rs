use crate::inspect::{join_or_none, InspectError, InspectResult};
use crate::labels::{
    difficulty_zh, length_zh, provision_tier_zh, risk_level_zh, strategy_role_label_zh,
    torch_strategy_zh, warning_severity_zh,
};
use crate::runtime::AdvisorBundle;
use dd1_gamedata::LocalizationRef;
use dd1_model::{CurioDef, GameData, QuestRecommendation};
use std::fmt::Write as _;

pub(crate) fn inspect_route(
    bundle: &AdvisorBundle,
    raw_id: &str,
) -> Result<InspectResult, InspectError> {
    let rank = raw_id
        .parse::<u32>()
        .map_err(|_| InspectError::NotFound(format!("路线排名须为正整数，收到：`{raw_id}`")))?;

    let rec = bundle
        .plan_state
        .plan
        .quest_recommendations
        .iter()
        .find(|r| r.rank == rank)
        .ok_or_else(|| InspectError::NotFound(format!("当前锁定计划中不存在第 {rank} 名路线")))?;

    Ok(InspectResult {
        schema_version: dd1_model::SCHEMA_VERSION,
        kind: "route".to_owned(),
        id: rank.to_string(),
        markdown: format_route_markdown(rec),
        data: serde_json::to_value(rec).unwrap_or(serde_json::Value::Null),
    })
}

pub(crate) fn inspect_curio(
    bundle: &AdvisorBundle,
    raw_dungeon: &str,
) -> Result<InspectResult, InspectError> {
    let (canonical_id, csv_region, title_zh) =
        normalize_curio_region(raw_dungeon, &bundle.gamedata).ok_or_else(|| {
            InspectError::NotFound(format!(
                "未识别的奇物区域 `{raw_dungeon}`，可选：crypts(遗迹) | weald(荒野) | warrens(兽窟) | cove(海湾) | darkestdungeon(极暗地牢) | all(全部含通用)，或当前已装 DLC 区域"
            ))
        })?;

    let mut regional: Vec<&CurioDef> = Vec::new();
    let mut general: Vec<&CurioDef> = Vec::new();
    for curio in bundle.gamedata.curios.values() {
        if curio.id.starts_with("tutorial_") || curio.display_name.starts_with("Tutorial ") {
            continue;
        }
        if csv_region == "ALL" {
            if curio.region.eq_ignore_ascii_case("ALL") {
                general.push(curio);
            } else {
                regional.push(curio);
            }
        } else if curio.region.eq_ignore_ascii_case(&csv_region) {
            // Specific dungeon query returns ONLY that region's exclusive curios to save tokens.
            regional.push(curio);
        }
    }

    regional.sort_by(|a, b| {
        a.region
            .cmp(&b.region)
            .then_with(|| a.name_zh.cmp(&b.name_zh))
    });
    general.sort_by(|a, b| a.name_zh.cmp(&b.name_zh));

    let mut out = String::with_capacity(1024);
    if csv_region == "ALL" {
        let _ = writeln!(
            out,
            "# 全区域奇物完整速查（通用 {} 项 / 区域专属 {} 项）",
            general.len(),
            regional.len()
        );
        write_curio_group(&mut out, "通用奇物", &general);
        if !regional.is_empty() {
            write_curio_group(&mut out, "各区域专属奇物", &regional);
        }
    } else {
        let _ = writeln!(out, "# {title_zh}专属奇物速查（{} 项）", regional.len());
        write_curio_group(&mut out, "专属奇物", &regional);
        out.push_str("\n提示：查看含通用奇物的完整列表请运行 inspect curio all\n");
    }

    Ok(InspectResult {
        schema_version: dd1_model::SCHEMA_VERSION,
        kind: "curio".to_owned(),
        id: canonical_id.to_owned(),
        markdown: out,
        data: serde_json::json!({
            "dungeon": canonical_id,
            "region_label": csv_region,
            "regional_curios": regional,
            "general_curios": general,
        }),
    })
}

pub(crate) fn inspect_unknown(bundle: &AdvisorBundle) -> InspectResult {
    let unknowns = &bundle.snapshot.unknown_fields;
    let warnings = bundle.plan_only_warnings();
    let mut unquant: Vec<String> = Vec::new();
    for rec in &bundle.plan_state.plan.quest_recommendations {
        for note in &rec.unquantified_notes {
            if !unquant.contains(note) {
                unquant.push(note.clone());
            }
        }
    }

    let mut out = String::with_capacity(512);
    let _ = writeln!(
        out,
        "# 未知字段与系统告警审计（未知字段 {} | 计划告警 {} | 未量化提示 {}）",
        unknowns.len(),
        warnings.len(),
        unquant.len()
    );
    if unknowns.is_empty() {
        out.push_str("\n## 未知存档字段\n- 无（所有已解析存档字段均已完整建模）\n");
    } else {
        out.push_str("\n## 未知存档字段\n");
        for u in unknowns {
            let _ = writeln!(out, "- [{}] {}：{}", u.source_file, u.path, u.detail);
        }
    }
    if !warnings.is_empty() {
        out.push_str("\n## 计划告警\n");
        for w in &warnings {
            let _ = writeln!(
                out,
                "- [{}] {}",
                warning_severity_zh(&w.severity),
                w.message
            );
        }
    }
    if !unquant.is_empty() {
        out.push_str("\n## 未量化特效/机制提示\n");
        for n in &unquant {
            let _ = writeln!(out, "- {n}");
        }
    }

    InspectResult {
        schema_version: dd1_model::SCHEMA_VERSION,
        kind: "unknown".to_owned(),
        id: "all".to_owned(),
        markdown: out,
        data: serde_json::json!({
            "unknown_fields": unknowns,
            "warnings": warnings,
            "unquantified_notes": unquant,
        }),
    }
}

fn format_route_markdown(rec: &QuestRecommendation) -> String {
    let mut out = String::with_capacity(1024);
    let _ = writeln!(
        out,
        "# 推荐路线 #{} [{}] — 副本 #{} {}（{}/{}）",
        rec.rank,
        strategy_role_label_zh(&rec.strategy_role, &rec.strategy_label_zh),
        rec.quest_index,
        rec.dungeon_name_zh,
        length_zh(rec.length),
        difficulty_zh(rec.difficulty)
    );
    let _ = writeln!(
        out,
        "风险：{} | 摘要：{}",
        risk_level_zh(&rec.risk_level),
        rec.summary
    );
    write_route_metrics_and_party(&mut out, rec);
    write_route_provisions_and_checks(&mut out, rec);
    out
}

fn write_route_metrics_and_party(out: &mut String, rec: &QuestRecommendation) {
    let pm = &rec.physics_metrics;
    let torch_note = if pm.torch_strategy.trim().is_empty() {
        String::new()
    } else {
        format!("（{}）", torch_strategy_zh(&pm.torch_strategy))
    };
    let _ = writeln!(out, "\n## 物理指标预期{torch_note}");
    let _ = writeln!(out, "- 首轮压制：{:.1}%", pm.t1_suppression_pct);
    let _ = writeln!(out, "- 折磨风险：{:.1}%", pm.affliction_risk_pct);
    let _ = writeln!(out, "- 死门风险：{:.1}%", pm.deaths_door_risk_pct);
    let _ = writeln!(
        out,
        "- 预计净赚：{:+} 金（毛战利品 {} / 补给 {} / 预计修整 {}）",
        pm.expected_net_cashflow,
        pm.expected_gross_loot,
        pm.expected_provision_cost,
        pm.expected_repair_cost
    );
    out.push_str("\n## 推荐站位（4 -> 1 号位）\n");
    let mut party = rec.party.clone();
    party.sort_by(|a, b| b.position.cmp(&a.position));
    for m in &party {
        let coach = if m.is_recruit_from_coach {
            " [马车招募]"
        } else {
            ""
        };
        let skills: Vec<String> = m
            .recommended_skills
            .iter()
            .map(|s| {
                if s.already_unlocked {
                    s.name_zh.clone()
                } else {
                    format!("{}(需解锁{}金)", s.name_zh, s.unlock_cost)
                }
            })
            .collect();
        let trinkets: Vec<String> = m
            .recommended_trinkets
            .iter()
            .map(|t| t.name_zh.clone())
            .collect();
        let _ = writeln!(
            out,
            "- {}号位 #{} {}（{}）{coach}：{}",
            m.position, m.hero_guid, m.name, m.class_name_zh, m.role_note
        );
        let _ = writeln!(
            out,
            "  技能：{} | 饰品：{}",
            join_or_none(&skills),
            join_or_none(&trinkets)
        );
    }
}

fn write_route_provisions_and_checks(out: &mut String, rec: &QuestRecommendation) {
    let p = &rec.provisions;
    let tier = rec.recommended_provision_tier.trim().to_ascii_lowercase();
    let tier_zh = provision_tier_zh(&tier);
    let _ = writeln!(
        out,
        "\n## 补给方案（推荐：{tier_zh} | 带足 {} 金 / 省钱 {} 金）",
        p.steady_plan.total_cost, p.budget_plan.total_cost
    );
    if !p.free_from_heroes.is_empty() {
        let free: Vec<String> = p
            .free_from_heroes
            .iter()
            .map(|f| format!("{}×{}({})", f.name_zh, f.qty, f.source))
            .collect();
        let _ = writeln!(out, "- 职业白送：{}", free.join("、"));
    }
    let items = if tier == "budget" && !p.budget_plan.items.is_empty() {
        &p.budget_plan.items
    } else if tier == "fallback" {
        let ref_items = if p.budget_plan.items.is_empty() {
            &p.steady_plan.items
        } else {
            &p.budget_plan.items
        };
        if ref_items.is_empty() {
            out.push_str("- 当前资金不足以购齐基础补给，已切换为零补给应急探荒（高风险，请谨慎撤退）\n");
        } else {
            out.push_str(
                "- 当前资金不足以购齐基础补给，已切换为零补给应急探荒（高风险，请谨慎撤退；以下附参考清单）\n",
            );
        }
        ref_items
    } else {
        &p.steady_plan.items
    };
    for item in items {
        let _ = writeln!(
            out,
            "- {} ×{}（{}金）：{}",
            item.name_zh,
            item.qty,
            item.qty * item.unit_price,
            item.reason
        );
    }
    if !rec.boss_checks.is_empty() {
        out.push_str("\n## Boss 机制检核\n");
        for b in &rec.boss_checks {
            let mark = if b.passed { "✅" } else { "⚠️" };
            let _ = writeln!(out, "- {mark} {}：{}", b.name, b.detail);
        }
    }
    if !rec.unquantified_notes.is_empty() {
        out.push_str("\n## 未量化说明\n");
        for note in &rec.unquantified_notes {
            let _ = writeln!(out, "- {note}");
        }
    }
}

fn write_curio_group(out: &mut String, heading: &str, curios: &[&CurioDef]) {
    let _ = writeln!(out, "\n## {heading}");
    if curios.is_empty() {
        out.push_str("- 无\n");
        return;
    }
    for c in curios {
        let name = if c.name_zh.is_empty() {
            &c.display_name
        } else {
            &c.name_zh
        };
        let recs: Vec<String> = c
            .recommended_interactions
            .iter()
            .map(|r| format!("{}→{}", r.item_name_zh, r.effect_summary))
            .collect();
        let rec_part = if recs.is_empty() {
            String::new()
        } else {
            format!(" | 道具：{}", recs.join("；"))
        };
        let extra_warns: Vec<&str> = c
            .warnings
            .iter()
            .map(String::as_str)
            .filter(|w| *w != c.barehand_summary)
            .collect();
        let warn_part = if extra_warns.is_empty() {
            String::new()
        } else {
            format!(" | 避坑：{}", extra_warns.join("；"))
        };
        let _ = writeln!(
            out,
            "- **{}**：{}{rec_part}{warn_part}",
            name, c.barehand_summary
        );
    }
}

fn normalize_curio_region(raw: &str, gamedata: &GameData) -> Option<(String, String, String)> {
    let trimmed = raw.trim();
    let lower = trimmed.to_ascii_lowercase();
    let static_hit = match lower.as_str() {
        "crypts" | "ruins" | "遗迹" => Some(("crypts", "Ruins", "遗迹")),
        "weald" | "荒野" | "荒林" => Some(("weald", "Weald", "荒野")),
        "warrens" | "兽窟" => Some(("warrens", "Warrens", "兽窟")),
        "cove" | "海湾" => Some(("cove", "Cove", "海湾")),
        "darkestdungeon" | "darkest_dungeon" | "darkest dungeon" | "dd" | "极暗地牢" => {
            Some(("darkestdungeon", "Darkest Dungeon", "极暗地牢"))
        }
        "courtyard" | "猩红庭院" | "庭院" => Some(("courtyard", "Courtyard", "猩红庭院")),
        "farmstead" | "农场" | "农庄" => Some(("farmstead", "Farmstead", "农庄")),
        "all" | "通用" => Some(("all", "ALL", "全区域通用")),
        _ => None,
    };
    if let Some((cid, csv, title)) = static_hit {
        // For DLC static aliases (courtyard/farmstead), verify at least one matching curio exists
        // OR allow returning empty list cleanly if DLC is installed; base/all always succeed.
        return Some((cid.to_owned(), csv.to_owned(), title.to_owned()));
    }

    // Dynamic fallback: match any region present in gamedata.curios (Wave-3 DLC & mod ready).
    let compact_query: String = lower
        .chars()
        .filter(|c| !matches!(c, '_' | '-' | ' '))
        .collect();
    if compact_query.is_empty() {
        return None;
    }
    let loc = LocalizationRef::new(&gamedata.localization_zh);
    for curio in gamedata.curios.values() {
        let compact_region: String = curio
            .region
            .to_ascii_lowercase()
            .chars()
            .filter(|c| !matches!(c, '_' | '-' | ' '))
            .collect();
        if compact_region == compact_query {
            let cid = curio.region.to_ascii_lowercase().replace(' ', "_");
            let title = loc.dungeon_name(&cid).unwrap_or(&curio.region).to_owned();
            return Some((cid, curio.region.clone(), title));
        }
    }
    None
}
