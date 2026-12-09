"""Route candidate construction, CRN physics valuation, and economic tier expansion."""

from __future__ import annotations

from dataclasses import dataclass, field

from dd1_calc.boss_rules import detect_boss_profile, evaluate_boss_checks
from dd1_calc.combat_encounters import EncounterPool
from dd1_calc.combat_expedition import (
    ExpeditionSimResult,
    STRATEGY_LABELS_ZH,
    derive_risk_level_from_metrics,
    simulate_expedition_crn,
)
from dd1_calc.combat_threats import DungeonThreatProfile
from dd1_calc.econ_models import RouteEconCandidate
from dd1_calc.econ_pricing import TownEventModifiers
from dd1_calc.econ_valuation import (
    estimate_level_cliff,
    estimate_route_raw_inflow,
    estimate_route_repair_cost,
    estimate_route_tail_loss,
)
from dd1_calc.gamedata import GameData
from dd1_calc.models import (
    BossCheckItem, HeroSnapshot, PartyMemberPlan, ProvisionPlanSet, QuestRecommendation,
    QuestSnapshot, RiskMode, RoutePhysicsMetrics, SaveSnapshot, ScenarioConstraints, SkillPlanItem,
    TorchStrategy, TrinketRef, WarningItem, torch_level_for,
)
from dd1_calc.optimizer_cpsat import CandidateHero, PartySelection, guild_unlock_cost
from dd1_calc.optimizer_tiers import (
    ProvisionTierDelta,
    apply_tier_delta_to_metrics,
    build_route_tier_deltas,
    build_top_route_warnings,
    estimate_quest_assets_value as estimate_quest_assets_value,
)
from dd1_calc.provisions import build_provisions
from dd1_calc.roster_rules import affliction_name_zh
from dd1_calc.scoring import score_quirk
from dd1_calc.skill_profiles import SkillCapability, get_hero_skill_capabilities, has_anti_ambush_camping

ELIGIBLE_STATUSES = {"available", "idle", ""}
_LENGTH_ZH: dict[int, str] = {1: "短本", 2: "中本", 3: "长本", 4: "极长本"}
_RISK_ZH: dict[str, str] = {"low": "低", "medium": "中", "high": "高"}


@dataclass(frozen=True)
class RouteCandidateBundle:
    """Evaluated Step 1+2 candidate ready for Step 3 economic CP-SAT and Rank 1-3 binding."""

    base_route_id: str
    quest: QuestSnapshot
    party: list[PartyMemberPlan]
    equipped_caps: list[list[SkillCapability]]
    selected_heroes: list[HeroSnapshot]
    provisions: ProvisionPlanSet
    boss_checks: list[BossCheckItem]
    sim: ExpeditionSimResult
    physics_metrics: RoutePhysicsMetrics
    risk_level: str
    reward_detail: str
    assets_value: float
    heirloom_value: float
    level_cliff_cost: float
    level_cliff_warning: WarningItem | None
    tail_loss: float
    is_boss: bool
    boss_checks_passed: bool
    unlock_action_ids: tuple[str, ...]
    unquantified_notes: list[str]
    has_afflicted: bool = False
    tier_deltas: dict[str, ProvisionTierDelta] = field(default_factory=dict)
    strategy_role: str = "steady_progress"
    strategy_label_zh: str = "稳健推进"
    utility_score: float = 0.0
    slot_tag: str = "primary"


def count_available_dd_trinkets(snapshot: SaveSnapshot) -> int:
    total = sum(int(i.count) for i in snapshot.trinket_storage if i.id == "dd_trinket")
    return total + sum(1 for h in snapshot.roster if h.is_living() for tid in h.trinkets if tid == "dd_trinket")


def owned_trinket_counts(snapshot: SaveSnapshot) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in snapshot.trinket_storage:
        if item.count > 0:
            counts[item.id] = counts.get(item.id, 0) + int(item.count)
    for h in snapshot.roster:
        if h.is_living():
            for tid in h.trinkets:
                counts[tid] = counts.get(tid, 0) + 1
    return counts


