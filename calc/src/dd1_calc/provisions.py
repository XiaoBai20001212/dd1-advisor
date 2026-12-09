"""Data-driven two-layer provision planner with 2-corridor hunger DP and dynamic 16-slot trim."""

from __future__ import annotations

from dataclasses import dataclass
import math

from dd1_calc.curio_cheatsheet import LootEvalContext, build_curio_cheatsheet, estimate_curio_barehand_ev, estimate_curio_interaction_ev, is_curio_in_region
from dd1_calc.gamedata import GameData
from dd1_calc.models import BossCheckItem, HeroSnapshot, ProvisionPlan, ProvisionPlanSet, QuestSnapshot, SaveSnapshot
from dd1_calc.provisions_trim import (
    MAX_BACKPACK_SLOTS as MAX_BACKPACK_SLOTS, SUPPLY_NAME_ZH as SUPPLY_NAME_ZH, ProvisionEventModifiers as ProvisionEventModifiers,
    SupplyCandidate, assemble_provision_plan, collect_free_hero_items, count_backpack_slots as count_backpack_slots, firewood_count,
    region_purge_items, reserve_provisions_gold as reserve_provisions_gold, resolve_provision_event_modifiers as resolve_provision_event_modifiers,
    stack_limit as stack_limit, store_limit, supply_name_zh as supply_name_zh, supply_price,
)
from dd1_calc.quest_geometry import geometry_for_length
from dd1_calc.skill_profiles import SkillCapability

_TORCH_LEVEL: dict[str, float] = {"radiant": 85.0, "dim": 35.0, "torchless": 0.0}
_RISK_QUANTILE: dict[str, float] = {"steady": 0.95, "balanced": 0.90, "bold": 0.80}
_RISK_TORCH_SCALE: dict[str, float] = {"steady": 1.08, "balanced": 1.00, "bold": 0.90}
_DISPLAY_ORDER: tuple[str, ...] = ("provision", "torch", "shovel", "bandage", "antivenom", "medicinal_herbs", "skeleton_key", "holy_water")
_REGION_MONSTERS: dict[str, tuple[str, ...]] = {
    "crypts": ("skeleton_common", "skeleton_militia", "skeleton_courtier", "skeleton_arbalist", "skeleton_defender", "skeleton_spear", "cultist_witch", "skeleton_captain", "cultist_brawler", "madman", "skeleton_bearer"),
    "warrens": ("swine_reaver", "swine_slasher", "swine_drummer", "swine_wretch", "swinetaur", "carrion_eater_big", "brigand_cutthroat", "cultist_witch", "swine_skiver"),
    "weald": ("fungal_bloat", "fungal_artillery", "crone", "unclean_giant", "brigand_blood", "brigand_fusilier", "rabid_dog", "ectoplasm", "virago_hateful"),
    "cove": ("fishman_harpoon", "octotank", "fishman_shaman", "jellyfish", "fishman_crabby", "bloated_corpse", "cultist_witch", "ghoul", "drowned_pirate"),
    "darkestdungeon": ("cultist_warlord", "cultist_orgiastic", "cultist_shrouded", "cultist_harpy", "errant_flesh_dog", "errant_flesh_bat", "shuffler", "templar_melee", "templar_ranged", "cyst", "cell_white", "totem_attack"),
}


@dataclass(frozen=True, slots=True)
class RegionSpecialRules:
    zero_shovels: bool = False
    zero_torches: bool = False
    extra_survival_floors: tuple[tuple[str, int, int, str], ...] = ()


def region_special_rules(dungeon: str, gamedata: GameData) -> RegionSpecialRules:  # noqa: ARG001
    if dungeon.lower().strip() in ("darkestdungeon", "darkest_dungeon"):
        return RegionSpecialRules(zero_shovels=True, extra_survival_floors=(("holy_water", 3, 2, "极暗高危战斗抗性保底"), ("medicinal_herbs", 2, 1, "极暗清除致命战斗减益")))
    return RegionSpecialRules()


