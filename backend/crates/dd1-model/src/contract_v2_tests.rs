use crate::constraints::{HypotheticalExchange, ScenarioConstraints, TorchStrategy};
use crate::gamedata_combat::TrinketDef;
use crate::plan::{
    BudgetBreakdown, BudgetSummary, CalcRequest, CalcResponse, ChecklistItem, DeferredAction,
    EndgameRosterTracker, HamletAdvice, NomadTrinketAdvice, PlanState, QuestRecommendation,
    QuirkHighlight, RecruitAdvice, RiskMode, RoutePhysicsMetrics, WarningItem,
};
use crate::plan_matcher::ChecklistMatcher;
use crate::snapshot::{HistoryPoint, SaveSnapshot, Wallet};
use crate::{AppConfig, SCHEMA_VERSION};
use std::collections::BTreeMap;

type TestResult = Result<(), Box<dyn std::error::Error>>;

#[test]
fn constraints_normalization_and_validation_rules() -> TestResult {
    assert_eq!(TorchStrategy::Radiant.as_str(), "radiant");
    assert_eq!(TorchStrategy::Dim.as_str(), "dim");
    assert_eq!(TorchStrategy::Torchless.as_str(), "torchless");
    assert_eq!(TorchStrategy::Radiant.torch_level(), 85.0);
    assert_eq!(TorchStrategy::Dim.torch_level(), 35.0);
    assert_eq!(TorchStrategy::Torchless.torch_level(), 0.0);
    assert!(ScenarioConstraints::default().is_empty());

    let mut c = ScenarioConstraints {
        pin_quest_index: Some(4),
        pin_heroes: vec![13, 7, 13],
        ban_heroes: vec![1, 1],
        keep_heroes: vec![1, 7], // Keeping a banned hero in town is valid.
        torch_strategy: Some(TorchStrategy::Dim),
        gold_reserve_floor: Some(5000),
        pin_actions: vec![" nomad_trinket:sun_ring ".into()],
        ban_actions: vec!["sanitarium_quirk:1:kleptomaniac".into()],
        hypothetical_exchanges: vec![
            HypotheticalExchange {
                from_type: "crest".into(),
                to_type: "deed".into(),
                count: 2,
            },
            HypotheticalExchange {
                from_type: "crest".into(),
                to_type: "deed".into(),
                count: 2,
            },
        ],
        amortization_weeks: Some(12.0),
        skip_town_spending: true,
    };
    assert!(!c.is_empty());
    assert!(!ScenarioConstraints {
        skip_town_spending: true,
        ..Default::default()
    }
    .is_empty());
    let legacy_constraints: ScenarioConstraints = serde_json::from_str("{}")?;
    assert!(!legacy_constraints.skip_town_spending);
    assert!(legacy_constraints.is_empty());
    c.normalize();
    assert_eq!(c.pin_heroes, vec![7, 13]);
    assert_eq!(c.ban_heroes, vec![1]);
    assert_eq!(c.pin_actions, vec!["nomad_trinket:sun_ring"]);
    assert_eq!(c.hypothetical_exchanges.len(), 1);
    assert!(c.validate().is_ok());

    let encoded = serde_json::to_string(&c)?;
    let decoded: ScenarioConstraints = serde_json::from_str(&encoded)?;
    assert_eq!(decoded, c);

    let invalid_cases = [
        ScenarioConstraints {
            pin_heroes: vec![1, 2, 3, 4, 5],
            ..Default::default()
        },
        ScenarioConstraints {
            pin_heroes: vec![7],
            ban_heroes: vec![7],
            ..Default::default()
        },
        ScenarioConstraints {
            pin_actions: vec!["  ".into()],
            ..Default::default()
        },
        ScenarioConstraints {
            pin_actions: vec!["a".into()],
            ban_actions: vec!["a".into()],
            ..Default::default()
        },
        ScenarioConstraints {
            hypothetical_exchanges: vec![HypotheticalExchange {
                from_type: "crest".into(),
                to_type: "deed".into(),
                count: 0,
            }],
            ..Default::default()
        },
        ScenarioConstraints {
            hypothetical_exchanges: vec![HypotheticalExchange {
                from_type: "crest".into(),
                to_type: "crest".into(),
                count: 1,
            }],
            ..Default::default()
        },
        ScenarioConstraints {
            hypothetical_exchanges: vec![HypotheticalExchange {
                from_type: "gold".into(),
                to_type: "deed".into(),
                count: 1,
            }],
            ..Default::default()
        },
        ScenarioConstraints {
            amortization_weeks: Some(7.5),
            ..Default::default()
        },
        ScenarioConstraints {
            amortization_weeks: Some(f64::NAN),
            ..Default::default()
        },
    ];
    for case in invalid_cases {
        assert!(
            case.validate().is_err(),
            "expected validation failure for {case:?}"
        );
    }
    Ok(())
}