def build_candidates(
    snapshot: SaveSnapshot, quest: QuestSnapshot, threat: DungeonThreatProfile, gamedata: GameData,
    *, torch_level: float = 85.0, ignore_level_cap: bool = False,
) -> list[CandidateHero]:
    cap = 99 if ignore_level_cap else gamedata.resolve_level_cap(quest.difficulty, snapshot.game_mode)
    is_dd = quest.dungeon.lower() == "darkestdungeon"
    is_rad = snapshot.game_mode.lower().strip() == "radiant"
    out: list[CandidateHero] = []
    seen: set[int] = set()

    def _add(h: HeroSnapshot, from_coach: bool) -> None:
        if h.guid in seen or h.resolve_level > cap or (is_dd and (not is_rad) and h.dd_quests_completed > 0):
            return
        seen.add(h.guid)
        skills = get_hero_skill_capabilities(h, gamedata)
        is_h = any(sk.heal_max > 0 for sk in skills.values())
        qb = sum(
            score_quirk(
                q, gamedata, threat.dungeon, threat.primary_enemy_type,
                hero_stress=h.stress, is_healer=is_h, hero_class=h.hero_class,
                torch_level=torch_level, difficulty=quest.difficulty,
            )[0]
            for q in h.quirks
        )
        out.append(CandidateHero(
            hero=h, is_from_coach=from_coach, skills=skills,
            anti_ambush=has_anti_ambush_camping(h, gamedata), quirk_bonus=qb,
        ))

    for h in snapshot.roster:
        if h.status.lower() in ELIGIBLE_STATUSES:
            _add(h, False)
    for rec in snapshot.stage_coach_recruits:
        _add(rec, True)
    return sorted(out, key=lambda c: (c.is_from_coach, c.hero.guid))


def _role_note(cand: CandidateHero, pos: int, skills: list[SkillCapability], gd: GameData) -> str:
    tags: list[str] = []
    if cand.hero.is_afflicted():
        tags.append(f"已折磨({affliction_name_zh(cand.hero.affliction_type_id, gd)})")
    if any(sk.heal_max > 0 for sk in skills):
        tags.append("治疗续航")
    if any(sk.stress_heal > 0 for sk in skills):
        tags.append("队内减压")
    if any(sk.stun_chance > 0 and pos in sk.launch_ranks for sk in skills):
        tags.append("先手眩晕")
    if any(sk.can_hit_backline and pos in sk.launch_ranks for sk in skills):
        tags.append("3-4号位打击")
    if any(sk.is_guard for sk in skills):
        tags.append("守护承伤")
    if cand.anti_ambush:
        tags.append("扎营防伏击")
    if cand.is_from_coach:
        tags.append("本周马车现招")
    return " + ".join(tags) if tags else ("前排承伤输出" if pos <= 2 else "后排辅助输出")


def assemble_party(
    sel: PartySelection, snap: SaveSnapshot, gd: GameData, guild_unlocked: bool
) -> tuple[
    list[PartyMemberPlan], list[int], list[list[SkillCapability]], list[list[str]],
    list[HeroSnapshot], dict[int, list[str]], tuple[str, ...],
]:
    u_cost = guild_unlock_cost(snap, gd)
    plans, pos_l, caps_l, ids_l, heroes, trk_m, u_ids = [], [], [], [], [], {}, []
    for pos, cand, sks, trks in sel.assignments:
        h, sk_l, tk_l = cand.hero, list(sks), list(trks)
        pos_l.append(pos)
        heroes.append(h)
        caps_l.append(sk_l)
        ids_l.append([s.skill_id for s in sk_l])
        trk_m[h.guid] = tk_l
        unlocked = set(h.unlocked_combat_skills) | set(h.selected_combat_skills)
        sk_items: list[SkillPlanItem] = []
        for s in sk_l:
            is_un = (not unlocked) or (s.skill_id in unlocked)
            cost = 0 if is_un else (u_cost if guild_unlocked else 0)
            if not is_un and guild_unlocked:
                u_ids.append(f"unlock_skill:{h.guid}:{s.skill_id}")
            sk_items.append(SkillPlanItem(id=s.skill_id, name_zh=s.name_zh, already_unlocked=is_un, unlock_cost=cost))
        t_refs = [TrinketRef(id=t, name_zh=gd.tr(f"str_inventory_title_trinket{t}", t)) for t in tk_l]
        cls_zh = h.class_name_zh or gd.tr(f"hero_class_name_{h.hero_class}", h.hero_class)
        plans.append(PartyMemberPlan(
            position=pos, hero_guid=h.guid, name=h.name, hero_class=h.hero_class, class_name_zh=cls_zh,
            is_recruit_from_coach=cand.is_from_coach, recommended_skills=sk_items,
            recommended_trinkets=t_refs, role_note=_role_note(cand, pos, sk_l, gd),
        ))
    return plans, pos_l, caps_l, ids_l, heroes, trk_m, tuple(sorted(set(u_ids)))