def corridor_hunger_prob(torch_level: float, gamedata: GameData, game_mode: str = "base") -> float:
    """Per-corridor hunger probability from ac_hunger base_chance + dark_mod_table (4 tiles/corridor)."""
    ov = gamedata.mode_override(game_mode)
    entries = (ov.rules_patch.get("corridor_return_content") if ov else None) or gamedata.rules.raw_rules.get("corridor_return_content")
    base_tile, dark_mod = 0.075, 0.0
    for item in (entries if isinstance(entries, list) else ()):
        if isinstance(item, dict) and item.get("key") == "ac_hunger":
            data = item.get("data") or {}
            base_tile = float(data.get("base_chance", base_tile))
            for row in (data.get("base_dark_mod_table") or {}).get("range_table", []):
                rng = row.get("range") or {}
                lo, hi = float(rng.get("lower", -1e9)), float(rng.get("upper", 1e9))
                if lo < torch_level <= hi or (torch_level <= 0.0 and hi <= 0.0):
                    dark_mod = float(row.get("value", 0.0))
                    break
            break
    return 1.0 - (1.0 - max(0.0, min(0.95, base_tile + dark_mod))) ** 4


def hunger_check_quantile(corridors: int, quantile: float, p_corridor: float) -> int:
    """Exact discrete DP dp[m][cd][k] with 2-corridor hunger cooldown returning right-tail quantile k_q."""
    dist: dict[tuple[int, int], float] = {(0, 0): 1.0}
    p = max(0.0, min(1.0, float(p_corridor)))
    for _ in range(max(0, int(corridors))):
        nxt: dict[tuple[int, int], float] = {}
        for (cd, k), prob in dist.items():
            if cd > 0:
                nxt[(cd - 1, k)] = nxt.get((cd - 1, k), 0.0) + prob
            else:
                nxt[(0, k)] = nxt.get((0, k), 0.0) + prob * (1.0 - p)
                nxt[(2, k + 1)] = nxt.get((2, k + 1), 0.0) + prob * p
        dist = nxt
    by_k: dict[int, float] = {}
    for (_cd, k), prob in dist.items():
        by_k[k] = by_k.get(k, 0.0) + prob
    acc = 0.0
    for k in sorted(by_k):
        if (acc := acc + by_k[k]) + 1e-12 >= quantile:
            return k
    return max(by_k, default=0)


def _poisson_tail(k: int, lam: float) -> float:
    cdf, term, lv = 0.0, math.exp(-max(0.0, lam)), max(0.0, lam)
    for j in range(max(0, k)):
        cdf, term = cdf + term, term * lv / (j + 1)
    return max(0.0, 1.0 - cdf) if k > 0 else 1.0


def _hero_food_modifier(hero: HeroSnapshot, trinket_ids: list[str], gd: GameData, dungeon: str, torch_lv: float, notes: list[str]) -> float:
    """Read real food_consumption_percent buffs directly from gamedata.buffs."""
    mod, dlow = 0.0, dungeon.lower()

    def _eval(bids: list[str], label: str) -> None:
        nonlocal mod
        delta = 0.0
        for bid in bids:
            b = gd.buffs.get(bid)
            if b is None or b.is_false_rule or b.stat_type != "food_consumption_percent":
                continue
            rt = b.rule_type.lower()
            if (rt in ("always", "") or (rt == "stress_above" and hero.stress >= b.rule_float) or (rt == "stress_below" and hero.stress <= b.rule_float)
                    or (rt == "afflicted" and hero.is_afflicted()) or (rt == "in_dungeon" and b.rule_string.lower() == dlow)
                    or (rt == "lightabove" and torch_lv >= b.rule_float) or (rt == "lightbelow" and torch_lv <= b.rule_float)):
                delta += float(b.amount)
        if abs(delta) > 1e-6:
            mod += delta
            notes.append(f"{label}({delta:+.0%}食量)")

    for q in hero.quirks:
        if (qd := gd.quirks.get(q.id)) is not None:
            _eval(qd.buffs, f"{hero.name}【{q.name_zh or gd.tr(f'str_quirk_name_{q.id}', q.id)}】")
    for tid in trinket_ids:
        if (td := gd.trinkets.get(tid)) is not None:
            _eval(td.buffs, f"{hero.name}饰品【{gd.tr(f'str_inventory_title_trinket{tid}', tid)}】")
    return mod


