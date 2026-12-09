"""Helper valuations: cached role sets, loot/darkness tables, trinkets, buildings, and dual-cone pricing."""

from __future__ import annotations

import statistics
from typing import Any

from dd1_calc import econ_models as em, econ_pricing as ep
from dd1_calc.gamedata import NGP_MODE_ALIASES, GameData
from dd1_calc.models import HeroSnapshot, QuestSnapshot, SaveSnapshot, WarningItem
from dd1_calc.quest_geometry import geometry_for_length
from dd1_calc.scoring import score_trinket

_COMMON_TRINKET_RARITIES: frozenset[str] = frozenset({"very_common", "common", "uncommon"})
_BLDG_EV_SPEC: dict[str, tuple[float, float, bool]] = {
    "stage_coach.numrecruits": (1400.0, 340.0, False),
    "stage_coach.rostersize": (1100.0, 260.0, False),
    "stage_coach.upgraded_recruits": (550.0, 220.0, False),
    "blacksmith.cost": (420.0, 390.0, True),
    "guild.cost": (420.0, 370.0, True),
    "blacksmith.weapon": (420.0, 210.0, False),
    "blacksmith.armour": (420.0, 210.0, False),
    "guild.skill_levels": (400.0, 200.0, False),
    "sanitarium.cost": (320.0, 260.0, True),
    "sanitarium.disease_quirk_cost": (200.0, 150.0, True),
    "sanitarium.slots": (380.0, 210.0, False),
    "camping_trainer.cost": (120.0, 110.0, True),
    "nomad_wagon.numitems": (110.0, 75.0, False),
    "nomad_wagon.cost": (80.0, 60.0, True),
}


def _derive_role_class_frozensets(gamedata: GameData) -> dict[str, frozenset[str]]:
    def _compute() -> dict[str, frozenset[str]]:
        healers, guards, back_stuns = set(), set(), set()
        for cls, hdef in gamedata.heroes.items():
            for levels in hdef.combat_skills.values():
                if not levels:
                    continue
                sk, spec = levels[0], levels[0].target_spec or ""
                if "@" in spec and ((sk.heal_min or 0) + (sk.heal_max or 0)) / 2.0 >= 4.0:
                    healers.add(cls)
                for eid in sk.effects:
                    eff = gamedata.effects.get(eid)
                    if eff and eff.guard and not eff.swap_source_and_target:
                        guards.add(cls)
                    if eff and eff.stun and "@" not in spec and ("3" in spec or "4" in spec):
                        back_stuns.add(cls)
        return {"main_healer": frozenset(healers), "pure_guard": frozenset(guards), "back_stun": frozenset(back_stuns)}

    return gamedata.cached(("econ_role_class_sets",), _compute)


def derive_role_class_sets(gamedata: GameData) -> dict[str, set[str]]:
    """Data-driven identification of main_healer, pure_guard, and back_stun classes (fresh copy)."""
    return {role: set(classes) for role, classes in _derive_role_class_frozensets(gamedata).items()}


def _nomad_store(gamedata: GameData) -> dict[str, Any]:
    bdef = gamedata.buildings.get("nomad_wagon")
    raw = bdef.raw_data if bdef and isinstance(bdef.raw_data, dict) else {}
    return raw.get("stores", [{}])[0].get("data", {}) if raw.get("stores") else {}


def trinket_sell_salvage(trinket_id: str, gamedata: GameData) -> float:
    tdef = gamedata.trinkets.get(trinket_id)
    if tdef is None:
        return 0.0
    sells = _nomad_store(gamedata).get("trinket_sell_value_discount_upgrades", [])
    disc = float(sells[0].get("discount_percent", 0.85)) if sells else 0.85
    return round(tdef.price * max(0.0, 1.0 - disc), 2)


def nomad_option_value(
    trinket_id: str, delta_v_wk: float, price: int, wagon_slots: int, w_life: float, gamedata: GameData
) -> float:
    if delta_v_wk <= 0.0 or trinket_id not in gamedata.trinkets:
        return 0.0
    rarity = gamedata.trinkets[trinket_id].rarity
    table = _nomad_store(gamedata).get("rarity_generation_table", [])
    weights = {str(x["rarity"]): float(x["chance"]) for x in table if "rarity" in x}
    tot_w = sum(weights.values())
    p_r = weights.get(rarity, 0.0) / tot_w if tot_w > 0 else 0.0
    if p_r <= 0.0:
        return 0.0
    m_r = sum(1 for t in gamedata.trinkets.values() if t.rarity == rarity and t.rarity != "kickstarter")
    return min(0.35 * delta_v_wk * min(w_life, m_r / max(1e-6, wagon_slots * p_r)), 0.25 * float(price))