#[test]
fn v2_contract_roundtrip_and_v1_disk_compatibility() -> TestResult {
    assert_eq!(SCHEMA_VERSION, 2);
    assert!(EndgameRosterTracker::default().never_again_enforced);

    // v1 disk artifacts (`config.json`, `history/week_NNN.json`, `Wallet`, `TrinketDef`) stay lossless.
    let cfg: AppConfig = serde_json::from_str(r#"{"port":18420,"risk_preference":"steady"}"#)?;
    assert_eq!(cfg.risk_preference, RiskMode::Steady);
    let hist: HistoryPoint = serde_json::from_str(
        r#"{"week":3,"gold":11065,"heirlooms":{"crest":24},"roster_count":4,"avg_stress":77.8,"deaths":0}"#,
    )?;
    assert_eq!(hist.week, 3);
    let wallet: Wallet =
        serde_json::from_str(r#"{"gold":100,"bust":1,"portrait":2,"deed":3,"crest":4}"#)?;
    assert!(wallet.extra_currencies.is_empty());
    assert!(!serde_json::to_string(&wallet)?.contains("extra_currencies"));
    let trinket: TrinketDef =
        serde_json::from_str(r#"{"id":"sun_ring","rarity":"uncommon","price":10000,"limit":2}"#)?;
    assert!(trinket.set_id.is_none());
    assert!(!serde_json::to_string(&trinket)?.contains("set_id"));

    // Wave 3 optional extension slots serialize only when populated.
    let mut snap = SaveSnapshot::default();
    assert!(!serde_json::to_string(&snap)?.contains("estate_items"));
    assert!(!serde_json::to_string(&snap)?.contains("raid_live"));
    snap.estate_items.insert("blood".into(), 6);
    snap.raid_live = Some(serde_json::json!({"room_id": "r1"}));
    let snap_back: SaveSnapshot = serde_json::from_str(&serde_json::to_string(&snap)?)?;
    assert_eq!(snap_back.estate_items.get("blood"), Some(&6));
    assert!(snap_back.raid_live.is_some());

    let response = CalcResponse {
        schema_version: SCHEMA_VERSION,
        week: 3,
        plan_id: "w3-v2".into(),
        generated_at: "2026-12-08T00:00:00Z".into(),
        budget_summary: BudgetSummary {
            starting_gold: 11065,
            planned_spend: 4200,
            remaining_gold: 6865,
            fiscal_stage: "ample".into(),
            fiscal_stage_zh: "宽裕".into(),
            cash_buffer_target: 1200,
            projected_net_cashflow: 3250,
            breakdown: BudgetBreakdown {
                skills_gear: 0,
                sanitarium_stress: 2250,
                nomad_trinkets: 0,
                provisions: 1950,
            },
            deferred_or_skipped: vec![DeferredAction {
                action_id: "upgrade_weapon:2:4".into(),
                title_zh: "迪斯马斯升5级武器".into(),
                decision: "defer_next_week".into(),
                plain_reason_zh: "下周升锻造折扣后再打".into(),
            }],
        },
        checklist: vec![ChecklistItem {
            id: "c1".into(),
            action_id: Some("nomad_trinket:sun_ring".into()),
            category: "trinket".into(),
            priority: 1,
            title: "购买太阳戒指".into(),
            reason: "核心命中装".into(),
            cost_gold: 12000,
            cost_heirlooms: BTreeMap::new(),
            matcher: ChecklistMatcher::BuyNomadTrinket {
                trinket_id: "sun_ring".into(),
                min_owned_total: 1,
            },
            completed: false,
        }],
        quest_recommendations: vec![QuestRecommendation {
            rank: 1,
            strategy_role: "steady_progress".into(),
            strategy_label_zh: "稳健推进".into(),
            quest_index: 4,
            quest_id: "plot_0".into(),
            dungeon: "crypts".into(),
            dungeon_name_zh: "遗迹".into(),
            difficulty: 1,
            length: 1,
            quest_type: "cleanse".into(),
            risk_level: "low".into(),
            summary: "稳健开荒".into(),
            physics_metrics: RoutePhysicsMetrics {
                t1_suppression_pct: 86.0,
                affliction_risk_pct: 4.0,
                deaths_door_risk_pct: 0.0,
                expected_net_cashflow: 3250,
                torch_strategy: "radiant".into(),
                expected_gross_loot: 6150,
                expected_provision_cost: 1950,
                expected_repair_cost: 950,
                expected_deaths: 0.0,
            },
            ..Default::default()
        }],
        hamlet_advice: HamletAdvice {
            recruits: vec![RecruitAdvice {
                guid: 13,
                verdict: "推荐".into(),
                verdict_tone: "good".into(),
                ..Default::default()
            }],
            nomad_trinket_advice: vec![NomadTrinketAdvice {
                trinket_id: "sun_ring".into(),
                action_id: "nomad_trinket:sun_ring".into(),
                decision: "buy".into(),
                plain_reason_zh: "主力缺命中".into(),
            }],
            ..Default::default()
        },
        hero_quirk_highlights: BTreeMap::from([(
            1,
            vec![QuirkHighlight {
                quirk_id: "warrior_of_light".into(),
                name_zh: "光明战士".into(),
                track: "positive".into(),
                tier: "core".into(),
                is_locked: false,
                is_disease: false,
            }],
        )]),
        warnings: vec![WarningItem {
            severity: "danger".into(),
            code: "HERO_AFFLICTED".into(),
            message: "折磨须进教堂 1 周解除".into(),
        }],
    };
    let req = CalcRequest {
        schema_version: SCHEMA_VERSION,
        seed: 42,
        risk_mode: RiskMode::Balanced,
        gamedata_path: "data/gamedata_calc.json".into(),
        snapshot: SaveSnapshot::default(),
        history: vec![hist],
        constraints: Some(ScenarioConstraints::default()),
    };
    let mut state = PlanState {
        schema_version: SCHEMA_VERSION,
        week: 3,
        risk_mode: RiskMode::Balanced,
        locked_at: "2026-12-08T00:00:00Z".into(),
        last_synced_at: "2026-12-08T00:00:00Z".into(),
        save_fingerprint: "abc".into(),
        profile_key: "profile_0".into(),
        game_fingerprint: "gfp".into(),
        planned_in_raid: false,
        active_constraints: req.constraints,
        plan_stale_reason: Some("检测到你已自行调整人手".into()),
        plan: response,
        manual_overrides: BTreeMap::new(),
    };
    state.refresh_checklist(&SaveSnapshot::default());
    assert!(state.plan.checklist[0].completed);
    let state_json = serde_json::to_string(&state)?;
    assert!(!state_json.contains("buildings_gold"));
    assert!(!state_json.contains("score_breakdown"));
    let parsed: PlanState = serde_json::from_str(&state_json)?;
    assert_eq!(parsed, state);
    assert_eq!(
        parsed.plan.quest_recommendations[0].recommended_provision_tier,
        "steady"
    );
    let legacy_rec: QuestRecommendation = serde_json::from_str(
        r#"{"rank":1,"quest_index":1,"quest_id":"q1","dungeon":"crypts","dungeon_name_zh":"遗迹","difficulty":1,"length":1,"quest_type":"cleanse","risk_level":"low","summary":"test","provisions":{"steady_plan":{"total_cost":0},"budget_plan":{"total_cost":0},"curio_cheatsheet":{}}}"#,
    )?;
    assert_eq!(legacy_rec.recommended_provision_tier, "steady");
    assert_eq!(
        QuestRecommendation::default().recommended_provision_tier,
        "steady"
    );
    Ok(())
}