def _party_food_scale(heroes: list[HeroSnapshot], gd: GameData, dungeon: str, torch_lv: float, trks_map: dict[int, list[str]] | None = None) -> tuple[float, str]:
    if not heroes:
        return 1.0, ""
    notes: list[str] = []
    eaters = sum(max(0.0, 1.0 + _hero_food_modifier(h, trks_map[h.guid] if (trks_map and h.guid in trks_map) else h.trinkets, gd, dungeon, torch_lv, notes)) for h in heroes)
    return eaters / 4.0, ("，含" + "、".join(notes)) if notes else ""


def _compute_food_layer1(length: int, corridors: int, scale: float, risk: str, torch_lv: float, mode: str, gd: GameData, ev_mod: ProvisionEventModifiers) -> tuple[int, int, int, int]:
    if scale <= 1e-6:
        return 0, 0, 0, 0
    camps, feast_r, full_r = firewood_count(length, gd), 2.0, 1.0
    for row in gd.rules.raw_rules.get("meals_table", []):
        if isinstance(row, dict):
            mt = str(row.get("type", "")).lower()
            feast_r = float(row.get("rations_per", feast_r)) if mt == "feast" else feast_r
            full_r = float(row.get("rations_per", full_r)) if mt == "full" else full_r
    p_corr = corridor_hunger_prob(torch_lv, gd, mode)
    k_s, k_b = hunger_check_quantile(corridors, _RISK_QUANTILE.get(risk, 0.90), p_corr), hunger_check_quantile(corridors, 0.80, p_corr)
    camp_s, camp_b = camps * 4.0 * feast_r, (((camps - 1) * 4.0 * feast_r + 4.0 * full_r) if camps >= 4 else (camps * 4.0 * full_r))
    raw_s = math.ceil((camp_s + k_s * 4.0 + (4.0 if camps == 0 and risk != "bold" else 0.0)) * scale)
    raw_b = math.ceil((camp_b + k_b * 4.0) * scale)
    mtbl, lim = gd.provisions.minimum_food_by_length, store_limit("provision", length, gd, ev_mod)
    s_min = math.ceil(int(mtbl[length]) * min(1.0, scale)) if (0 <= length < len(mtbl) and mtbl[length] > 0) else 1
    sq, ff = min(lim, max(s_min, raw_s)), min(lim, math.ceil(camp_s * scale))
    return sq, min(sq, max(s_min, raw_b)), (max(ff, min(lim, math.ceil(36 * min(1.0, scale)))) if length == 4 else ff), ff


def _compute_torch_layer1(length: int, battles: int, corridors: int, torch_h: int, risk: str, strat: str, mode: str, gd: GameData, ev_mod: ProvisionEventModifiers, zero_t: bool) -> tuple[int, int, str]:
    if zero_t or strat == "torchless":
        return 0, 0, "无光策略生存火把为 0"
    ov = gd.mode_override(mode)
    tll = (ov.rules_patch.get("tile_light_loss") if ov else None) or gd.rules.raw_rules.get("tile_light_loss")
    l_dim, l_clr = 6.0, 1.0
    for row in (tll if isinstance(tll, list) else ()):
        if isinstance(row, dict):
            l_dim = float(row.get("data", l_dim)) if row.get("key") == "dim" else l_dim
            l_clr = float(row.get("data", l_clr)) if row.get("key") == "clear" else l_clr
    camp_r = float(gd.rules.raw_rules.get("camp_restore_torch", 100.0))
    net = max(0.0, corridors * (1.6 if length == 4 else 1.0) * (4.25 * l_dim + l_clr) + battles * 6.0 - 24.0 - firewood_count(length, gd) * min(camp_r, 25.0))
    rad, rad_base, cut = math.ceil((net * _RISK_TORCH_SCALE.get(risk, 1.0)) / 25.0), math.ceil(net / 25.0), min(4, torch_h * 2)
    note, lim = (f"（队内 {torch_h} 人有加光技能，已减配 {cut} 根）" if cut > 0 else ""), store_limit("torch", length, gd, ev_mod)
    if strat == "dim":
        st = min(lim, max(2, math.ceil(rad * 0.5) - min(2, torch_h)))
        bt = min(st, max(2, math.floor(math.ceil(rad_base * 0.5) * 0.8) - min(1, torch_h)))
        return st, bt, f"暗火控光（维持约 35 光照）{note}"
    st = min(lim, max(4 if length == 1 else 6, rad - cut))
    return st, min(st, max(4 if length == 1 else 6, math.ceil(rad_base * 0.75) - cut)), f"维持 76-100 满亮高侦察低承压{note}"