def evaluate_party_candidate(
    quest: QuestSnapshot, cand_idx: int, sel: PartySelection, snap: SaveSnapshot, gd: GameData,
    risk_mode: RiskMode, torch_strat: TorchStrategy, seed: int, *,
    events: TownEventModifiers, keep_set: set[int], kappa_death: float, dd_avail: int,
    guild_unlocked: bool, reward_detail: str, assets_val: float, heirloom_val: float,
    sim_cache: dict[object, ExpeditionSimResult] | None = None,
    pool_override: EncounterPool | None = None, n_trials: int | None = None,
    l2_cache: dict[object, dict[str, tuple[int, float, bool]]] | None = None,
) -> RouteCandidateBundle:
    plans, pos_l, caps_l, ids_l, heroes, trk_m, u_ids = assemble_party(sel, snap, gd, guild_unlocked)
    provs = build_provisions(
        quest, heroes, caps_l, gd,
        chosen_trinkets=trk_m, risk_mode=risk_mode, torch_strategy=torch_strat, snapshot=snap,
    )
    boss_p = detect_boss_profile(quest)
    b_checks = evaluate_boss_checks(
        quest, plans, gd, provisions=provs, available_dd_trinkets=dd_avail, equipped_caps=caps_l
    )
    b_pass = all(c.passed for c in b_checks)
    steady_p = int(provs.steady_plan.total_cost)
    dmg_bonus = float(events.dungeon_dmg_bonus.get(quest.dungeon, 0.0))
    eff_trials = int(n_trials) if n_trials is not None else 80
    sim_key = (
        quest.dungeon, quest.difficulty, quest.length, boss_p.key if boss_p else "",
        torch_strat, steady_p > 0, round(dmg_bonus, 4), eff_trials,
        0 if gd.loot_tables else quest.rewards.gold,
        tuple((p, h.guid, tuple(s), tuple(trk_m.get(h.guid, ()))) for p, h, s in zip(pos_l, heroes, ids_l)),
    )
    sim = sim_cache.get(sim_key) if sim_cache is not None else None
    if sim is None:
        sim = simulate_expedition_crn(
            quest, heroes, pos_l, ids_l, trk_m, gd,
            game_mode=snap.game_mode, torch_strategy=torch_strat, provision_cost=steady_p,
            seed=seed, n_trials=eff_trials, pool_override=pool_override, dungeon_dmg_bonus=dmg_bonus,
        )
        if sim_cache is not None:
            sim_cache[sim_key] = sim
    p_complete = max(0.0, 1.0 - float(sim.retreat_prob))
    gross = (
        int(round(estimate_route_raw_inflow(
            quest, heroes, torch_level_for(torch_strat), sim.retreat_prob, gd,
            expected_deaths=sim.expected_deaths,
        )))
        if gd.loot_tables
        else int(sim.physics_metrics.expected_gross_loot)
    )
    repair = int(round(estimate_route_repair_cost(
        heroes, sim.expected_end_stress_by_guid, sim.expected_aff_prob_by_guid,
        sim.expected_disease_prob_by_guid, keep_set, snap, gd,
        events=events, death_probs=sim.expected_death_prob_by_guid,
    )))
    pm = sim.physics_metrics.model_copy(update={
        "expected_gross_loot": gross,
        "expected_provision_cost": steady_p,
        "expected_repair_cost": repair,
        "expected_net_cashflow": gross - steady_p - repair,
    })
    has_aff = any(h.is_afflicted() for h in heroes)
    risk_lv = "high" if (has_aff or (boss_p is not None and not b_pass)) else derive_risk_level_from_metrics(pm)
    cliff_c, cliff_w = estimate_level_cliff(quest, heroes, snap, gd, events=events)
    tail = estimate_route_tail_loss(
        heroes, sim.expected_death_prob_by_guid, sim.expected_aff_prob_by_guid,
        snap, gd, kappa_death=kappa_death, deaths_door_risk_pct=pm.deaths_door_risk_pct,
        t1_suppression_pct=pm.t1_suppression_pct, affliction_risk_pct=pm.affliction_risk_pct,
    )
    deltas = build_route_tier_deltas(
        quest, heroes, provs, gd, torch_strat=torch_strat, snapshot=snap, gross_steady=gross, l2_cache=l2_cache
    )
    return RouteCandidateBundle(
        base_route_id=f"route:{quest.index}:{cand_idx}", quest=quest, party=plans, equipped_caps=caps_l,
        selected_heroes=heroes, provisions=provs, boss_checks=b_checks, sim=sim, physics_metrics=pm,
        risk_level=risk_lv, reward_detail=reward_detail,
        assets_value=round(assets_val * p_complete, 1),
        heirloom_value=round(heirloom_val * p_complete, 1),
        level_cliff_cost=cliff_c, level_cliff_warning=cliff_w, tail_loss=tail,
        is_boss=boss_p is not None, boss_checks_passed=b_pass, unlock_action_ids=u_ids,
        unquantified_notes=list(dict.fromkeys(sim.unquantified_notes)),
        has_afflicted=has_aff, tier_deltas=deltas, slot_tag=sel.slot_tag,
    )