def evaluate_trinket_marginal_wk(
    trinket_id: str, owned_counts: dict[str, int], gamedata: GameData
) -> tuple[float, float, bool]:
    """Evaluate weekly marginal trinket value over free quest-reward replacement baseline."""
    tdef = gamedata.trinkets.get(trinket_id)
    if tdef is None:
        return (0.0, 0.0, False)
    owned = owned_counts.get(trinket_id, 0)
    if (tdef.limit > 0 and owned >= tdef.limit) or owned >= 2:
        return (0.0, 0.0, True)
    req_cls = tdef.hero_class_requirements[0] if len(tdef.hero_class_requirements) == 1 else ""
    pts, _ = score_trinket(trinket_id, gamedata, hero_class=req_cls, torch_level=85.0, difficulty=3)
    tot_owned = sum(int(v) for v in owned_counts.values())
    baseline = (8.5 if tot_owned < 6 else 10.5) if owned == 1 else (5.5 if tot_owned < 4 else (6.5 if tot_owned < 8 else 7.5))
    reuse = 0.58 if req_cls else 1.0
    rarity_mult = 0.65 if tdef.rarity.lower() in _COMMON_TRINKET_RARITIES else 1.0
    net = max(0.0, (pts - baseline) * 235.0 * reuse * rarity_mult)
    return (round(net * 0.80, 1), round(net * 0.20, 1), False)


def _loot_table_index(gamedata: GameData) -> dict[tuple[str, int, str], Any]:
    def _compute() -> dict[tuple[str, int, str], Any]:
        by_k: dict[tuple[str, int, str], Any] = {}
        for lt in gamedata.loot_tables:
            by_k.setdefault((lt.id, lt.difficulty, lt.dungeon), lt)
        return by_k

    return gamedata.cached(("econ_loot_table_index",), _compute)


def estimate_loot_table_gold(
    table_id: str, difficulty: int, dungeon: str, gamedata: GameData,
    memo: dict[tuple[str, int, str], float] | None = None, depth: int = 0,
) -> float:
    if depth > 6 or not table_id or not gamedata.loot_tables:
        return 0.0
    cache, key = (memo if memo is not None else {}), (table_id, difficulty, dungeon)
    if key in cache:
        return cache[key]
    by_k = _loot_table_index(gamedata)
    lt = (
        by_k.get(key) or by_k.get((table_id, difficulty, "")) or by_k.get((table_id, 0, ""))
        or next((t for t in gamedata.loot_tables if t.id == table_id), None)
    )
    tot_w = sum(e.chances for e in lt.entries if e.chances > 0) if lt else 0.0
    ev_v = 0.0
    for entry in (lt.entries if lt and tot_w > 0 else []):
        prob, data = entry.chances / tot_w, entry.data
        if prob <= 0:
            continue
        if entry.entry_type == "item":
            iid, amt = str(data.get("id", "")), int(data.get("amount", 1))
            if data.get("type") == "gold":
                ev_v += prob * amt
            elif iid in gamedata.supplies:
                sup = gamedata.supplies[iid]
                ev_v += prob * amt * max(sup.sell_gold_value, int(sup.purchase_gold_value * 0.5))
        elif entry.entry_type == "table":
            ev_v += prob * estimate_loot_table_gold(str(data.get("table", "")), difficulty, dungeon, gamedata, cache, depth + 1)
    cache[key] = ev_v
    return ev_v


def darkness_bonus_draws(gamedata: GameData, category: str, torch_level: float) -> float:
    """Mutually-exclusive single-tier darkness bonus lookup (largest b.darkness <= torch_level)."""
    matched = [b for b in gamedata.darkness_bonuses.get(category, []) if float(b.darkness) <= float(torch_level)]
    if not matched:
        return 0.0
    tier = max(matched, key=lambda b: float(b.darkness))
    return float(tier.chance) * float(len(tier.codes))


def antiquarian_bonus_per_interaction(gamedata: GameData) -> float:
    val = estimate_loot_table_gold("ANTIQ", 0, "", gamedata)
    return val if val > 0 else 625.0