def _region_dot_survival(dungeon: str, difficulty: int, battles: int, bleed_c: int, blight_c: int, gd: GameData) -> tuple[int, int, int, int]:
    sfx = "_D" if (dungeon == "darkestdungeon" or difficulty >= 6) else ("_A" if difficulty <= 1 else ("_B" if difficulty <= 3 else "_C"))
    classes = _REGION_MONSTERS.get(dungeon)
    variants = [m for c in classes if (m := gd.monsters.get(c + sfx) or gd.monsters.get(c + "_C") or gd.monsters.get(c + "_A") or gd.monsters.get(c + "_D")) is not None] if classes else [m for mid, m in gd.monsters.items() if mid.endswith(sfx)]
    if not variants:
        br, pr, bd, pd = 0.25, 0.20, 1.0, 0.8
    else:
        b_vals = [max((float(gd.effects[e].dot_bleed or 0) for sk in m.skills for e in sk.effects if e in gd.effects), default=0.0) for m in variants]
        p_vals = [max((float(gd.effects[e].dot_poison or 0) for sk in m.skills for e in sk.effects if e in gd.effects), default=0.0) for m in variants]
        n = len(variants)
        br, pr, bd, pd = sum(v > 0 for v in b_vals) / n, sum(v > 0 for v in p_vals) / n, sum(b_vals) / n, sum(p_vals) / n
    dm = 1.35 if dungeon == "darkestdungeon" else 1.0
    b_raw = min(stack_limit("bandage", gd), round(battles * (br * 0.9 + bd * 0.12) * dm)) if br > 0.05 else 0
    p_raw = min(stack_limit("antivenom", gd), round(battles * (pr * 0.9 + pd * 0.12) * dm)) if pr > 0.05 else 0
    b_cut, p_cut = min(2, bleed_c * 2), min(2, blight_c * 2)
    return max(0, b_raw - b_cut), max(0, math.floor(b_raw * 0.65) - b_cut), max(0, p_raw - p_cut), max(0, math.floor(p_raw * 0.65) - p_cut)


def _sanitarium_purge_gold(heroes: list[HeroSnapshot], gd: GameData, mode: str, snapshot: SaveSnapshot | None) -> tuple[bool, float]:
    neg_lvs = [h.resolve_level for h in heroes if any((not q.is_positive) and (not q.is_disease) and (not q.is_locked) for q in h.quirks)]
    base, san = 1500.0, gd.buildings.get("sanitarium")
    if san and isinstance(san.raw_data, dict):
        disc = next((int(b.upgrades.get("cost", 0)) for b in (snapshot.buildings if snapshot else []) if b.id == "sanitarium"), 0)
        for act in san.raw_data.get("activities", []):
            if isinstance(act, dict) and act.get("id") == "treatment" and (tiers := (act.get("data") or {}).get("negative_quirk_cost_upgrades", [])):
                base = float((tiers[max(0, min(disc, len(tiers) - 1))].get("cost_currency") or {}).get("amount", base))
                break
    return (True, base * gd.activity_cost_multiplier(max(neg_lvs), mode)) if neg_lvs else (False, base * 0.35)


