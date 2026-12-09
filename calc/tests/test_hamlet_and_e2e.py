"""Unit and E2E tests for Hamlet rules, budget cap, Week 3 high-stress flow, and determinism."""

from __future__ import annotations

from datetime import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import make_week3_high_stress_request
from dd1_calc.engine import run_calculation
from dd1_calc.models import CalcRequest, CalcResponse


def test_locked_buildings_never_recommended_or_used(sample_gamedata_path: Path) -> None:
    req_dict = make_week3_high_stress_request(str(sample_gamedata_path))
    # Lock ALL buildings except stage_coach
    for b in req_dict["snapshot"]["buildings"]:
        b["unlocked"] = (b["id"] == "stage_coach")
    resp = run_calculation(CalcRequest.model_validate(req_dict))

    locked_ids = {"abbey", "tavern", "guild", "blacksmith", "sanitarium"}
    # No locked building in building_priorities
    for bp in resp.hamlet_advice.building_priorities:
        assert bp.building_id not in locked_ids
    # No checklist item targeting locked buildings or skill unlock / stress relief when locked
    for item in resp.checklist:
        if item.matcher.kind == "building_upgrade":
            assert item.matcher.building not in locked_ids
        assert item.matcher.kind != "unlock_skill"
        assert item.matcher.kind != "stress_relief"
    # High-stress hero advice must warn idle rest instead of suggesting locked Abbey/Tavern
    assert all(hm.action != "stress_relief" for hm in resp.hamlet_advice.hero_management)


def test_budget_never_exceeds_starting_gold_even_when_broke(sample_gamedata_path: Path) -> None:
    for gold_amount in (11065, 1400, 300, 0):
        req_dict = make_week3_high_stress_request(str(sample_gamedata_path))
        req_dict["snapshot"]["wallet"]["gold"] = gold_amount
        resp = run_calculation(CalcRequest.model_validate(req_dict))
        bs = resp.budget_summary
        assert bs.starting_gold == gold_amount
        assert 0 <= bs.planned_spend <= gold_amount
        assert bs.remaining_gold == gold_amount - bs.planned_spend
        assert bs.remaining_gold >= 0
        bd = bs.breakdown
        assert bd.skills_gear + bd.sanitarium_stress + bd.nomad_trinkets + bd.provisions == bs.planned_spend


def test_horizon_warnings_unlock_level_jump_and_vvulf(sample_gamedata_path: Path) -> None:
    req_dict = make_week3_high_stress_request(str(sample_gamedata_path))
    req_dict["snapshot"]["week"] = 38
    req_dict["snapshot"]["roster"][0]["resolve_level"] = 2
    req_dict["snapshot"]["roster"][0]["xp_to_next"] = 2
    resp = run_calculation(CalcRequest.model_validate(req_dict))

    titles = [w.title for w in resp.hamlet_advice.horizon_warnings]
    assert any("公会" in t or "铁匠铺" in t for t in titles)
    assert any("即将升 3 级" in t for t in titles)
    assert any("狼王" in t for t in titles)

    # Week 52 MUST STILL warn about Vvulf (no Week 47 upper limit cutoff!)
    req_w52 = make_week3_high_stress_request(str(sample_gamedata_path))
    req_w52["snapshot"]["week"] = 52
    resp_w52 = run_calculation(CalcRequest.model_validate(req_w52))
    assert any("狼王" in w.title for w in resp_w52.hamlet_advice.horizon_warnings)

    # Endgame tracker uses bipartite matching (no hero double-counted across roles)
    tracker = resp.hamlet_advice.endgame_roster_tracker
    assert tracker.target_lv6_count == 16
    assert sum(g.current for g in tracker.role_gaps) <= len(req_dict["snapshot"]["roster"])
    guard_gap = next(g for g in tracker.role_gaps if "守护位" in g.role)
    assert guard_gap.current == 0 and guard_gap.target == 2
    maa_advice = next(r for r in resp.hamlet_advice.recruits if r.guid == 14)
    assert any("守护位" in reason for reason in maa_advice.reasons)