def estimate_route_raw_inflow(
    quest: QuestSnapshot, party: list[HeroSnapshot], torch_level: float, p_retreat: float, gamedata: GameData,
    *, expected_deaths: float = 0.0,
) -> float:
    geom, memo = geometry_for_length(quest.length), {}
    dark_m = 1.0 + next((
        float(b.modifiers.get("loot_increase_gold", 0.0)) / 100.0
        for b in gamedata.rules.torch_brackets if b.min_torch <= torch_level <= b.max_torch
    ), 0.0)
    b_draws = darkness_bonus_draws(gamedata, "battle", torch_level)
    c_draws = darkness_bonus_draws(gamedata, "chest", torch_level)
    loot_a = estimate_loot_table_gold("A", quest.difficulty, quest.dungeon, gamedata, memo)
    loot_b = estimate_loot_table_gold("B", quest.difficulty, quest.dungeon, gamedata, memo)
    loot_g = estimate_loot_table_gold("G", quest.difficulty, quest.dungeon, gamedata, memo)
    e_bat = loot_a * dark_m + b_draws * loot_b * 0.35
    e_cur = loot_g * 0.65 * dark_m + c_draws * loot_a * 0.15
    n_antiq = sum(1 for h in party if h.hero_class in gamedata.heroes and gamedata.heroes[h.hero_class].extra_battle_loot)
    a_stack = max((gamedata.heroes[h.hero_class].extra_stack_limit or 0 for h in party if h.hero_class in gamedata.heroes), default=0)
    gold_stack = gamedata.supplies["gold"].base_stack_limit if "gold" in gamedata.supplies else 1750
    bag_cap = 9.0 * (gold_stack + a_stack * n_antiq)
    klepto_n = sum(1 for h in party if any(gamedata.quirks.get(q.id) and gamedata.quirks[q.id].keep_loot for q in h.quirks))
    antiq_ev = n_antiq * (geom.battles + geom.curios) * antiquarian_bonus_per_interaction(gamedata)
    loot = (1.0 - min(0.35, 0.15 * klepto_n)) * (geom.battles * e_bat + geom.curios * e_cur + antiq_ev)
    surv_frac = max(0.0, 1.0 - float(expected_deaths) / max(1, len(party)))
    loot_keep = max(0.0, (1.0 - 0.65 * float(p_retreat)) * min(1.0, surv_frac / 0.25))
    return max(0.0, (1.0 - p_retreat) * quest.rewards.gold + min(bag_cap, loot) * loot_keep - klepto_n * geom.curios * 95.0 * loot_keep)


def compute_campaign_deadline_state(
    snapshot: SaveSnapshot, gamedata: GameData
) -> tuple[float, int | None, float, list[WarningItem]]:
    """Read Stygian/Bloodmoon limits strictly from mode_overrides.rules_patch."""
    mode_key = snapshot.game_mode.lower().strip()
    if mode_key not in NGP_MODE_ALIASES:
        return (999.0, None, 1.0, [])
    override = gamedata.mode_override(mode_key)
    patch = override.rules_patch if override else {}
    wk_lim = int(patch.get("new_game_plus_week_limit") or patch.get("week_limit") or 0)
    death_lim = int(patch.get("new_game_plus_hero_death_limit") or patch.get("death_limit") or 0)
    w_rem, warns, deaths_rem, kappa = (float(max(1, wk_lim - snapshot.week)) if wk_lim > 0 else 999.0), [], None, 1.0
    if wk_lim > 0 and (lw := max(0, wk_lim - snapshot.week)) <= 12:
        warns.append(WarningItem(
            severity="danger" if lw <= 6 else "warn", code="DEADLINE_RISK",
            message=f"限期模式周数预警：当前第 {snapshot.week}/{wk_lim} 周（仅余 {lw} 周），请紧凑安排推进节奏。",
        ))
    if death_lim > 0:
        dead = sum(1 for h in snapshot.roster if h.status.lower() == "dead")
        deaths_rem = max(0, death_lim - dead)
        if deaths_rem <= 4:
            kappa = 1.0 + 2.0 / max(1, deaths_rem)
            warns.append(WarningItem(
                severity="danger" if deaths_rem <= 3 else "warn", code="DEADLINE_RISK",
                message=f"限期模式阵亡配额预警：已阵亡 {dead}/{death_lim} 人（仅余 {deaths_rem} 额），严禁冒险送死。",
            ))
    return (w_rem, deaths_rem, kappa, warns)