def _compute_curio_roi_layer2(
    quest: QuestSnapshot, heroes: list[HeroSnapshot], free_t: dict[str, int], gd: GameData,
    ev_mod: ProvisionEventModifiers, mode: str, snapshot: SaveSnapshot | None, strat: str,
) -> dict[str, tuple[int, float, bool]]:
    dng, length = quest.dungeon.lower().strip(), max(1, min(4, int(quest.length)))
    if dng in ("darkestdungeon", "darkest_dungeon") or not gd.curios:
        return {}
    has_neg, purge_g = _sanitarium_purge_gold(heroes, gd, mode, snapshot)
    ck = ("prov_l2", len(gd.curios), len(gd.loot_tables), len(gd.trinkets), dng, int(quest.difficulty), round(purge_g, 1))

    def _build_l2() -> tuple[int, tuple[tuple[bool, float, tuple[object, ...]], ...], frozenset[str]]:
        ctx = LootEvalContext.from_gamedata(gd)
        reg_curios = [(c, p[1]) for c in gd.curios.values() if c.id != "secret_stash" and (p := is_curio_in_region(c, dng))[0]]
        if not reg_curios:
            return (0, (), frozenset())
        scored, primaries = [], set()
        for c, is_reg in reg_curios:
            bh, _, _ = estimate_curio_barehand_ev(c, gd, quest.difficulty, dng, purge_g, ctx=ctx)
            vs = tuple(sorted((v for i in c.item_interactions if (v := estimate_curio_interaction_ev(i, gd, quest.difficulty, dng, purge_g, ctx=ctx)) is not None), key=lambda v: (v.tier, -v.ev_gold)))
            if vs:
                primaries.add(vs[0].item_id)
            scored.append((is_reg, bh, vs))
        return (len(reg_curios), tuple(scored), frozenset(primaries))

    n_pool, scored, primaries = gd.cached(ck, _build_l2)
    if n_pool <= 0:
        return {}
    acc: dict[str, list[float]] = {}
    for is_reg, bh, vs in scored:
        cw = 1.45 if is_reg else 0.55
        for idx, v in enumerate(vs):
            iid = v.item_id
            if iid == "provision" or store_limit(iid, length, gd, ev_mod) <= 0 or (idx > 0 and iid not in primaries) or (iid == "torch" and not (strat == "torchless" and v.is_purge_negative and has_neg)) or (delta_ev := v.ev_gold - bh) <= 0.0:
                continue
            w, row = cw * (1.0 if idx == 0 else 0.35), acc.setdefault(iid, [0.0, 0.0, 0.0])
            row[0], row[1], row[2] = row[0] + w, row[1] + w * delta_ev, max(row[2], 1.0 if v.is_purge_negative else 0.0)
    n_cur, out = float(geometry_for_length(length).curios), {}
    for iid, (ws, evs, ip) in acc.items():
        lam, avg_ev = n_cur * (ws / max(1, n_pool)), evs / max(1e-6, ws)
        price, cap, fq = float(supply_price(iid, gd, ev_mod)), min(store_limit(iid, length, gd, ev_mod), stack_limit(iid, gd)), free_t.get(iid, 0)
        qty = 0
        for k in range(1, (min(2, cap) if iid == "torch" else cap) + 1):
            if _poisson_tail(k, lam) * avg_ev > price * (0.95 if (fq > 0 and k <= cap) else 1.25):
                qty = k
            else:
                break
        if qty > 0:
            out[iid] = (qty, (lam * max(0.0, avg_ev - price)) / max(1, math.ceil(qty / stack_limit(iid, gd))) + (purge_g if (ip > 0.5 and has_neg) else 0.0), ip > 0.5)
    return out