def test_week3_high_stress_e2e_cli_and_byte_determinism(sample_gamedata_path: Path) -> None:
    req_dict = make_week3_high_stress_request(str(sample_gamedata_path))
    stdin_payload = json.dumps(req_dict, ensure_ascii=False).encode("utf-8")

    # 1. Verify real local ISO timestamp is generated (NOT gamedata.extracted_at)
    proc_live = subprocess.run(
        [sys.executable, "-m", "dd1_calc"],
        input=stdin_payload,
        capture_output=True,
        check=False,
    )
    assert proc_live.returncode == 0, proc_live.stderr.decode("utf-8", errors="replace")
    live_resp = CalcResponse.model_validate_json(proc_live.stdout.decode("utf-8"))
    assert live_resp.generated_at != "2026-01-01T00:00:00Z"
    parsed_ts = datetime.fromisoformat(live_resp.generated_at)
    assert abs((datetime.now().astimezone() - parsed_ts).total_seconds()) < 120.0

    # 2. Byte-for-byte zero-jitter determinism across 3 runs (with fixed timestamp env)
    fixed_env = {**os.environ, "DD1_CALC_TIMESTAMP": "2026-12-07T20:00:00+08:00"}
    outputs: list[bytes] = []
    for _ in range(3):
        proc = subprocess.run(
            [sys.executable, "-m", "dd1_calc"],
            input=stdin_payload,
            capture_output=True,
            check=False,
            env=fixed_env,
        )
        assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
        # Logs go strictly to stderr, stdout is pure CalcResponse JSON
        assert b"[dd1_calc]" in proc.stderr
        assert b"[dd1_calc]" not in proc.stdout
        outputs.append(proc.stdout)

    assert outputs[0] == outputs[1] == outputs[2]
    assert live_resp.model_dump(exclude={"generated_at"}) == CalcResponse.model_validate_json(
        outputs[0].decode("utf-8")
    ).model_dump(exclude={"generated_at"})

    resp = CalcResponse.model_validate_json(outputs[0].decode("utf-8"))
    assert resp.schema_version == 2
    assert resp.week == 3
    assert len(resp.quest_recommendations) == 3
    assert [q.rank for q in resp.quest_recommendations] == [1, 2, 3]

    # Top 1 quest has v2 physics metrics, strategy role, and healthy drafted coach recruits
    top1 = resp.quest_recommendations[0]
    assert top1.strategy_role in {"steady_progress", "cash_or_recovery", "high_reward_push"}
    assert 0.0 <= top1.physics_metrics.t1_suppression_pct <= 100.0
    assert (
        top1.physics_metrics.expected_net_cashflow
        == top1.physics_metrics.expected_gross_loot
        - top1.physics_metrics.expected_provision_cost
        - top1.physics_metrics.expected_repair_cost
    )
    assert len(top1.party) == 4
    assert any(m.is_recruit_from_coach for m in top1.party)

    # Past trend summary captures week 2 -> week 3 gold increase & stress surge
    assert "第 2 周 -> 第 3 周" in resp.hamlet_advice.past_trend_summary
    assert "压力" in resp.hamlet_advice.past_trend_summary

    # Stage Coach upgrade is affordable (10 deed, 24 crest >= 3 deed, 4 crest)
    assert any(
        c.matcher.kind == "building_upgrade" and c.matcher.building == "stage_coach"
        for c in resp.checklist
    )
    # Monette (Lv1 stress 91 + ruins_phobe) gets ROI warning
    assert any(hm.guid == 8 and hm.action == "rest_or_dismiss_watch" for hm in resp.hamlet_advice.hero_management)
    # Budget invariant
    assert resp.budget_summary.planned_spend <= resp.budget_summary.starting_gold