def _make_econ_route(b: RouteCandidateBundle, tier: str, boss_pen: float) -> RouteEconCandidate:
    delta = b.tier_deltas.get(tier) or ProvisionTierDelta(int(b.provisions.steady_plan.total_cost), 0, 0, 0.0, 0.0, 0.0)
    pm_t = apply_tier_delta_to_metrics(b.physics_metrics, delta)
    p_complete = max(0.0, 1.0 - float(b.sim.retreat_prob))
    return RouteEconCandidate(
        route_id=f"{b.base_route_id}:{tier}", quest_index=b.quest.index, quest_id=b.quest.id,
        title_zh=b.quest.id, strategy_role=b.strategy_role,
        party_guids=tuple(m.hero_guid for m in b.party),
        coach_recruit_guids=tuple(m.hero_guid for m in b.party if m.is_recruit_from_coach),
        required_unlock_action_ids=b.unlock_action_ids,
        provision_gold=int(pm_t.expected_provision_cost),
        expected_raw_inflow=float(pm_t.expected_gross_loot),
        expected_repair_cost=float(pm_t.expected_repair_cost),
        expected_assets_value=b.assets_value, level_cliff_cost=b.level_cliff_cost,
        expected_tail_loss=round(b.tail_loss + boss_pen + delta.extra_tail, 1),
        expected_heirloom_inflow={
            k: int(round(int(v) * p_complete))
            for k, v in b.quest.rewards.heirlooms.items()
            if int(round(int(v) * p_complete)) > 0
        },
    )


def expand_econ_candidates(
    selected: list[RouteCandidateBundle], all_b: list[RouteCandidateBundle], snap: SaveSnapshot
) -> tuple[list[RouteCandidateBundle], list[RouteEconCandidate]]:
    bundles = list(selected)
    has_passing = any((not b.is_boss) or b.boss_checks_passed for b in bundles)
    if not any((not b.unlock_action_ids) and ((not has_passing) or (not b.is_boss) or b.boss_checks_passed) for b in bundles):
        z = [b for b in all_b if not b.unlock_action_ids and (not b.is_boss or b.boss_checks_passed)]
        if not z and not has_passing:
            z = [b for b in all_b if not b.unlock_action_ids]
        if z:
            z.sort(key=lambda b: (b.has_afflicted, b.physics_metrics.deaths_door_risk_pct, b.physics_metrics.affliction_risk_pct, b.base_route_id))
            bundles.append(z[0])
    econ_routes: list[RouteEconCandidate] = []
    min_budget = min((int(b.provisions.budget_plan.total_cost) for b in bundles), default=0)
    broke_mode = snap.wallet.gold < max(1, min_budget)
    fb_count = 0
    for b in bundles:
        boss_pen = 12000.0 if (b.is_boss and not b.boss_checks_passed) else 0.0
        econ_routes.append(_make_econ_route(b, "steady", boss_pen))
        if "budget" in b.tier_deltas:
            econ_routes.append(_make_econ_route(b, "budget", boss_pen))
        if (not b.unlock_action_ids) and (broke_mode or fb_count == 0):
            fb_count += 1
            econ_routes.append(_make_econ_route(b, "fallback", boss_pen))
    if fb_count == 0:
        zb = next((b for b in all_b if not b.unlock_action_ids), None)
        if zb is not None:
            boss_pen = 12000.0 if (zb.is_boss and not zb.boss_checks_passed) else 0.0
            if zb.base_route_id not in {x.base_route_id for x in bundles}:
                bundles.append(zb)
            econ_routes.append(_make_econ_route(zb, "fallback", boss_pen))
    return bundles, econ_routes