def _build_dual_candidates(
    l1_s: dict[str, tuple[int, int, str]], l1_b: dict[str, tuple[int, int, str]], l2_map: dict[str, tuple[int, float, bool]],
    dng: str, length: int, strat: str, has_neg: bool, special: RegionSpecialRules, gd: GameData,
) -> tuple[list[SupplyCandidate], list[SupplyCandidate]]:
    reg_purge, _ = region_purge_items(dng, gd)
    has_sec = length >= 2 and dng not in ("darkestdungeon", "darkest_dungeon")
    s_cands, b_cands = [], []
    for iid in _DISPLAY_ORDER:
        sq, sf, s_rsn = l1_s.get(iid, (0, 0, ""))
        bq, bf, b_rsn = l1_b.get(iid, (0, 0, ""))
        cq, ev_slot, is_p = l2_map.get(iid, (0, 0.0, False))
        is_sec = has_sec and iid == "skeleton_key"
        if is_sec:
            cq, ev_slot, sf, bf = max(1, cq + 1), max(ev_slot, 8775.0), max(sf, 1), max(bf, 1)
        is_rp = iid in reg_purge and (iid != "torch" or (strat == "torchless" and has_neg))
        if is_rp:
            cq, sf, bf = max(cq, 1), max(sf, min(cq + sq, 2)), max(bf, 1)
        if iid == "shovel" and special.zero_shovels:
            sq = bq = cq = sf = bf = 0
        if sq > 0 or cq > 0:
            rsn = s_rsn or ("开启隐藏房与高收益宝箱" if is_sec else ("区域免费洗负癖与高收益奇物" if (is_p or is_rp) else "区域奇物净增正收益道具"))
            s_cands.append(SupplyCandidate(iid, 1 if sq > 0 else 2, sq, cq, ev_slot, is_sec, sf, rsn + ("（中/长本隐藏房必留 1 把钥匙）" if is_sec and "隐藏房" not in rsn else "")))
        b_cur = (1 if is_sec else 0) + (1 if is_rp else 0) + (1 if (is_p and has_neg and iid == "holy_water" and bq == 0 and not is_rp) else 0)
        if bq > 0 or b_cur > 0:
            br = b_rsn or ("中/长本隐藏房必留 1 把钥匙" if is_sec else "顶级免费洗负癖奇物精简配置")
            b_cands.append(SupplyCandidate(iid, 1 if bq > 0 else 2, bq, b_cur, ev_slot, is_sec, bf, br + ("（含隐藏房必留 1 把钥匙）" if is_sec and "隐藏房" not in br else "")))
    return s_cands, b_cands


def zero_cost_provision_plan(quest: QuestSnapshot, party_heroes: list[HeroSnapshot], gamedata: GameData) -> ProvisionPlanSet:
    """Build a 0-gold fallback ProvisionPlanSet guaranteeing C0 bankruptcy feasibility."""
    flist, _ = collect_free_hero_items(party_heroes, gamedata)
    names = {iid: supply_name_zh(iid, gamedata) for iid in SUPPLY_NAME_ZH}
    return ProvisionPlanSet(free_from_heroes=flist, steady_plan=ProvisionPlan(total_cost=0, items=[]), budget_plan=ProvisionPlan(total_cost=0, items=[]), curio_cheatsheet=build_curio_cheatsheet(quest.dungeon, gamedata, names, difficulty=quest.difficulty))

def estimate_quest_provision_reserve(quest: QuestSnapshot, gamedata: GameData, starting_gold: int, candidates: list[HeroSnapshot] | None = None) -> int:
    worst: list[HeroSnapshot] = []
    if candidates:
        dng = quest.dungeon.lower()
        scored = sorted(candidates, key=lambda h: _hero_food_modifier(h, h.trinkets, gamedata, dng, 85.0, []), reverse=True)
        pos = [h.model_copy(update={"hero_class": "_baseline_no_freebies"}) for h in scored[:4] if _hero_food_modifier(h, h.trinkets, gamedata, dng, 85.0, []) > 1e-6]
        if pos:
            worst = pos + [HeroSnapshot(guid=0, name="", hero_class="_baseline_no_freebies") for _ in range(4 - len(pos))]
    base = build_provisions(quest, worst, [], gamedata)
    return reserve_provisions_gold(base.steady_plan.total_cost, base.budget_plan.total_cost, starting_gold)[0]