def test_missing_gamedata_file_falls_back_gracefully() -> None:
    req_dict = make_week3_high_stress_request("nonexistent_gamedata_fixture.json")
    resp = run_calculation(CalcRequest.model_validate(req_dict))
    assert resp.schema_version == 2
    assert len(resp.quest_recommendations) == 3
    assert any("不存在" in w.message for w in resp.warnings)


def test_edge_cases_empty_quests_and_short_roster(sample_gamedata_path: Path) -> None:
    # 1. Empty quests list
    req_empty = make_week3_high_stress_request(str(sample_gamedata_path))
    req_empty["snapshot"]["quests"] = []
    resp_empty = run_calculation(CalcRequest.model_validate(req_empty))
    assert resp_empty.quest_recommendations == []
    assert resp_empty.budget_summary.planned_spend <= resp_empty.budget_summary.starting_gold

    # 2. Fewer than 4 total eligible heroes (2 roster, 0 coach) MUST NOT fabricate 1-3 person squad or buy 4-man provisions
    req_short = make_week3_high_stress_request(str(sample_gamedata_path))
    req_short["snapshot"]["roster"] = req_short["snapshot"]["roster"][:2]
    req_short["snapshot"]["stage_coach_recruits"] = []
    resp_short = run_calculation(CalcRequest.model_validate(req_short))
    assert resp_short.quest_recommendations == []
    assert resp_short.budget_summary.breakdown.provisions == 0
    assert any("不足 4 人" in w.message and w.code == "NO_VALID_PARTY" for w in resp_short.warnings)

    # 3. Crusader placed at front rank does not equip rank-3/4-only holy_lance when guild unlocked
    req_pos = make_week3_high_stress_request(str(sample_gamedata_path))
    for b in req_pos["snapshot"]["buildings"]:
        if b["id"] == "guild":
            b["unlocked"] = True
    req_pos["snapshot"]["roster"][0]["stress"] = 0.0
    req_pos["snapshot"]["stage_coach_recruits"] = []
    req_pos["snapshot"]["roster"] = req_pos["snapshot"]["roster"][:4]
    resp_pos = run_calculation(CalcRequest.model_validate(req_pos))
    for member in resp_pos.quest_recommendations[0].party:
        if member.hero_class == "crusader" and member.position in (1, 2):
            skill_ids = {s.id for s in member.recommended_skills}
            assert "holy_lance" not in skill_ids