def apply_skip_town_step1_bans(
    snapshot: SaveSnapshot, gamedata: GameData, step1_c: ScenarioConstraints | None
) -> ScenarioConstraints | None:
    """When skip_town_spending is set, block non-pinned paid skill unlocks during Step 1."""
    if step1_c is None or not step1_c.skip_town_spending:
        return step1_c
    pinned = set(step1_c.pin_actions)
    extra_bans = set(step1_c.ban_actions)
    for hero in (*snapshot.roster, *snapshot.stage_coach_recruits):
        hdef = gamedata.heroes.get(hero.hero_class)
        unlocked = set(hero.unlocked_combat_skills) | set(hero.selected_combat_skills)
        if hdef is None or not unlocked:
            continue
        for sid in hdef.combat_skills:
            if sid not in unlocked and (aid := f"unlock_skill:{hero.guid}:{sid}") not in pinned:
                extra_bans.add(aid)
    return step1_c.model_copy(update={"ban_actions": sorted(extra_bans)})


def top_route_warnings(b: RouteCandidateBundle, tier: str, gd: GameData) -> list[WarningItem]:
    return build_top_route_warnings(b.selected_heroes, b.boss_checks, b.level_cliff_warning, tier, gd)


def bundle_to_rec(
    rank_idx: int, b: RouteCandidateBundle, role: str, gd: GameData, *, tier: str = "steady"
) -> QuestRecommendation:
    q, provs, pm = b.quest, b.provisions, b.physics_metrics
    dz = q.dungeon_name_zh or gd.tr(f"dungeon_name_{q.dungeon}", q.dungeon)
    eff_tier = "fallback" if tier == "fallback" else ("budget" if tier == "budget" and "budget" in b.tier_deltas else "steady")
    eff_risk = b.risk_level
    if eff_tier != "steady" and (delta := b.tier_deltas.get(eff_tier)) is not None:
        pm = apply_tier_delta_to_metrics(pm, delta)
        eff_risk = (
            "high"
            if (b.has_afflicted or (b.is_boss and not b.boss_checks_passed))
            else derive_risk_level_from_metrics(pm)
        )
    cu = sum(1 for m in b.party if m.is_recruit_from_coach)
    cn = f"（含现招 {cu} 名马车新人替补）" if cu else ""
    tier_note = "（已按资金切换精简补给）" if eff_tier == "budget" else ("（零补给高危探荒）" if eff_tier == "fallback" else "")
    return QuestRecommendation(
        rank=rank_idx, strategy_role=role, strategy_label_zh=STRATEGY_LABELS_ZH.get(role, b.strategy_label_zh),
        quest_index=q.index, quest_id=q.id, dungeon=q.dungeon, dungeon_name_zh=dz, difficulty=q.difficulty,
        length=q.length, quest_type=q.quest_type, risk_level=eff_risk,
        summary=f"{dz}{_LENGTH_ZH.get(q.length, f'长度{q.length}')}，奖励 {b.reward_detail}{cn}{tier_note}，风险等级：{_RISK_ZH[eff_risk]}",
        recommended_provision_tier=eff_tier, physics_metrics=pm, party=b.party, provisions=provs,
        boss_checks=b.boss_checks, unquantified_notes=b.unquantified_notes,
    )