def build_provisions(
    quest: QuestSnapshot, party_heroes: list[HeroSnapshot], equipped_caps: list[list[SkillCapability]], gamedata: GameData,
    boss_checks: list[BossCheckItem] | None = None, chosen_trinkets: dict[int, list[str]] | None = None, *,
    risk_mode: str = "balanced", torch_strategy: str = "radiant", game_mode: str | None = None,
    town_event_id: str | None = None, snapshot: SaveSnapshot | None = None,
) -> ProvisionPlanSet:
    """Build two-layer steady/budget provision plans with 2-corridor hunger DP & dynamic 16-slot trim."""
    length, dng = max(1, min(4, int(quest.length))), quest.dungeon.lower().strip()
    mode = game_mode or (snapshot.game_mode if snapshot else "base")
    ev_id = town_event_id if town_event_id is not None else (snapshot.town_event.id if snapshot and snapshot.town_event else None)
    ev_mod, geom, special = resolve_provision_event_modifiers(ev_id, gamedata), geometry_for_length(length), region_special_rules(dng, gamedata)
    strat = (torch_strategy or "radiant").lower().strip()
    torch_lv = _TORCH_LEVEL.get(strat, 85.0)
    flist, free_t = collect_free_hero_items(party_heroes, gamedata)
    bleed_c = sum(1 for sks in equipped_caps if any(s.clears_ally_bleed or s.clears_bleed for s in sks))
    blight_c = sum(1 for sks in equipped_caps if any(s.clears_ally_blight or s.clears_blight for s in sks))
    torch_h = sum(1 for sks in equipped_caps if any(s.adds_torch for s in sks))
    f_scale, f_note = _party_food_scale(party_heroes, gamedata, dng, torch_lv, chosen_trinkets)
    f_s, f_b, ff_s, ff_b = _compute_food_layer1(length, geom.corridors, f_scale, risk_mode, torch_lv, mode, gamedata, ev_mod)
    t_s, t_b, t_rsn = _compute_torch_layer1(length, geom.battles, geom.corridors, torch_h, risk_mode, strat, mode, gamedata, ev_mod, special.zero_torches)
    sh_s, sh_b = (0, 0) if special.zero_shovels else (math.ceil(geom.corridors / 5.0), max(1, math.ceil(geom.corridors / 7.5)))
    bd_s, bd_b, an_s, an_b = _region_dot_survival(dng, quest.difficulty, geom.battles, bleed_c, blight_c, gamedata)
    camps = firewood_count(length, gamedata)
    bd_r = "应对区域流血威胁" + ("（含净化技能已减配）" if bleed_c else "")
    an_r = "应对区域腐蚀与毒陷阱" + ("（含解毒技能已减配）" if blight_c else "")
    l1_s = {"provision": (f_s, ff_s, f"覆盖饥饿检验{f' + {camps} 次大餐' if camps else ''}{f_note}"), "torch": (t_s, 0, t_rsn), "shovel": (sh_s, 0, "破除路障免扣血加压"), "bandage": (bd_s, 0, bd_r), "antivenom": (an_s, 0, an_r)}
    l1_b = {"provision": (f_b, ff_b, f"精简 P80 饥饿底线{f_note}"), "torch": (t_b, 0, t_rsn), "shovel": (sh_b, 0, "基础破障底线"), "bandage": (bd_b, 0, bd_r), "antivenom": (an_b, 0, an_r)}
    if "siren" in f"{quest.id} {' '.join(quest.goal_ids)}".lower() or any("海妖" in c.name for c in (boss_checks or [])):
        l1_s["holy_water"], l1_b["holy_water"] = (3, 3, "海妖战前抗魅惑必喝保底"), (2, 2, "海妖战前抗魅惑精简保底")
    for iid, sq, bq, rsn in special.extra_survival_floors:
        l1_s[iid] = (max(l1_s.get(iid, (0, 0, ""))[0], sq), max(l1_s.get(iid, (0, 0, ""))[1], sq), rsn)
        l1_b[iid] = (max(l1_b.get(iid, (0, 0, ""))[0], bq), max(l1_b.get(iid, (0, 0, ""))[1], bq), rsn)
    l2_map = _compute_curio_roi_layer2(quest, party_heroes, free_t, gamedata, ev_mod, mode, snapshot, strat)
    has_neg = any((not q.is_positive) and (not q.is_disease) and (not q.is_locked) for h in party_heroes for q in h.quirks)
    s_cands, b_cands = _build_dual_candidates(l1_s, l1_b, l2_map, dng, length, strat, has_neg, special, gamedata)
    names = {iid: supply_name_zh(iid, gamedata) for iid in SUPPLY_NAME_ZH}
    return ProvisionPlanSet(
        free_from_heroes=flist, steady_plan=assemble_provision_plan(s_cands, free_t, quest, gamedata, ev_mod),
        budget_plan=assemble_provision_plan(b_cands, free_t, quest, gamedata, ev_mod), curio_cheatsheet=build_curio_cheatsheet(dng, gamedata, names, difficulty=quest.difficulty))