def test_week3_crisis_prefers_short_speed_stone_and_consistent_hero_advice(tmp_path: Path) -> None:
    from conftest import make_sample_gamedata_dict

    gd_dict = make_sample_gamedata_dict()
    gd_dict["buffs"]["HEAL33"] = {"id": "HEAL33", "stat_type": "hp_heal_percent", "amount": 0.33, "rule_type": "always"}
    gd_dict["buffs"]["DMG_HIGH_LIGHT"] = {"id": "DMG_HIGH_LIGHT", "stat_type": "combat_stat_multiply", "stat_sub_type": "damage_high", "amount": 0.20, "rule_type": "lightabove", "rule_float": 75.0}
    gd_dict["buffs"]["SLOWDRAW_PEN"] = {"id": "SLOWDRAW_PEN", "stat_type": "combat_stat_add", "stat_sub_type": "speed_rating", "amount": -4.0, "rule_type": "firstroundonly"}
    gd_dict["trinkets"]["medics_boots"] = {
        "id": "medics_boots", "rarity": "uncommon", "price": 10000,
        "hero_class_requirements": ["musketeer"], "buffs": ["HEAL33"],
    }
    gd_dict["quirks"]["warrior_of_light"] = {"id": "warrior_of_light", "is_positive": True, "buffs": ["DMG_HIGH_LIGHT"]}
    gd_dict["quirks"]["slowdraw"] = {"id": "slowdraw", "is_positive": False, "buffs": ["SLOWDRAW_PEN"]}
    gd_path = tmp_path / "gd_w3.json"
    gd_path.write_text(json.dumps(gd_dict, ensure_ascii=False), encoding="utf-8")

    req_dict = make_week3_high_stress_request(str(gd_path))
    # Match real Week 3: Reynauld has warrior_of_light + slowdraw (benched keeper); PD #7 has high stress & natural_swing (starts)
    req_dict["snapshot"]["roster"][0]["stress"] = 92.0
    req_dict["snapshot"]["roster"][0]["quirks"].extend([
        {"id": "warrior_of_light", "name_zh": "光明战士", "is_positive": True},
        {"id": "slowdraw", "name_zh": "慢速出鞘", "is_positive": False},
    ])
    req_dict["snapshot"]["roster"][1]["stress"] = 42.0
    req_dict["snapshot"]["roster"][2]["resolve_level"] = 1
    req_dict["snapshot"]["roster"][2]["stress"] = 85.0
    req_dict["snapshot"]["roster"][2]["quirks"] = [{"id": "natural_swing", "name_zh": "天生摇摆", "is_positive": True}]
    req_dict["snapshot"]["roster"][3]["stress"] = 96.0
    req_dict["snapshot"]["roster"] = req_dict["snapshot"]["roster"][:4]
    req_dict["snapshot"]["stage_coach_recruits"] = [
        req_dict["snapshot"]["stage_coach_recruits"][0],
        req_dict["snapshot"]["stage_coach_recruits"][2],
    ]
    req_dict["snapshot"]["quests"] = [
        {
            "index": 1, "id": "q_med_boots", "is_plot_quest": False,
            "dungeon": "crypts", "dungeon_name_zh": "遗迹", "quest_type": "cleanse",
            "difficulty": 1, "length": 2, "goal_ids": ["battle_all_rooms"], "resolve_xp": 3,
            "rewards": {"gold": 4500, "heirlooms": {"bust": 2}, "trinkets": ["medics_boots"]},
        },
        {
            "index": 4, "id": "q_short_spd", "is_plot_quest": False,
            "dungeon": "crypts", "dungeon_name_zh": "遗迹", "quest_type": "cleanse",
            "difficulty": 1, "length": 1, "goal_ids": ["battle_all_rooms"], "resolve_xp": 2,
            "rewards": {"gold": 3000, "heirlooms": {"deed": 3}, "trinkets": ["speed_stone"]},
        },
    ]

    for mode in ("balanced", "steady"):
        req_dict["risk_mode"] = mode
        resp = run_calculation(CalcRequest.model_validate(req_dict))
        assert resp.quest_recommendations[0].quest_id == "q_short_spd", f"mode={mode} should prefer short speed_stone"
        short_aff = resp.quest_recommendations[0].physics_metrics.affliction_risk_pct
        med_aff = resp.quest_recommendations[1].physics_metrics.affliction_risk_pct
        assert short_aff < med_aff

    # Keeper Reynauld gets stress_relief (1000g in budget & checklist); Monette remains rest_or_dismiss_watch
    resp_bal = run_calculation(CalcRequest.model_validate({**req_dict, "risk_mode": "balanced"}))
    mgmt_by_guid = {m.guid: m for m in resp_bal.hamlet_advice.hero_management}
    assert mgmt_by_guid[1].action == "stress_relief"
    assert mgmt_by_guid[8].action == "rest_or_dismiss_watch"
    assert resp_bal.budget_summary.breakdown.sanitarium_stress >= 1000
    assert any(c.category == "stress_relief" and c.matcher.kind == "stress_relief" for c in resp_bal.checklist)

    # High-stress starter gets high_stress_caution (no contradiction) & system warning
    starter_guids = {m.hero_guid for m in resp_bal.quest_recommendations[0].party}
    if 7 in starter_guids:
        assert mgmt_by_guid[7].action == "high_stress_caution"
        assert any("高压出征警示" in w.message and w.code == "HIGH_STRESS" for w in resp_bal.warnings)