def estimate_level_cliff(
    quest: QuestSnapshot, party: list[HeroSnapshot], snapshot: SaveSnapshot,
    gamedata: GameData, events: ep.TownEventModifiers | None = None,
) -> tuple[float, WarningItem | None]:
    if snapshot.game_mode.lower().strip() == "radiant" or quest.resolve_xp <= 0:
        return (0.0, None)
    ev_m = events or ep.extract_town_event_modifiers(snapshot, gamedata)
    eff_xp = int(round(quest.resolve_xp * (1.0 + ev_m.dungeon_xp_bonus.get(quest.dungeon, 0.0))))
    lv3_xp = (gamedata.progression.resolve_level_thresholds or [0, 2, 8, 14, 24, 36, 48])[3]
    low_lv = sum(1 for h in snapshot.roster if h.is_living() and h.resolve_level <= 2)
    crossing = (
        [h.name for h in party if h.resolve_level == 2 and (h.resolve_xp + eff_xp >= lv3_xp or 0 < h.xp_to_next <= eff_xp)]
        if low_lv <= 5 else []
    )
    if not crossing:
        return (0.0, None)
    msg = f"越级悬崖预警：本局完成后 {'、'.join(crossing)} 将升至 3 级（不再能进学徒本），当前 2 级及以下人手仅 {low_lv} 人。"
    return (550.0 * len(crossing), WarningItem(severity="warn", code="LEVEL_CLIFF_RISK", message=msg))


def evaluate_building_upgrade_ev(
    tree_id: str, tier_idx: int, snapshot: SaveSnapshot, w_life: float = 12.0, gamedata: GameData | None = None
) -> tuple[float, float]:
    ev0, evw, is_disc = _BLDG_EV_SPEC.get(tree_id, (100.0, 45.0, False))
    if tree_id == "stage_coach.rostersize":
        living = sum(1 for h in snapshot.roster if h.is_living())
        cap = ep.roster_capacity(snapshot, gamedata) if gamedata is not None else 9
        if living >= max(1, cap - 2):
            evw = 340.0
    decay = 0.80 ** max(0, tier_idx - 1)
    if is_disc:
        evw *= max(0.0, w_life - 3.0) / max(1.0, w_life)
    return (round(ev0 * decay, 1), round(evw * decay, 1))


