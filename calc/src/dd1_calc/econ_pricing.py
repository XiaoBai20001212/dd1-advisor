"""Official DD1 economic pricing, 9 town-event modifiers, upgrade ladders, and labels."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from dd1_calc.facility_rules import (
    RELIEF_ACTIVITY_BUILDING,
    RELIEF_BRANCHES,
    all_facility_slot_capacities as all_facility_slot_capacities,
    branch_allows_hero,
    facility_staffed_counts as facility_staffed_counts,
    find_activity_data,
    lookup_activity_cost,
    relief_activity_name_zh,
    req_code_level,
    resolve_upgrade_entry,
    sanitarium_disease_cost,
    sanitarium_quirk_cost,
)
from dd1_calc.gamedata import GameData, roster_size_tiers
from dd1_calc.models import HeroSnapshot, NomadTrinket, SaveSnapshot, ScenarioConstraints

# Unified single-source room names aligned with Rust display_labels.rs & WAVE2_DESIGN.md §2.5.
TOWN_ACTIVITY_ZH_DEFAULT = {
    "meditation": "回廊", "prayer": "布道厅", "flagellation": "忏悔室",
    "bar": "吧台", "gambling": "赌场", "brothel": "妓院",
    "treatment": "治疗室", "disease_treatment": "病房",
}
DISCOUNT_TREE_SUFFIX_ZH = {
    "blacksmith.cost": "锻造折扣", "guild.cost": "技能折扣",
    "sanitarium.cost": "特质折扣", "sanitarium.disease_quirk_cost": "治病折扣",
    "nomad_wagon.cost": "饰品折扣", "camping_trainer.cost": "扎营折扣",
}
_DISCOUNT_UPGRADE_KEYS = {
    "blacksmith": ("equipment_cost_discount_upgrades", False),
    "guild": ("combat_skill_cost_discount_upgrades", False),
    "camping_trainer": ("camping_skill_cost_discount_upgrades", False),
    "nomad_wagon": ("trinket_cost_discount_upgrades", True),
}


@dataclass(frozen=True)
class TownEventModifiers:
    """All 9 economic town-event modifier categories parsed directly from gamedata.town_events."""

    free_activities: frozenset[str] = frozenset()
    free_upgrade_tags: dict[str, int] = field(default_factory=dict)
    trinket_discount: float = 0.0
    provision_cost_delta: dict[str, float] = field(default_factory=dict)
    provision_amount_delta: dict[str, float] = field(default_factory=dict)
    locked_activities: frozenset[str] = frozenset()
    activity_cost_delta: dict[str, float] = field(default_factory=dict)
    in_activity_stress_mult: dict[str, float] = field(default_factory=dict)
    idle_stress_heal_mult: float = 1.0
    dungeon_xp_bonus: dict[str, float] = field(default_factory=dict)
    dungeon_dmg_bonus: dict[str, float] = field(default_factory=dict)
    ignore_quest_level_cap: bool = False


def town_activity_name_zh(activity_id: str, gamedata: GameData | None = None) -> str:
    """Return single-source room label (回廊/布道厅/忏悔室/吧台/赌场/妓院/治疗室/病房)."""
    key = activity_id.strip().lower()
    if key in RELIEF_ACTIVITY_BUILDING:
        return relief_activity_name_zh(RELIEF_ACTIVITY_BUILDING[key], key, gamedata)
    fb = TOWN_ACTIVITY_ZH_DEFAULT.get(key, activity_id)
    return gamedata.tr(f"town_activity_name_{key}", fb) if gamedata else fb


def upgrade_tree_name_zh(tree_id: str, gamedata: GameData | None = None) -> str:
    """Return official Simplified Chinese upgrade-tree name with Rust-aligned discount suffix."""
    key = tree_id.strip().lower()
    base = gamedata.tr(f"upgrade_tree_name_{key}", key) if gamedata else key
    hint = DISCOUNT_TREE_SUFFIX_ZH.get(key)
    return f"{base}（{hint}）" if hint and "（" not in base else base


def _apply_event_buff(
    et: str, bid: str, gamedata: GameData, in_act: dict[str, float],
    xp: dict[str, float], dmg: dict[str, float], idle_mult: float,
) -> float:
    bdef = gamedata.buffs.get(bid)
    if bdef is None:
        return idle_mult
    if et == "idle_buff" and bdef.stat_type == "stress_heal_received_percent":
        return max(0.1, idle_mult + bdef.amount)
    if et == "in_activity_buff" and bdef.rule_string:
        in_act[bdef.rule_string] = max(0.1, in_act.get(bdef.rule_string, 1.0) + bdef.amount)
    elif et == "embark_party_buff" and bdef.rule_string:
        if bdef.stat_type == "resolve_xp_bonus_percent":
            xp[bdef.rule_string] = xp.get(bdef.rule_string, 0.0) + bdef.amount
        elif bdef.stat_type == "combat_stat_multiply" and bdef.stat_sub_type == "damage_low":
            dmg[bdef.rule_string] = dmg.get(bdef.rule_string, 0.0) + bdef.amount
    return idle_mult


def extract_town_event_modifiers(snapshot: SaveSnapshot, gamedata: GameData) -> TownEventModifiers:
    """Parse all 9 economic town-event types + active_free_upgrade_tags from gamedata."""
    free_a: set[str] = set()
    lock_a: set[str] = set()
    act_c: dict[str, float] = {}
    prov_c: dict[str, float] = {}
    prov_a: dict[str, float] = {}
    in_act: dict[str, float] = {}
    xp_b: dict[str, float] = {}
    dmg_b: dict[str, float] = {}
    idle_m, trk_d, no_cap = 1.0, 0.0, False
    ev_def = gamedata.town_events.get(snapshot.town_event.id) if snapshot.town_event else None
    for entry in (ev_def.data if ev_def else []):
        if not isinstance(entry, dict):
            continue
        et = str(entry.get("type", "")).strip()
        sv = str(entry.get("string_data", "")).strip()
        nv = float(entry.get("number_data", 0.0) or 0.0)
        if et == "free_activity" and sv:
            free_a.add(sv)
        elif et == "activity_lock" and sv:
            lock_a.add(sv)
        elif et == "activity_cost_change" and sv:
            act_c[sv] = act_c.get(sv, 0.0) + nv
        elif et == "upgrade_tag_discount" and sv == "trinket":
            trk_d = max(trk_d, nv)
        elif et == "provision_item_type_cost_change" and sv:
            prov_c[sv] = prov_c.get(sv, 0.0) + nv
        elif et == "provision_item_type_amount_change" and sv:
            prov_a[sv] = prov_a.get(sv, 0.0) + nv
        elif et == "remove_quest_hero_level_restriction":
            no_cap = True
        elif et in ("in_activity_buff", "idle_buff", "embark_party_buff") and sv:
            idle_m = _apply_event_buff(et, sv, gamedata, in_act, xp_b, dmg_b, idle_m)
    tags = dict(Counter(t.strip().lower() for t in snapshot.active_free_upgrade_tags if t.strip()))
    return TownEventModifiers(
        frozenset(free_a), tags, trk_d, prov_c, prov_a, frozenset(lock_a),
        act_c, in_act, idle_m, xp_b, dmg_b, no_cap,
    )


def building_tree_level(snapshot: SaveSnapshot, building_id: str, tree: str) -> int:
    return next((max(0, int(b.upgrades.get(tree, 0))) for b in snapshot.buildings if b.id == building_id), 0)


def _building_discount_ratio(building_id: str, discount_lv: int, gamedata: GameData) -> float:
    bdef = gamedata.buildings.get(building_id)
    raw = bdef.raw_data if bdef and isinstance(bdef.raw_data, dict) else {}
    key, in_store = _DISCOUNT_UPGRADE_KEYS.get(building_id, ("", False))
    box = raw.get("stores", [{}])[0].get("data", {}) if in_store and raw.get("stores") else raw
    entries = box.get(key, []) if isinstance(box, dict) else []
    if entries and discount_lv > 0:
        tot = sum(float(e.get("discount_percent", 0.0)) for e in entries[: min(discount_lv, len(entries))])
        return min(0.95, tot)
    return min(0.50, max(0, discount_lv) * 0.10)


def hero_gear_upgrade_cost(
    hero_class: str, slot: str, target_rank: int, snapshot: SaveSnapshot, gamedata: GameData,
    discount_lv_override: int | None = None,
) -> int:
    """Exact weapon/armour price: 4 tiers ('0'-'3') -> target_rank 1-4 via tiers[target_rank - 1]."""
    tree = gamedata.effective_hero_upgrade(f"{hero_class}.{slot}", snapshot.game_mode)
    if tree is None or target_rank < 1 or target_rank > len(tree.tiers):
        raise ValueError(f"非法装备升级档位：{hero_class}.{slot} -> rank {target_rank}")
    base_gold = int(tree.tiers[target_rank - 1].costs.get("gold", 0))
    dlv = building_tree_level(snapshot, "blacksmith", "cost") if discount_lv_override is None else discount_lv_override
    return int(round(base_gold * (1.0 - _building_discount_ratio("blacksmith", dlv, gamedata))))


def hero_skill_upgrade_cost(
    hero_class: str, skill_id: str, target_lv: int, snapshot: SaveSnapshot, gamedata: GameData,
    discount_lv_override: int | None = None,
) -> int:
    """Exact combat skill price: 5 tiers ('0'=unlock lv0, '1'-'4'=lv1-4) via tiers[target_lv]."""
    tree = gamedata.effective_hero_upgrade(f"{hero_class}.{skill_id}", snapshot.game_mode)
    if tree is None or target_lv < 0 or target_lv >= len(tree.tiers):
        raise ValueError(f"非法技能升级档位：{hero_class}.{skill_id} -> lv {target_lv}")
    base_gold = int(tree.tiers[target_lv].costs.get("gold", 0))
    dlv = building_tree_level(snapshot, "guild", "cost") if discount_lv_override is None else discount_lv_override
    return int(round(base_gold * (1.0 - _building_discount_ratio("guild", dlv, gamedata))))


def camping_skill_unlock_cost(
    skill_id: str, snapshot: SaveSnapshot, gamedata: GameData, discount_lv_override: int | None = None
) -> int:
    base_gold = int(gamedata.camping_skills[skill_id].unlock_gold_cost) if skill_id in gamedata.camping_skills else 1750
    dlv = building_tree_level(snapshot, "camping_trainer", "cost") if discount_lv_override is None else discount_lv_override
    return int(round(base_gold * (1.0 - _building_discount_ratio("camping_trainer", dlv, gamedata))))


def hero_can_upgrade_rank(resolve_level: int, target_rank: int, t: int, expect_level_up: bool = False) -> bool:
    eff_lv = min(6, resolve_level + (1 if (t >= 1 and expect_level_up) else 0))
    return 1 <= target_rank <= min(eff_lv, 4)


def nomad_trinket_buy_price(nt: NomadTrinket) -> int:
    """Read NomadTrinket.price verbatim without double-discounting (Rust already applied discounts)."""
    return max(0, int(nt.price))


def sanitarium_lock_positive_cost(
    resolve_level: int, snapshot: SaveSnapshot, gamedata: GameData, level_override: int | None = None
) -> int:
    bmap = {b.id: b for b in snapshot.buildings}
    base = lookup_activity_cost(
        "sanitarium", "treatment", "positive_quirk_cost_upgrades", "cost",
        bmap, gamedata, snapshot.game_mode, 7500, level_override,
    )
    return int(round(base * gamedata.activity_cost_multiplier(resolve_level, snapshot.game_mode)))


def sanitarium_disease_cure_all_chance(snapshot: SaveSnapshot, gamedata: GameData) -> float:
    ups = (find_activity_data("sanitarium", "disease_treatment", gamedata) or {}).get(
        "disease_quirk_cure_all_chance_upgrades"
    )
    if isinstance(ups, list):
        entry = resolve_upgrade_entry(
            ups, "sanitarium", "disease_quirk_cost",
            {b.id: b for b in snapshot.buildings}, gamedata, snapshot.game_mode,
        )
        if entry and "chance" in entry:
            return float(entry["chance"])
    return 0.33


def effective_activity_cost(base_cost: int, activity_id: str, t: int, events: TownEventModifiers) -> int:
    if t != 0:
        return base_cost
    if activity_id in events.free_activities:
        return 0
    return max(0, int(round(base_cost * max(0.0, 1.0 + events.activity_cost_delta.get(activity_id, 0.0)))))


def event_legal_relief_options(
    hero: HeroSnapshot, snapshot: SaveSnapshot, gamedata: GameData,
    events: TownEventModifiers, t: int = 0,
) -> list[tuple[str, str, int]]:
    bmap, qids = {b.id: b for b in snapshot.buildings}, {q.id for q in hero.quirks}
    mult = gamedata.activity_cost_multiplier(hero.resolve_level, snapshot.game_mode)
    out: list[tuple[str, str, int]] = []
    for bid, acts in RELIEF_BRANCHES.items():
        if building_unlock_week(bid, snapshot, gamedata) > t:
            continue
        for aid in acts:
            if (t == 0 and aid in events.locked_activities) or not branch_allows_hero(bid, aid, qids, gamedata):
                continue
            base = lookup_activity_cost(bid, aid, "cost_upgrades", aid, bmap, gamedata, snapshot.game_mode, 1000)
            out.append((bid, aid, effective_activity_cost(int(round(base * mult)), aid, t, events)))
    return sorted(out, key=lambda row: (row[2], row[0], row[1]))


def discount_step_gold_for_action(
    kind: str, snapshot: SaveSnapshot, gamedata: GameData, *, hero_class: str = "", target_rank: int = 1,
    skill_id: str = "", resolve_levels_by_t: dict[int, int] | None = None, is_locked: bool = False,
    events: TownEventModifiers | None = None,
) -> dict[int, int]:
    """Compute per-week gold saved per +1 discount-tree tier (captures Lv2->Lv3 multiplier jumps)."""
    ev, lv_map = events or TownEventModifiers(), resolve_levels_by_t or {0: 0, 1: 0, 2: 0}

    def price_at(t: int, rlv: int, delta: int) -> int:
        if kind in ("upgrade_weapon", "upgrade_armour"):
            blv = building_tree_level(snapshot, "blacksmith", "cost")
            return hero_gear_upgrade_cost(hero_class, kind.split("_")[1], target_rank, snapshot, gamedata, blv + delta)
        if kind in ("unlock_skill", "upgrade_skill"):
            blv = building_tree_level(snapshot, "guild", "cost")
            return hero_skill_upgrade_cost(hero_class, skill_id, target_rank, snapshot, gamedata, blv + delta)
        if kind == "sanitarium_quirk":
            blv = building_tree_level(snapshot, "sanitarium", "cost")
            return effective_activity_cost(sanitarium_quirk_cost(rlv, is_locked, snapshot, gamedata, blv + delta), "treatment", t, ev)
        if kind == "lock_quirk":
            blv = building_tree_level(snapshot, "sanitarium", "cost")
            return effective_activity_cost(sanitarium_lock_positive_cost(rlv, snapshot, gamedata, blv + delta), "treatment", t, ev)
        if kind == "sanitarium_disease":
            blv = building_tree_level(snapshot, "sanitarium", "disease_quirk_cost")
            return effective_activity_cost(sanitarium_disease_cost(rlv, snapshot, gamedata, blv + delta), "disease_treatment", t, ev)
        return 0

    return {t: max(0, price_at(t, rlv, 0) - price_at(t, rlv, 1)) for t, rlv in lv_map.items()}


def compute_liquidity_floor(gamedata: GameData, constraints: ScenarioConstraints | None = None) -> int:
    if constraints is not None and constraints.gold_reserve_floor is not None:
        return max(0, int(constraints.gold_reserve_floor))
    mins, sup = gamedata.provisions.minimum_food_by_length, gamedata.supplies
    min_food = int(mins[1]) if len(mins) > 1 else 8
    food_p = int(sup["provision"].purchase_gold_value) if "provision" in sup else 75
    torch_p = int(sup["torch"].purchase_gold_value) if "torch" in sup else 75
    shovel_p = int(sup["shovel"].purchase_gold_value) if "shovel" in sup else 250
    return min_food * food_p + 4 * torch_p + shovel_p


def building_unlock_week(building_id: str, snapshot: SaveSnapshot, gamedata: GameData) -> int:
    if any(b.id == building_id and b.unlocked for b in snapshot.buildings):
        return 0
    bdef = gamedata.buildings.get(building_id)
    if bdef is None or max(snapshot.dungeon_levels.values(), default=0) < bdef.required_highest_dungeon_level:
        return 99
    rem_q = max(0, bdef.required_quests_finished - snapshot.total_quests_finished)
    return rem_q if rem_q <= 2 else 99


def _store_upgrade_amount(
    bldg: str, tree: str, key: str, snapshot: SaveSnapshot, gamedata: GameData, default: int
) -> int:
    bdef = gamedata.buildings.get(bldg)
    raw = bdef.raw_data if bdef and isinstance(bdef.raw_data, dict) else {}
    entries = raw.get("stores", [{}])[0].get("data", {}).get(key, []) if raw.get("stores") else []
    entry = resolve_upgrade_entry(entries, bldg, tree, {b.id: b for b in snapshot.buildings}, gamedata, snapshot.game_mode)
    return max(default, int(entry["amount"])) if entry and "amount" in entry else default


def stage_coach_recruit_slots(snapshot: SaveSnapshot, gamedata: GameData) -> int:
    return _store_upgrade_amount("stage_coach", "numrecruits", "number_of_recruits_upgrades", snapshot, gamedata, 2)


def nomad_wagon_slots(snapshot: SaveSnapshot, gamedata: GameData) -> int:
    return _store_upgrade_amount("nomad_wagon", "numitems", "number_of_trinkets_upgrades", snapshot, gamedata, 2)


def roster_capacity(snapshot: SaveSnapshot, gamedata: GameData) -> int:
    tiers = roster_size_tiers(snapshot.game_mode, gamedata)
    return int(tiers[min(building_tree_level(snapshot, "stage_coach", "rostersize"), len(tiers) - 1)])


def roster_cap_delta_for_tier(tier_idx: int, snapshot: SaveSnapshot, gamedata: GameData) -> int:
    tiers = roster_size_tiers(snapshot.game_mode, gamedata)
    return max(0, int(tiers[tier_idx] - tiers[tier_idx - 1])) if 1 <= tier_idx < len(tiers) else 0


def facility_slot_deltas_for_upgrade(tree_id: str, tier_code: str, gamedata: GameData) -> dict[str, int]:
    bldg, code, deltas = tree_id.partition(".")[0], tier_code.strip().lower(), {}
    bdef = gamedata.buildings.get(bldg)
    raw = bdef.raw_data if bdef and isinstance(bdef.raw_data, dict) else {}
    for act in raw.get("activities", []):
        if not isinstance(act, dict) or not isinstance(act.get("data"), dict):
            continue
        prev = 1
        for upg in act["data"].get("slot_upgrades", []):
            slots = int(upg.get("number_of_slots", prev))
            req_c = str(upg.get("upgrade_requirement_code") or "").strip().lower()
            if req_c == code and str(upg.get("upgrade_tree_id") or tree_id) == tree_id and slots > prev:
                deltas[f"{bldg}:{act['id']}"] = slots - prev
            prev = max(prev, slots)
    return deltas


def unmet_building_prerequisites(
    tree_id: str, tier_code: str, snapshot: SaveSnapshot, gamedata: GameData
) -> tuple[str, ...]:
    utree = gamedata.effective_building_upgrade(tree_id, snapshot.game_mode)
    target = tier_code.strip().lower()
    tier = next((t for t in utree.tiers if t.code.strip().lower() == target), None) if utree else None
    if tier is None:
        return ()
    return tuple(
        f"building_upgrade:{p.tree_id}:{p.requirement_code}"
        for p in tier.prerequisites
        if building_tree_level(snapshot, *p.tree_id.partition(".")[::2])
        < req_code_level(p.requirement_code, p.tree_id, gamedata, snapshot.game_mode)
    )
