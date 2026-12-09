"""Shared roster capacity, guild unlock cost, affliction labels, and single-source N_keep assessment."""

from __future__ import annotations

from dataclasses import dataclass

from dd1_calc.econ_models import RouteEconCandidate
from dd1_calc.econ_pricing import (
    TownEventModifiers,
    effective_activity_cost,
    event_legal_relief_options,
    extract_town_event_modifiers,
)
from dd1_calc.econ_valuation import (
    compute_hero_keep_value,
    derive_role_class_sets,
    is_actionable_negative_quirk,
)
from dd1_calc.facility_rules import (
    FacilityAvailability as FacilityAvailability,
    ReliefBranchOption as ReliefBranchOption,
    building_name_zh as building_name_zh,
    heirloom_name_zh as heirloom_name_zh,
    legal_stress_relief_options as legal_stress_relief_options,
    sanitarium_disease_cost as sanitarium_disease_cost,
    sanitarium_free_slots as sanitarium_free_slots,
    sanitarium_quirk_cost as sanitarium_quirk_cost,
    sanitarium_slot_capacities as sanitarium_slot_capacities,
    town_affliction_cure_sessions as town_affliction_cure_sessions,
)
from dd1_calc.gamedata import GameData, roster_size_tiers
from dd1_calc.models import HeroSnapshot, SaveSnapshot
from dd1_calc.scoring import score_quirk

_AFFLICTION_ZH_FALLBACK: dict[str, str] = {
    "abusive": "暴虐",
    "depressed": "绝望",
    "hopeless": "绝望",
    "fearful": "恐惧",
    "irrational": "狂乱",
    "masochistic": "自虐",
    "paranoid": "偏执",
    "selfish": "自私",
    "rapturous": "狂喜",
    "refracted": "折射",
}


@dataclass(frozen=True)
class QuirkTreatmentItem:
    quirk_id: str
    name_zh: str
    cost: int
    activity_id: str
    is_locked: bool
    is_disease: bool
    severity: float


@dataclass(frozen=True)
class HeroInvestmentAssessment:
    relief_cost: int
    bad_quirks: tuple[tuple[str, int], ...]
    quirk_fix_cost: int
    total_fix_cost: int
    good_score: float
    max_good_quirk: float
    best_good_name: str
    is_afflicted: bool
    is_keeper: bool
    is_dismissible: bool
    weekly_quirk_cost: int = 0
    quirk_treatments: tuple[QuirkTreatmentItem, ...] = ()
    primary_treatment: QuirkTreatmentItem | None = None
    relief_option: ReliefBranchOption | None = None
    n_keep: float = 0.0
    v_restock_wait: float = 0.0
    keep_ceiling: float = 0.0


def affliction_name_zh(affliction_id: str | None, gamedata: GameData) -> str:
    low = (affliction_id or "").strip().lower()
    if not low or low == "nothing":
        return ""
    fb = _AFFLICTION_ZH_FALLBACK.get(low, (affliction_id or "").strip())
    return gamedata.tr(f"str_affliction_name_{low}", fb)


def guild_unlock_cost(snapshot: SaveSnapshot, gamedata: GameData | None = None) -> int:
    disc_lv = next((max(0, int(b.upgrades.get("cost", 0))) for b in snapshot.buildings if b.id == "guild"), 0)
    if gamedata is not None:
        bdef = gamedata.buildings.get("guild")
        raw = bdef.raw_data if bdef else None
        entries = raw.get("combat_skill_cost_discount_upgrades", []) if isinstance(raw, dict) else []
        if entries:
            disc = sum(
                float(e.get("discount_percent", 0.0))
                for idx, e in enumerate(entries)
                if idx < disc_lv and isinstance(e, dict)
            )
            return max(0, int(round(1000 * max(0.0, 1.0 - disc))))
    return max(500, int(round(1000 * (1.0 - 0.1 * min(5, disc_lv)))))


def roster_capacity(snapshot: SaveSnapshot, gamedata: GameData | None = None) -> int:
    tiers = roster_size_tiers(snapshot.game_mode, gamedata)
    for b in snapshot.buildings:
        if b.id == "stage_coach":
            return tiers[min(max(0, int(b.upgrades.get("rostersize", 0))), len(tiers) - 1)]
    return tiers[0]


def active_roster_count(snapshot: SaveSnapshot) -> int:
    return sum(1 for h in snapshot.roster if h.is_living())