def compute_endogenous_terminal_heirloom_values(
    unbuilt: list[em.UnbuiltUpgradeSummary], heirloom_exchanges: list[Any], resource_keys: list[str]
) -> dict[str, float]:
    """Bellman-Ford arbitrage-free dual-cone terminal heirloom prices (0 when all buildings maxed)."""
    v, all_r, by_h = {r: 0.0 for r in resource_keys}, [], {r: [] for r in resource_keys}
    for u in unbuilt:
        ceq = sum(amt * em.CREST_REF_W.get(h, 1.0) for h, amt in u.cost_resources.items() if amt > 0)
        if ceq > 0 and u.gross_value > 0:
            r_u = u.gross_value / ceq
            all_r.append(r_u)
            for h, amt in u.cost_resources.items():
                if amt > 0 and h in by_h:
                    by_h[h].append(r_u)
    if not all_r:
        return v
    s_all = sorted(all_r, reverse=True)
    cap = 0.40 * statistics.median(s_all[: max(1, (len(s_all) + 1) // 2)])
    for h in resource_keys:
        if by_h[h]:
            sh = sorted(by_h[h], reverse=True)
            v[h] = min(0.40 * statistics.median(sh[: max(1, (len(sh) + 1) // 2)]), cap) * em.CREST_REF_W.get(h, 1.0)
    edges = [
        e if isinstance(e, tuple) else (
            (e.from_type, e.from_amount, e.to_type, e.to_amount) if hasattr(e, "from_type")
            else (e["from_type"], e["from_amount"], e["to_type"], e["to_amount"])
        )
        for e in heirloom_exchanges
    ]
    for _ in range(len(resource_keys) + 1):
        changed = False
        for ft, fa, tt, ta in edges:
            if ft in v and tt in v and fa > 0 and (ta / fa) * v[tt] > v[ft] + 1e-9:
                v[ft], changed = (ta / fa) * v[tt], True
        if not changed:
            break
    return v


def build_building_and_nomad_actions(
    snapshot: SaveSnapshot, gd: GameData, w_life: float
) -> tuple[list[em.CandidateAction], dict[str, tuple[str, ...]]]:
    """Build CandidateActions for all 20 building upgrade trees and Nomad Wagon trinkets."""
    acts, disc = [], {}
    for tid in sorted(gd.building_upgrades):
        utree, (bldg, _, tname) = gd.effective_building_upgrade(tid, snapshot.game_mode), tid.partition(".")
        uwk = ep.building_unlock_week(bldg, snapshot, gd)
        if not utree or uwk > 2:
            continue
        cur, wks = ep.building_tree_level(snapshot, bldg, tname), tuple(range(uwk, 3))
        max_span = 2 if (uwk == 0 and bldg in ("stage_coach", "blacksmith", "guild", "sanitarium")) else 1
        for idx in range(cur, min(cur + max_span, len(utree.tiers))):
            tier, aid = utree.tiers[idx], f"building_upgrade:{tid}:{utree.tiers[idx].code}"
            e0, ew = evaluate_building_upgrade_ev(tid, idx + 1, snapshot, w_life, gd)
            pre = list(ep.unmet_building_prerequisites(tid, tier.code, snapshot, gd))
            if idx > cur and (prev_aid := f"building_upgrade:{tid}:{utree.tiers[idx - 1].code}") not in pre:
                pre.append(prev_aid)
            cap_d = ep.roster_cap_delta_for_tier(idx + 1, snapshot, gd) if tid == "stage_coach.rostersize" else 0
            acts.append(em.CandidateAction(
                action_id=aid, kind="building_upgrade", title_zh=f"升级{ep.upgrade_tree_name_zh(tid, gd)}",
                allowed_weeks=wks, cost_gold_by_t={w: 0 for w in wks}, cost_resources=dict(tier.costs),
                ev_once_by_t={w: e0 for w in wks}, ev_per_wk_by_t={w: ew for w in wks}, eff_weeks=w_life,
                free_tag="building", prerequisites=tuple(pre), roster_cap_delta=cap_d,
                facility_slot_deltas=ep.facility_slot_deltas_for_upgrade(tid, tier.code, gd),
                metadata={"building": bldg, "tree": tname, "min_level": idx + 1},
            ))
            if tid.endswith((".cost", ".disease_quirk_cost")):
                disc[tid] = disc.get(tid, ()) + (aid,)
    owned = {s.id: s.count for s in snapshot.trinket_storage}
    for h in snapshot.roster:
        if h.is_living():
            for tid in h.trinkets:
                owned[tid] = owned.get(tid, 0) + 1
    ws = ep.nomad_wagon_slots(snapshot, gd)
    for nt in snapshot.nomad_wagon_trinkets:
        price = ep.nomad_trinket_buy_price(nt)
        ew, tw, is_dup = evaluate_trinket_marginal_wk(nt.id, owned, gd)
        opt_v = nomad_option_value(nt.id, ew + tw, price, ws, w_life, gd)
        nz = nt.name_zh or gd.tr(f"str_inventory_title_trinket{nt.id}", nt.id)
        acts.append(em.CandidateAction(
            action_id=f"nomad_trinket:{nt.id}", kind="nomad_trinket", title_zh=f"购买{nz}",
            allowed_weeks=(0,), cost_gold_by_t={0: price}, ev_per_wk_by_t={0: ew}, tail_per_wk_by_t={0: tw},
            eff_weeks=w_life, rare_option_val=opt_v,
            is_notable=(not is_dup) and ((ew + tw) * w_life + opt_v >= price * 0.85),
            metadata={"trinket_id": nt.id, "trinket_name_zh": nz, "is_duplicate": is_dup, "owned_before": owned.get(nt.id, 0)},
        ))
    return acts, disc


def collect_unbuilt_upgrades(snap: SaveSnapshot, gd: GameData, w_life: float, w_remain: float) -> list[em.UnbuiltUpgradeSummary]:
    """Summarize upcoming unbuilt building tiers for endogenous terminal heirloom valuation."""
    out: list[em.UnbuiltUpgradeSummary] = []
    for tid in sorted(gd.building_upgrades):
        if not (utree := gd.effective_building_upgrade(tid, snap.game_mode)):
            continue
        bldg, _, tname = tid.partition(".")
        cur, uwk = ep.building_tree_level(snap, bldg, tname), ep.building_unlock_week(bldg, snap, gd)
        eff_w = max(0.0, min(w_life, w_remain) - float(min(2, uwk) if uwk < 99 else 2))
        for idx in range(cur, min(cur + 2, len(utree.tiers))):
            tier = utree.tiers[idx]
            if any(v > 0 for v in tier.costs.values()):
                e0, ew = evaluate_building_upgrade_ev(tid, idx + 1, snap, w_life, gd)
                out.append(em.UnbuiltUpgradeSummary(
                    upgrade_id=f"{tid}:{tier.code}", cost_resources=dict(tier.costs), gross_value=round(e0 + ew * eff_w, 1),
                ))
    return out
