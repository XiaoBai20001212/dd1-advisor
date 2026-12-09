"""Stage 2.1-1 regression tests: v2 contract, gamedata_calc equivalence, --daemon, and plan_id."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import make_week3_high_stress_request
from dd1_calc.daemon import _GamedataCache
from dd1_calc.engine import run_calculation
from dd1_calc.gamedata import GameData, TrinketDef, load_gamedata
from dd1_calc.econ_solver import build_economic_problem_from_snapshot, solve_economy
from dd1_calc.skill_profiles import resolve_skill_capability
from dd1_calc.models import (
    SCHEMA_VERSION,
    BuildingSnapshot,
    BuildingUpgradeMatcher,
    BuyNomadTrinketMatcher,
    CalcRequest,
    CalcResponse,
    ChecklistItem,
    DismissHeroMatcher,
    EmbarkQuestMatcher,
    EquipTrinketMatcher,
    ExchangeHeirloomMatcher,
    HeroQuirk,
    HeroSnapshot,
    HypotheticalExchange,
    LockQuirkMatcher,
    NomadTrinket,
    QuestRewards,
    QuestSnapshot,
    RecruitHeroMatcher,
    SanitariumTreatmentMatcher,
    SaveSnapshot,
    ScenarioConstraints,
    StressReliefMatcher,
    UnlockSkillMatcher,
    UpgradeArmourMatcher,
    UpgradeSkillMatcher,
    UpgradeWeaponMatcher,
    Wallet,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FULL_GD_PATH = REPO_ROOT / "data" / "gamedata.json"
CALC_GD_PATH = REPO_ROOT / "data" / "gamedata_calc.json"
FIXED_TS = "2026-12-08T22:00:00+08:00"


def _hero(
    guid: int,
    name: str,
    cls: str,
    lv: int = 1,
    stress: float = 0.0,
    skills: list[str] | None = None,
    trinkets: list[str] | None = None,
    quirks: list[HeroQuirk] | None = None,
    affliction: str | None = None,
    dd_done: int = 0,
) -> HeroSnapshot:
    sk = list(skills or [])
    return HeroSnapshot(
        guid=guid,
        name=name,
        hero_class=cls,
        resolve_level=lv,
        stress=stress,
        hp=28.0,
        max_hp=28.0,
        weapon_rank=min(4, lv),
        armour_rank=min(4, lv),
        dd_quests_completed=dd_done,
        affliction_type_id=affliction,
        unlocked_combat_skills=sk,
        selected_combat_skills=sk[:4],
        combat_skill_levels={sid: min(4, lv) for sid in sk},
        trinkets=list(trinkets or []),
        quirks=list(quirks or []),
    )


def _require_real_gamedata_pair() -> tuple[Path, Path]:
    if not FULL_GD_PATH.is_file() or not CALC_GD_PATH.is_file():
        pytest.skip("data/gamedata.json or data/gamedata_calc.json not present")
    return FULL_GD_PATH, CALC_GD_PATH


def test_v2_contract_models_14_matchers_constraints_and_quirk_highlights(
    sample_gamedata_path: Path,
) -> None:
    assert SCHEMA_VERSION == 2

    # All 14 ChecklistMatcher variants round-trip through ChecklistItem cleanly.
    matchers = [
        RecruitHeroMatcher(guid=13),
        BuildingUpgradeMatcher(building="stage_coach", tree="numrecruits", min_level=1),
        StressReliefMatcher(guid=1, expected_activity="prayer"),
        SanitariumTreatmentMatcher(guid=7, expected_activity="disease_treatment"),
        DismissHeroMatcher(guid=8),
        EquipTrinketMatcher(guid=2, trinket_id="focus_ring"),
        UnlockSkillMatcher(guid=2, skill_id="pistol_shot"),
        EmbarkQuestMatcher(quest_id="plot_0"),
        UpgradeWeaponMatcher(guid=2, min_rank=2),
        UpgradeArmourMatcher(guid=2, min_rank=2),
        UpgradeSkillMatcher(guid=2, skill_id="pistol_shot", min_level=2),
        BuyNomadTrinketMatcher(trinket_id="sun_ring", min_owned_total=1),
        ExchangeHeirloomMatcher(
            from_type="bust",
            to_type="portrait",
            target_to_amount=4,
            target_building="guild",
            target_tree="cost",
            min_level=1,
        ),
        LockQuirkMatcher(guid=1, quirk_id="warrior_of_light", expected_activity="treatment"),
    ]
    assert len(matchers) == 14
    for idx, m in enumerate(matchers):
        item = ChecklistItem(
            id=f"c_{idx}",
            action_id=f"act:{idx}",
            category="test",
            priority=idx + 1,
            title="t",
            reason="r",
            matcher=m,
        )
        restored = ChecklistItem.model_validate_json(item.model_dump_json())
        assert restored == item

    # Wave 3 optional extension slots deserialize cleanly with safe defaults.
    wallet = Wallet.model_validate({"gold": 100, "extra_currencies": {"shard": 12}})
    assert wallet.extra_currencies == {"shard": 12}
    snap_w3 = SaveSnapshot.model_validate({"estate_items": {"blood": 4}, "raid_live": {"room": 1}})
    assert snap_w3.estate_items == {"blood": 4}
    assert snap_w3.raid_live == {"room": 1}
    assert TrinketDef.model_validate({"id": "t", "set_id": "cc_set"}).set_id == "cc_set"

    # Static ScenarioConstraints conflict checks match Rust dd1-model.
    invalid_cases = [
        ScenarioConstraints(pin_heroes=[1, 2, 3, 4, 5]),
        ScenarioConstraints(pin_heroes=[7], ban_heroes=[7]),
        ScenarioConstraints(pin_actions=["   "]),
        ScenarioConstraints(pin_actions=["a"], ban_actions=["a"]),
        ScenarioConstraints(hypothetical_exchanges=[HypotheticalExchange(from_type="crest", to_type="deed", count=0)]),
        ScenarioConstraints(hypothetical_exchanges=[HypotheticalExchange(from_type="crest", to_type="crest", count=1)]),
        ScenarioConstraints(hypothetical_exchanges=[HypotheticalExchange(from_type="gold", to_type="deed", count=1)]),
        ScenarioConstraints(amortization_weeks=7.5),
        ScenarioConstraints(amortization_weeks=float("nan")),
    ]
    for bad in invalid_cases:
        with pytest.raises(ValueError):
            bad.validate_static()

    # Full response removes retired v1 keys and populates v2 fields + Radiant tracker.
    req_dict = make_week3_high_stress_request(str(sample_gamedata_path))
    req_dict["snapshot"]["game_mode"] = "radiant"
    req_dict["snapshot"]["roster"][0]["quirks"] = [
        {"id": "natural_swing", "name_zh": "天生摇摆", "is_positive": True},
        {"id": "ruins_phobe", "name_zh": "遗迹恐惧", "is_positive": False},
        {"id": "kleptomaniac", "name_zh": "盗窃癖", "is_positive": False},
    ]
    req_dict["snapshot"]["unknown_fields"] = [
        {"source_file": "persist.estate.json", "path": "extra_test", "detail": "未知扩展字段"}
    ]
    req_dict["snapshot"]["nomad_wagon_trinkets"] = [
        {"id": "focus_ring", "name_zh": "专注指环", "rarity": "very_rare", "price": 15000}
    ]
    resp = run_calculation(CalcRequest.model_validate(req_dict))
    raw_json = resp.model_dump_json()
    for retired in ('"buildings_gold"', '"score_breakdown"', '"total_score"', '"tag"'):
        assert retired not in raw_json

    assert resp.hamlet_advice.endgame_roster_tracker.never_again_enforced is False
    assert resp.hamlet_advice.endgame_roster_tracker.recommended_core_count == 12
    assert resp.budget_summary.fiscal_stage in {"tight", "balanced", "ample"}
    assert resp.budget_summary.fiscal_stage_zh in {"紧绷", "平衡", "宽裕"}
    assert resp.budget_summary.cash_buffer_target > 0
    assert all(r.verdict_tone in {"safe", "accent", "warn"} for r in resp.hamlet_advice.recruits)
    for item in resp.checklist:
        if item.matcher.kind in {"equip_trinket", "embark_quest"}:
            assert item.action_id is None
        else:
            assert item.action_id
    assert any(w.code == "UNKNOWN_SAVE_FIELD" and w.severity == "info" for w in resp.warnings)
    # Quirk highlights cover roster & coach, max 2 per hero, dual-track positive + highest-danger negative.
    assert 1 in resp.hero_quirk_highlights
    assert len(resp.hero_quirk_highlights[1]) == 2
    assert [q.track for q in resp.hero_quirk_highlights[1]] == ["positive", "negative"]
    assert resp.hero_quirk_highlights[1][0].quirk_id == "natural_swing"
    assert resp.hero_quirk_highlights[1][1].quirk_id == "kleptomaniac"
    assert 13 in resp.hero_quirk_highlights


def _build_multi_scenarios(gd_path: str) -> list[tuple[str, CalcRequest]]:
    # 1. Realistic Week 3 high-stress save with afflicted PD, Reynauld, coach recruits & Nomad Wagon.
    w3 = make_week3_high_stress_request(gd_path)
    w3["snapshot"]["roster"][2]["affliction_type_id"] = "abusive"
    w3["snapshot"]["nomad_wagon_trinkets"] = [
        {"id": "sun_ring", "name_zh": "太阳戒指", "rarity": "uncommon", "price": 10000},
        {"id": "bleed_charm", "name_zh": "流血护符", "rarity": "very_common", "price": 4000},
    ]

    # 2. Swine Prince (Wilbur protection + flare/skeet_shot untag check).
    swine_req = CalcRequest(
        seed=201,
        gamedata_path=gd_path,
        snapshot=SaveSnapshot(
            game_mode="base",
            week=12,
            wallet=Wallet(gold=15000, bust=6, portrait=6, deed=8, crest=18),
            buildings=[
                BuildingSnapshot(id="stage_coach", unlocked=True),
                BuildingSnapshot(id="guild", unlocked=True),
                BuildingSnapshot(id="blacksmith", unlocked=True),
            ],
            roster=[
                _hero(1, "十字军", "crusader", 2, skills=["smite", "stunning_blow", "inspiring_cry", "holy_lance"]),
                _hero(2, "赏金", "bounty_hunter", 2, skills=["collect_bounty", "target_tag", "come_hither", "finish_him"]),
                _hero(3, "修女", "vestal", 2, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
                _hero(4, "弩手", "arbalest", 2, skills=["sniper_shot", "battlefield_bandage", "flare", "suppressing_fire"]),
                _hero(5, "瘟疫", "plague_doctor", 2, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
            ],
            quests=[
                QuestSnapshot(
                    index=1, id="kill_swine_prince_1", is_plot_quest=True, dungeon="warrens",
                    quest_type="kill_boss", difficulty=1, length=2, goal_ids=["kill_swine_prince"],
                    resolve_xp=4, rewards=QuestRewards(gold=7500, trinkets=["focus_ring"]),
                )
            ],
        ),
    )

    # 3. DD2 (3 dd_trinkets + true guard check).
    dd2_req = CalcRequest(
        seed=202,
        gamedata_path=gd_path,
        snapshot=SaveSnapshot(
            game_mode="base",
            week=58,
            wallet=Wallet(gold=42000, bust=20, portrait=20, deed=20, crest=60),
            buildings=[
                BuildingSnapshot(id="stage_coach", unlocked=True, upgrades={"rostersize": 4}),
                BuildingSnapshot(id="guild", unlocked=True, upgrades={"skill_levels": 4, "cost": 3}),
                BuildingSnapshot(id="blacksmith", unlocked=True, upgrades={"weapon": 4, "armour": 4, "cost": 3}),
            ],
            roster=[
                _hero(1, "老兵", "man_at_arms", 6, skills=["crush", "rampart", "defender", "bolster"]),
                _hero(2, "修女", "vestal", 6, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
                _hero(3, "强盗", "highwayman", 6, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
                _hero(4, "瘟疫", "plague_doctor", 6, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
                _hero(11, "DD1老将", "crusader", 6, dd_done=1, trinkets=["dd_trinket"]),
                _hero(12, "DD1老将二", "hellion", 6, dd_done=1, trinkets=["dd_trinket"]),
                _hero(13, "DD1老将三", "houndmaster", 6, dd_done=1, trinkets=["dd_trinket"]),
            ],
            quests=[
                QuestSnapshot(
                    index=1, id="plot_darkest_dungeon_2", is_plot_quest=True, dungeon="darkestdungeon",
                    quest_type="plot_quest", difficulty=6, length=3, resolve_xp=8,
                    rewards=QuestRewards(gold=15000),
                )
            ],
        ),
    )

    # 4. Horror / dotStress region (Cove / Ruins veteran with madman/ghoul & curio cheatsheet).
    horror_req = CalcRequest(
        seed=203,
        gamedata_path=gd_path,
        snapshot=SaveSnapshot(
            game_mode="base",
            week=24,
            wallet=Wallet(gold=18000, bust=8, portrait=8, deed=8, crest=24),
            buildings=[
                BuildingSnapshot(id="stage_coach", unlocked=True),
                BuildingSnapshot(id="abbey", unlocked=True),
                BuildingSnapshot(id="sanitarium", unlocked=True),
            ],
            roster=[
                _hero(1, "恶女", "hellion", 3, stress=32.0, skills=["wicked_hack", "iron_swan", "if_it_bleeds", "barbaric_yawp"],
                      quirks=[
                          HeroQuirk(id="kleptomaniac", is_positive=False, is_locked=True),
                          HeroQuirk(id="alcoholism", is_positive=False),
                      ]),
                _hero(2, "小丑", "jester", 3, stress=18.0, skills=["inspiring_tune", "battle_ballad", "harvest", "slice_off"],
                      quirks=[HeroQuirk(id="calm", is_positive=False)]),
                _hero(3, "瘟疫", "plague_doctor", 3, stress=25.0, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"],
                      quirks=[HeroQuirk(id="ablutomania", is_positive=False)]),
                _hero(4, "神秘", "occultist", 3, stress=20.0, skills=["wyrd_reconstruction", "abyssal_artillery", "hands_from_abyss", "disruptive_curse"]),
            ],
            quests=[
                QuestSnapshot(
                    index=1, id="q_cove_vet", dungeon="cove", quest_type="explore",
                    difficulty=3, length=2, resolve_xp=6,
                    rewards=QuestRewards(gold=6500, heirlooms={"crest": 12}),
                )
            ],
        ),
    )

    # 5. Abomination transform (`set_mode` beast/human + non-trivial skills).
    abom_req = CalcRequest(
        seed=204,
        gamedata_path=gd_path,
        snapshot=SaveSnapshot(
            game_mode="base",
            week=15,
            wallet=Wallet(gold=12000, deed=6, crest=14),
            buildings=[
                BuildingSnapshot(id="stage_coach", unlocked=True),
                BuildingSnapshot(id="guild", unlocked=True),
            ],
            roster=[
                _hero(1, "憎恶", "abomination", 2, stress=15.0,
                      skills=["transform", "manacles", "vomit", "absolution", "rake", "rage", "slam"]),
                _hero(2, "训犬", "houndmaster", 2, stress=10.0,
                      skills=["hounds_rush", "howl", "blackjack", "guard_dog"]),
                _hero(3, "瘟疫", "plague_doctor", 2, stress=12.0,
                      skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
                _hero(4, "神秘", "occultist", 2, stress=8.0,
                      skills=["wyrd_reconstruction", "abyssal_artillery", "weakening_curse", "bloodlet"]),
            ],
            quests=[
                QuestSnapshot(
                    index=1, id="q_weald_abom", dungeon="weald", quest_type="cleanse",
                    difficulty=1, length=2, resolve_xp=4,
                    rewards=QuestRewards(gold=4500, heirlooms={"deed": 4}),
                )
            ],
        ),
    )

    return [
        ("week3_real", CalcRequest.model_validate(w3)),
        ("swine_prince", swine_req),
        ("dd2", dd2_req),
        ("horror_cove", horror_req),
        ("abomination_transform", abom_req),
    ]


def _assert_scenario_uses_real_gamedata_ids(
    label: str, req: CalcRequest, gd_full: GameData
) -> None:
    """Prevent fabricated hero/skill/trinket/quirk IDs in real-gamedata regression tests."""
    for hero in (*req.snapshot.roster, *req.snapshot.stage_coach_recruits):
        assert hero.hero_class in gd_full.heroes, f"{label}: unknown hero_class {hero.hero_class}"
        valid_skills = gd_full.heroes[hero.hero_class].combat_skills
        for sid in (*hero.unlocked_combat_skills, *hero.selected_combat_skills):
            assert sid in valid_skills, f"{label}: fake skill {hero.hero_class}.{sid}"
        for tid in hero.trinkets:
            assert tid in gd_full.trinkets, f"{label}: fake trinket {tid}"
        for q in hero.quirks:
            assert q.id in gd_full.quirks, f"{label}: fake quirk {q.id}"
    for t in req.snapshot.trinket_storage:
        assert t.id in gd_full.trinkets, f"{label}: fake storage trinket {t.id}"
    for t in req.snapshot.nomad_wagon_trinkets:
        assert t.id in gd_full.trinkets, f"{label}: fake nomad trinket {t.id}"


def test_full_vs_calc_gamedata_exact_zero_diff_multi_scenarios(monkeypatch: pytest.MonkeyPatch) -> None:
    full_path, calc_path = _require_real_gamedata_pair()
    monkeypatch.setenv("DD1_CALC_TIMESTAMP", FIXED_TS)

    # Verify >= 65% compression and matching schema_version/fingerprint.
    full_size, calc_size = full_path.stat().st_size, calc_path.stat().st_size
    assert (1.0 - calc_size / full_size) >= 0.65

    gd_full, w_full = load_gamedata(str(full_path))
    gd_calc, w_calc = load_gamedata(str(calc_path))
    assert not w_full and not w_calc
    assert gd_full.schema_version == 2 and gd_calc.schema_version == 2
    assert gd_full.game_fingerprint and gd_full.game_fingerprint == gd_calc.game_fingerprint

    # Snapshot GameData before calculations to verify zero in-memory mutation.
    calc_before = gd_calc.model_dump()
    covered_quirk_descs: set[str] = set()
    barehand_curio_checked = False

    for label, req_full in _build_multi_scenarios(str(full_path)):
        _assert_scenario_uses_real_gamedata_ids(label, req_full, gd_full)
        req_calc = req_full.model_copy(update={"gamedata_path": str(calc_path)})
        resp_full = run_calculation(req_full, gamedata=gd_full)
        resp_calc = run_calculation(req_calc, gamedata=gd_calc)
        assert resp_full.model_dump() == resp_calc.model_dump(), (
            f"Scenario `{label}` diverged between gamedata.json and gamedata_calc.json!"
        )
        for hero in req_full.snapshot.roster:
            for q in hero.quirks:
                key = f"str_quirk_description_{q.id}"
                if key in gd_full.localization_zh:
                    assert key in gd_calc.localization_zh
                    covered_quirk_descs.add(q.id)
        if label == "swine_prince":
            assert resolve_skill_capability(gd_calc, "arbalest", "flare").clears_mark is True
            top_swine = resp_calc.quest_recommendations[0]
            assert any(
                m.hero_class == "arbalest" and any(sk.id == "flare" for sk in m.recommended_skills)
                for m in top_swine.party
            ), "Swine Prince scenario must exercise real arbalest.flare untag path"
            assert top_swine.boss_checks and all(c.passed for c in top_swine.boss_checks)
        if label == "horror_cove":
            cheatsheet = resp_calc.quest_recommendations[0].provisions.curio_cheatsheet
            assert cheatsheet.must_use_item and cheatsheet.safe_barehand and cheatsheet.avoid
            barehand_curio_checked = any(
                c.region.lower() in ("cove", "all") and bool(c.barehand_outcomes)
                for c in gd_calc.curios.values()
            )

    assert {"kleptomaniac", "ablutomania", "alcoholism", "calm"} <= covered_quirk_descs
    assert barehand_curio_checked, "Equivalence suite must exercise curios with barehand_outcomes"
    assert gd_calc.model_dump() == calc_before, "In-memory GameData was mutated during calculation!"


def _spawn_daemon(gamedata_path: Path, env: dict[str, str]) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-m", "dd1_calc", "--daemon", "--gamedata", str(gamedata_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )


def _send_and_read(proc: subprocess.Popen[str], payload: dict[str, Any] | str) -> dict[str, Any]:
    assert proc.stdin is not None and proc.stdout is not None
    line = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    proc.stdin.write(line + "\n")
    proc.stdin.flush()
    reply_line = proc.stdout.readline()
    assert reply_line, "daemon unexpectedly closed stdout"
    return json.loads(reply_line)


def test_daemon_protocol_determinism_error_recovery_hot_reload_and_shutdown(tmp_path: Path) -> None:
    _, calc_path = _require_real_gamedata_pair()
    tmp_gd = tmp_path / "gamedata_calc_live.json"
    tmp_gd.write_bytes(calc_path.read_bytes())

    env = {**os.environ, "DD1_CALC_TIMESTAMP": FIXED_TS, "PYTHONUTF8": "1"}
    proc = _spawn_daemon(tmp_gd, env)
    try:
        assert proc.stdout is not None
        ready_line = proc.stdout.readline()
        ready = json.loads(ready_line)
        assert ready["type"] == "ready"
        assert ready["schema_version"] == SCHEMA_VERSION
        assert ready["game_fingerprint"]
        assert ready["pid"] > 0
        assert isinstance(ready["load_ms"], int) and ready["load_ms"] >= 0

        req_dict = make_week3_high_stress_request(str(tmp_gd))
        r1 = _send_and_read(proc, {"id": "r-1", "op": "calc", "request": req_dict})
        r2 = _send_and_read(proc, {"id": "r-2", "op": "calc", "request": req_dict})
        assert r1["id"] == "r-1" and r1["ok"] is True
        assert r2["id"] == "r-2" and r2["ok"] is True
        # Byte-for-byte identical response across consecutive daemon runs.
        assert json.dumps(r1["response"], sort_keys=True, ensure_ascii=False) == json.dumps(
            r2["response"], sort_keys=True, ensure_ascii=False
        )
        # Matches direct in-process calculation exactly.
        direct = run_calculation(CalcRequest.model_validate(req_dict)).model_dump(mode="json")
        # Direct run uses current env unless set; compare excluding generated_at if different.
        assert {**r1["response"], "generated_at": FIXED_TS} == {**direct, "generated_at": FIXED_TS}

        # Invalid business requests return ok=False without killing the daemon.
        bad_req = {**req_dict, "schema_version": 1}
        err1 = _send_and_read(proc, {"id": "r-bad-schema", "op": "calc", "request": bad_req})
        assert err1["id"] == "r-bad-schema" and err1["ok"] is False and err1["error"]

        bad_constraints = {**req_dict, "constraints": {"pin_heroes": [1, 2, 3, 4, 5]}}
        err2 = _send_and_read(proc, {"id": "r-bad-c", "op": "calc", "request": bad_constraints})
        assert err2["id"] == "r-bad-c" and err2["ok"] is False and "不能超过 4 名" in err2["error"]

        err_json = _send_and_read(proc, "{not valid json")
        assert err_json["ok"] is False

        err_op = _send_and_read(proc, {"id": "r-bad-op", "op": "unknown_op"})
        assert err_op["id"] == "r-bad-op" and err_op["ok"] is False

        # Daemon remains healthy after errors.
        r3 = _send_and_read(proc, {"id": "r-3", "op": "calc", "request": req_dict})
        assert r3["id"] == "r-3" and r3["ok"] is True
        plan_id_before = r3["response"]["plan_id"]

        # Modify temp gamedata fingerprint + mtime to trigger transparent hot reload.
        raw_gd = json.loads(tmp_gd.read_text(encoding="utf-8"))
        raw_gd["game_fingerprint"] = "hot_reloaded_fp_v2_99999999"
        tmp_gd.write_text(json.dumps(raw_gd, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        st = tmp_gd.stat()
        os.utime(tmp_gd, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))

        r4 = _send_and_read(proc, {"id": "r-4", "op": "calc", "request": req_dict})
        assert r4["id"] == "r-4" and r4["ok"] is True
        assert r4["response"]["plan_id"] != plan_id_before

        # Graceful shutdown returns ok=True and exit code 0.
        bye = _send_and_read(proc, {"id": "r-99", "op": "shutdown"})
        assert bye == {"id": "r-99", "ok": True}
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_daemon_fd1_isolation_and_eof_exit(sample_gamedata_path: Path) -> None:
    # Verify both Python print() AND raw OS fd-1 writes redirect to stderr without polluting JSON-Lines.
    harness = "\n".join([
        "import os, sys",
        "import dd1_calc.daemon as d",
        "orig = d._handle_calc_frame",
        "def noisy(req_id, frame, cache):",
        "    print('PY_STDOUT_NOISE')",
        "    os.write(1, b'NATIVE_FD1_NOISE\\n')",
        "    return orig(req_id, frame, cache)",
        "d._handle_calc_frame = noisy",
        "raise SystemExit(d.run_daemon(sys.argv[1]))",
    ])
    env = {**os.environ, "DD1_CALC_TIMESTAMP": FIXED_TS, "PYTHONUTF8": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-c", harness, str(sample_gamedata_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        req_dict = make_week3_high_stress_request(str(sample_gamedata_path))
        frame = json.dumps({"id": "noise-1", "op": "calc", "request": req_dict}, ensure_ascii=False) + "\n"
        # Closing stdin immediately after sending tests EOF graceful exit (code 0).
        out, err = proc.communicate(input=frame, timeout=15)
        assert proc.returncode == 0, err
        lines = [ln for ln in out.splitlines() if ln.strip()]
        assert len(lines) == 2
        ready = json.loads(lines[0])
        resp = json.loads(lines[1])
        assert ready["type"] == "ready"
        assert resp["id"] == "noise-1" and resp["ok"] is True
        assert "PY_STDOUT_NOISE" not in out and "NATIVE_FD1_NOISE" not in out
        assert "PY_STDOUT_NOISE" in err and "NATIVE_FD1_NOISE" in err
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_plan_id_incorporates_normalized_constraints(
    sample_gamedata_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DD1_CALC_TIMESTAMP", FIXED_TS)
    raw_gd = json.loads(sample_gamedata_path.read_text(encoding="utf-8"))
    raw_gd["trinkets"]["sun_ring"] = {"id": "sun_ring", "rarity": "uncommon", "price": 5000, "buffs": ["ACC5"]}
    raw_gd["heirloom_exchanges"] = [
        {"from_type": "crest", "from_amount": 3, "to_type": "deed", "to_amount": 1},
        {"from_type": "bust", "from_amount": 3, "to_type": "portrait", "to_amount": 1},
    ]
    sample_gamedata_path.write_text(json.dumps(raw_gd, ensure_ascii=False), encoding="utf-8")

    base_dict = make_week3_high_stress_request(str(sample_gamedata_path))
    base_dict["snapshot"]["wallet"]["gold"] = 25000
    base_dict["snapshot"]["nomad_wagon_trinkets"] = [
        {"id": "sun_ring", "name_zh": "太阳戒指", "rarity": "uncommon", "price": 5000}
    ]

    resp_none = run_calculation(CalcRequest.model_validate(base_dict))
    resp_empty = run_calculation(
        CalcRequest.model_validate({**base_dict, "constraints": ScenarioConstraints().model_dump()})
    )
    assert resp_none.plan_id == resp_empty.plan_id

    c_unsorted = ScenarioConstraints(
        pin_quest_index=4,
        pin_heroes=[13, 7, 13],
        pin_actions=[" nomad_trinket:sun_ring ", "nomad_trinket:sun_ring"],
        hypothetical_exchanges=[
            HypotheticalExchange(from_type="crest", to_type="deed", count=2),
            HypotheticalExchange(from_type="bust", to_type="portrait", count=1),
            HypotheticalExchange(from_type="crest", to_type="deed", count=2),
        ],
        torch_strategy="dim",
        gold_reserve_floor=5000,
    )
    c_sorted = ScenarioConstraints(
        pin_quest_index=4,
        pin_heroes=[7, 13],
        pin_actions=["nomad_trinket:sun_ring"],
        hypothetical_exchanges=[
            HypotheticalExchange(from_type="bust", to_type="portrait", count=1),
            HypotheticalExchange(from_type="crest", to_type="deed", count=2),
        ],
        torch_strategy="dim",
        gold_reserve_floor=5000,
    )
    resp_u = run_calculation(CalcRequest.model_validate({**base_dict, "constraints": c_unsorted.model_dump()}))
    resp_s = run_calculation(CalcRequest.model_validate({**base_dict, "constraints": c_sorted.model_dump()}))
    assert resp_u.plan_id == resp_s.plan_id
    assert resp_u.plan_id != resp_none.plan_id

    # Changing a single constraint field alters plan_id deterministically.
    c_torchless = c_sorted.model_copy(update={"torch_strategy": "torchless"})
    resp_tl = run_calculation(CalcRequest.model_validate({**base_dict, "constraints": c_torchless.model_dump()}))
    assert resp_tl.plan_id != resp_s.plan_id


def test_ngp_deadline_risk_warnings_and_mode_aliases_with_real_gamedata_calc() -> None:
    _, calc_path = _require_real_gamedata_pair()
    gd_calc, warns = load_gamedata(str(calc_path))
    assert not warns

    # All NGP mode aliases (including ngp) must resolve to the same override & cost multiplier.
    for alias in ("new_game_plus", "stygian", "bloodmoon", "ngp"):
        ov = gd_calc.mode_override(alias)
        assert ov is not None
        assert int(ov.rules_patch.get("new_game_plus_week_limit", 0)) == 86
        assert int(ov.rules_patch.get("new_game_plus_hero_death_limit", 0)) == 12
        assert gd_calc.activity_cost_multiplier(5, alias) == 2.0

    def _run_ngp(mode: str, week: int, dead_count: int) -> list[Any]:
        living = [
            _hero(1, "十字军", "crusader", 2, skills=["smite", "stunning_blow", "inspiring_cry", "holy_lance"]),
            _hero(2, "强盗", "highwayman", 2, skills=["wicked_slice", "pistol_shot", "duelist_advance", "opened_vein"]),
            _hero(3, "修女", "vestal", 2, skills=["divine_grace", "gods_comfort", "dazzling_light", "judgement"]),
            _hero(4, "瘟疫", "plague_doctor", 2, skills=["blinding_gas", "plague_grenade", "noxious_blast", "battlefield_medicine"]),
        ]
        dead = [
            HeroSnapshot(guid=100 + i, name=f"阵亡{i}", hero_class="crusader", status="dead")
            for i in range(dead_count)
        ]
        req = CalcRequest(
            seed=310,
            gamedata_path=str(calc_path),
            snapshot=SaveSnapshot(
                game_mode=mode,
                week=week,
                wallet=Wallet(gold=15000),
                buildings=[BuildingSnapshot(id="stage_coach", unlocked=True)],
                roster=[*living, *dead],
                quests=[QuestSnapshot(index=1, id="q_ngp", dungeon="crypts", difficulty=1, length=1)],
            ),
        )
        return [w for w in run_calculation(req, gamedata=gd_calc).warnings if w.code == "DEADLINE_RISK"]

    # High-risk danger boundaries (week 82/86 & 10/12 dead; week 80/86 & 9/12 dead across aliases).
    d_82 = _run_ngp("new_game_plus", week=82, dead_count=10)
    assert len(d_82) == 2 and all(w.severity == "danger" for w in d_82)
    assert any("82/86" in w.message for w in d_82) and any("10/12" in w.message for w in d_82)

    d_ngp_80 = _run_ngp("ngp", week=80, dead_count=9)
    assert len(d_ngp_80) == 2 and all(w.severity == "danger" for w in d_ngp_80)

    # Warn zone (week 76/86 -> 10 left; 8/12 dead -> 4 left).
    w_zone = _run_ngp("stygian", week=76, dead_count=8)
    assert len(w_zone) == 2 and all(w.severity == "warn" for w in w_zone)

    # Safe zone & non-NGP mode must NOT fire false DEADLINE_RISK alerts.
    assert _run_ngp("bloodmoon", week=20, dead_count=2) == []
    assert _run_ngp("base", week=85, dead_count=12) == []


def test_daemon_gamedata_cache_never_poisons_on_transient_error_or_corrupt_json(
    sample_gamedata_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = _GamedataCache()
    fail_once = {"flag": True}
    orig_read_text = Path.read_text

    def _flaky_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if self.resolve() == sample_gamedata_path.resolve() and fail_once["flag"]:
            fail_once["flag"] = False
            raise PermissionError("simulated AV transient lock")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _flaky_read_text)
    gd_fail, warns_fail = cache.get_or_load(str(sample_gamedata_path))
    assert warns_fail and not gd_fail.heroes
    assert cache._key is None and cache._gamedata is None

    # Same file, identical mtime_ns/size/ino -> must transparently retry and load real heroes.
    gd_ok, warns_ok = cache.get_or_load(str(sample_gamedata_path))
    assert not warns_ok and len(gd_ok.heroes) >= 4
    assert cache._key is not None and len(cache._key) == 4

    # Corrupt JSON must not poison cache; restoring file (even with restored mtime_ns) recovers.
    corrupt_path = tmp_path / "corrupt_gd.json"
    corrupt_path.write_text("{broken json", encoding="utf-8")
    st_corrupt = corrupt_path.stat()
    gd_bad, warns_bad = cache.get_or_load(str(corrupt_path))
    assert warns_bad and not gd_bad.heroes and cache._key is None

    corrupt_path.write_bytes(sample_gamedata_path.read_bytes())
    os.utime(corrupt_path, ns=(st_corrupt.st_atime_ns, st_corrupt.st_mtime_ns))
    gd_recovered, warns_recovered = cache.get_or_load(str(corrupt_path))
    assert not warns_recovered and len(gd_recovered.heroes) >= 4

    # Daemon preload failure logs warning to stderr instead of silently dropping warnings.
    missing_path = tmp_path / "does_not_exist.json"
    proc = _spawn_daemon(missing_path, {**os.environ, "PYTHONUTF8": "1"})
    try:
        bye_frame = json.dumps({"id": "bye", "op": "shutdown"}) + "\n"
        out, err = proc.communicate(input=bye_frame, timeout=10)
        assert proc.returncode == 0
        lines = [ln for ln in out.splitlines() if ln.strip()]
        assert json.loads(lines[0])["type"] == "ready"
        assert "预加载" in err or "不存在" in err
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_untreated_afflicted_hero_emits_danger_hero_afflicted_warning() -> None:
    _, calc_path = _require_real_gamedata_pair()
    gd_calc, warns = load_gamedata(str(calc_path))
    assert not warns

    base_req = make_week3_high_stress_request(str(calc_path))
    # Mirror real Week 3 save: #7 afflicted (abusive, stress 94) and NOT in top-4 starter party.
    base_req["snapshot"]["roster"][2]["stress"] = 94.0
    base_req["snapshot"]["roster"][2]["affliction_type_id"] = "abusive"

    resp_untreated = run_calculation(CalcRequest.model_validate(base_req), gamedata=gd_calc)
    top_guids = {m.hero_guid for m in resp_untreated.quest_recommendations[0].party}
    assert 7 not in top_guids
    aff_warns = [w for w in resp_untreated.warnings if w.code == "HERO_AFFLICTED"]
    assert len(aff_warns) == 1
    assert aff_warns[0].severity == "danger"
    assert "昆切尔布斯" in aff_warns[0].message and "暴虐" in aff_warns[0].message
    assert "修道院" not in aff_warns[0].message and "清零压力" not in aff_warns[0].message

    # Once hero #7 enters Abbey/Tavern, the untreated town affliction danger clears.
    staffed_req = json.loads(json.dumps(base_req))
    staffed_req["snapshot"]["roster"][2]["status"] = "staffed"
    staffed_req["snapshot"]["roster"][2]["building_name"] = "abbey"
    staffed_req["snapshot"]["roster"][2]["activity_id"] = "meditation"
    resp_staffed = run_calculation(CalcRequest.model_validate(staffed_req), gamedata=gd_calc)
    assert not any(w.code == "HERO_AFFLICTED" for w in resp_staffed.warnings)

    # While in_raid=True, town-only untreated affliction warning is suppressed.
    in_raid_req = json.loads(json.dumps(base_req))
    in_raid_req["snapshot"]["in_raid"] = True
    resp_raid = run_calculation(CalcRequest.model_validate(in_raid_req), gamedata=gd_calc)
    assert not any(
        w.code == "HERO_AFFLICTED" and "待休整警示" in w.message for w in resp_raid.warnings
    )


def test_stress_relief_checklist_shows_branch_name_and_allows_any_legal_relief_room() -> None:
    _, calc_path = _require_real_gamedata_pair()
    gd_calc, _ = load_gamedata(str(calc_path))
    req_dict = make_week3_high_stress_request(str(calc_path))
    req_dict["snapshot"]["roster"][0]["stress"] = 92.0
    req_dict["snapshot"]["roster"][0]["affliction_type_id"] = "abusive"
    resp = run_calculation(CalcRequest.model_validate(req_dict), gamedata=gd_calc)

    relief_items = [c for c in resp.checklist if c.matcher.kind == "stress_relief"]
    assert relief_items
    for item in relief_items:
        assert "推荐" in item.title
        assert any(room in item.title for room in ("回廊", "布道厅", "忏悔室", "吧台", "赌场", "妓院"))
        assert item.matcher.expected_activity is None


def test_nomad_trinket_advice_respects_cash_buffer_and_cumulative_spend() -> None:
    _, calc_path = _require_real_gamedata_pair()
    gd_calc, warns = load_gamedata(str(calc_path))
    assert not warns

    def _run_nomad(gold: int, buffer_floor: int) -> list[Any]:
        snap = SaveSnapshot(
            week=12,
            wallet=Wallet(gold=gold),
            nomad_wagon_trinkets=[
                NomadTrinket(id="feather_crystal", name_zh="羽毛水晶", rarity="rare", price=8000),
                NomadTrinket(id="blasphemous_vial", name_zh="亵渎魔药瓶", rarity="very_rare", price=8000),
            ],
        )
        c = ScenarioConstraints(gold_reserve_floor=buffer_floor)
        prob = build_economic_problem_from_snapshot(snap, gd_calc, [], constraints=c)
        return solve_economy(prob, gd_calc.heirloom_exchanges, constraints=c).nomad_trinket_advice

    # 12000 gold - 1500 buffer = 10500 spendable -> only 1 of the two 8000g trinkets can be "buy".
    tight_advice = _run_nomad(12000, 1500)
    assert sum(1 for a in tight_advice if a.decision == "buy") == 1
    assert sum(1 for a in tight_advice if a.decision == "skip_budget_focus") == 1

    # When gold cannot afford either 8000g trinket, neither can be "buy".
    very_tight = _run_nomad(7500, 1500)
    assert len(very_tight) == 2
    assert all(a.decision == "skip_budget_focus" for a in very_tight)

    # When spendable >= 16000 (18000 - 1500 = 16500), both high-value trinkets are recommended.
    ample_advice = _run_nomad(18000, 1500)
    assert sum(1 for a in ample_advice if a.decision == "buy") == 2