def _collect_quirk_treatments(
    hero: HeroSnapshot,
    snapshot: SaveSnapshot,
    gamedata: GameData,
    roles: dict[str, set[str]],
    events: TownEventModifiers,
) -> tuple[list[QuirkTreatmentItem], float, float, str]:
    treatments: list[QuirkTreatmentItem] = []
    is_h = hero.hero_class in roles["main_healer"]
    good_s = max_good_q = 0.0
    best_good_name = ""
    for q in hero.quirks:
        qs, _, _ = score_quirk(q, gamedata, hero_stress=hero.stress, is_healer=is_h, hero_class=hero.hero_class)
        qname = q.name_zh or gamedata.tr(f"str_quirk_name_{q.id}", q.id)
        qdef = gamedata.quirks.get(q.id)
        if q.is_positive:
            pos_v = max(0.0, qs)
            good_s += pos_v
            if pos_v > max_good_q:
                max_good_q, best_good_name = pos_v, qname
        elif q.is_disease:
            raw_c = sanitarium_disease_cost(hero.resolve_level, snapshot, gamedata)
            cost = effective_activity_cost(raw_c, "disease_treatment", 0, events)
            treatments.append(QuirkTreatmentItem(q.id, qname, cost, "disease_treatment", False, True, max(2.5, -qs)))
        elif is_actionable_negative_quirk(q, hero.hero_class, gamedata, roles):
            raw_c = sanitarium_quirk_cost(hero.resolve_level, q.is_locked, snapshot, gamedata)
            cost = effective_activity_cost(raw_c, "treatment", 0, events)
            sev = (
                max(0.0, -qs)
                + (10.0 if (qdef and qdef.keep_loot) else 0.0)
                + (5.0 if (qdef and qdef.curio_tag) else 0.0)
                + (2.5 if q.is_locked else 0.0)
            )
            treatments.append(QuirkTreatmentItem(q.id, qname, cost, "treatment", q.is_locked, False, sev))
    treatments.sort(key=lambda t: (-t.severity, t.cost, t.quirk_id))
    return treatments, good_s, max_good_q, best_good_name


def pick_affordable_treatment(
    assess: HeroInvestmentAssessment, available_gold: int, availability: FacilityAvailability | None = None
) -> QuirkTreatmentItem | None:
    for item in assess.quirk_treatments:
        if item.cost <= available_gold and (availability is None or availability.has_sanitarium_slot(item.activity_id)):
            return item
    return None


def _best_relief_option(
    hero: HeroSnapshot, snapshot: SaveSnapshot, gamedata: GameData, ev_m: TownEventModifiers
) -> tuple[ReliefBranchOption | None, int]:
    ev_opts = (
        event_legal_relief_options(hero, snapshot, gamedata, ev_m, t=0)
        or event_legal_relief_options(hero, snapshot, gamedata, ev_m, t=1)
    )
    if ev_opts:
        best: ReliefBranchOption | None = ReliefBranchOption(ev_opts[0][0], ev_opts[0][1], ev_opts[0][2])
    else:
        fallback = legal_stress_relief_options(hero, snapshot, gamedata, unlocked_only=False)
        best = fallback[0] if fallback else None
    mult = gamedata.activity_cost_multiplier(hero.resolve_level, snapshot.game_mode)
    return best, (best.cost if best else int(round(1000 * mult)))


def assess_hero_investment(
    hero: HeroSnapshot,
    snapshot: SaveSnapshot,
    gamedata: GameData,
    *,
    w_life: float = 12.0,
    keep_heroes: set[int] | None = None,
    events: TownEventModifiers | None = None,
    tier_drop_wk: float | None = None,
    routes: list[RouteEconCandidate] | None = None,
) -> HeroInvestmentAssessment:
    """Evaluate hero strictly via single-source econ_valuation.compute_hero_keep_value."""
    ev_m = events if events is not None else extract_town_event_modifiers(snapshot, gamedata)
    roles = derive_role_class_sets(gamedata)
    kv = compute_hero_keep_value(
        hero, snapshot, gamedata, w_life=w_life, tier_drop_wk=tier_drop_wk, events=ev_m, role_sets=roles, routes=routes
    )
    best_relief, unit_relief = _best_relief_option(hero, snapshot, gamedata, ev_m)
    treatments, good_s, max_good_q, best_good_name = _collect_quirk_treatments(hero, snapshot, gamedata, roles, ev_m)
    afflicted, protected = hero.is_afflicted(), bool(keep_heroes and hero.guid in keep_heroes)
    has_severe = any(t.is_locked or t.severity >= 6.0 for t in treatments)
    fresh_trial = hero.resolve_level == 0 and (not afflicted) and hero.stress < 45.0 and (not has_severe) and len(treatments) <= 1
    is_keeper = bool(
        protected or hero.resolve_level >= 2 or kv.n_keep >= 300.0 or (kv.keep_ceiling >= 1400.0 and kv.n_keep >= -600.0)
    )
    available = hero.status.lower() in ("available", "idle", "")
    dismissible = bool(
        available and (not protected) and (not is_keeper) and (not fresh_trial) and kv.n_keep < 0.0
        and (afflicted or hero.stress >= 50.0 or has_severe or kv.total_rehab_cost >= 2000)
    )
    return HeroInvestmentAssessment(
        relief_cost=unit_relief, bad_quirks=tuple((t.name_zh, t.cost) for t in treatments),
        quirk_fix_cost=kv.quirk_fix_cost, total_fix_cost=kv.total_rehab_cost, good_score=good_s,
        max_good_quirk=max_good_q, best_good_name=best_good_name, is_afflicted=afflicted, is_keeper=is_keeper,
        is_dismissible=dismissible, weekly_quirk_cost=treatments[0].cost if treatments else 0,
        quirk_treatments=tuple(treatments), primary_treatment=treatments[0] if treatments else None,
        relief_option=best_relief, n_keep=kv.n_keep, v_restock_wait=kv.v_restock_wait, keep_ceiling=kv.keep_ceiling,
    )


def is_dismissible_hero(
    hero: HeroSnapshot,
    snapshot: SaveSnapshot,
    gamedata: GameData,
    *,
    keep_heroes: set[int] | None = None,
) -> bool:
    return assess_hero_investment(hero, snapshot, gamedata, keep_heroes=keep_heroes).is_dismissible
