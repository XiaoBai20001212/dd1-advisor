"""Official DD1 town facility rules: base costs, quirk filtering, slots, and staffed counts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from dd1_calc.gamedata import GameData
from dd1_calc.models import BuildingSnapshot, HeroSnapshot, SaveSnapshot

HEIRLOOM_ZH_DEFAULT = {"bust": "雕像", "portrait": "画像", "deed": "地契", "crest": "纹章"}
BUILDING_ZH_DEFAULT = {
    "abbey": "教堂", "tavern": "酒馆", "guild": "公会", "blacksmith": "铁匠铺",
    "sanitarium": "疗养院", "stage_coach": "驿站马车",
    "nomad_wagon": "游牧民货车", "camping_trainer": "生存大师",
}
# Single-source relief branch names aligned with Rust display_labels.rs & WAVE2_DESIGN.md §2.5.
RELIEF_ACTIVITY_ZH_DEFAULT = {
    "meditation": "回廊", "prayer": "布道厅", "flagellation": "忏悔室",
    "bar": "吧台", "gambling": "赌场", "brothel": "妓院",
}
RELIEF_BRANCHES: dict[str, tuple[str, ...]] = {
    "abbey": ("meditation", "prayer", "flagellation"),
    "tavern": ("bar", "gambling", "brothel"),
}
RELIEF_ACTIVITY_BUILDING: dict[str, str] = {
    act: bldg for bldg, acts in RELIEF_BRANCHES.items() for act in acts
}


@dataclass(frozen=True)
class ReliefBranchOption:
    building_id: str
    activity_id: str
    cost: int


def heirloom_name_zh(heirloom_id: str, gamedata: GameData | None = None) -> str:
    k = heirloom_id.strip().lower()
    fb = HEIRLOOM_ZH_DEFAULT.get(k, heirloom_id)
    return gamedata.tr(f"str_inventory_title_heirloom{k}", fb) if gamedata else fb


def building_name_zh(building_id: str, gamedata: GameData | None = None, snapshot_name: str = "") -> str:
    k = building_id.strip().lower()
    fb = BUILDING_ZH_DEFAULT.get(k) or snapshot_name or building_id
    return gamedata.tr(f"town_name_{k}", fb) if gamedata else fb


def relief_activity_name_zh(
    building_id: str, activity_id: str, gamedata: GameData | None = None
) -> str:
    """Single-source Simplified Chinese stress-relief room label (回廊/布道厅/忏悔室/吧台/赌场/妓院)."""
    b = building_id.strip().lower() or RELIEF_ACTIVITY_BUILDING.get(activity_id.strip().lower(), "")
    a = activity_id.strip().lower()
    fb = RELIEF_ACTIVITY_ZH_DEFAULT.get(a, activity_id)
    return gamedata.tr(f"upgrade_tree_name_{b}.{a}", fb) if (gamedata and b) else fb


def req_code_level(code: str | None, tree_id: str, gamedata: GameData, game_mode: str) -> int:
    if not code:
        return 0
    clean = str(code).strip().lower()

    def _compute() -> int:
        utree = gamedata.effective_building_upgrade(tree_id, game_mode)
        if utree and utree.tiers:
            for idx, tier in enumerate(utree.tiers):
                if tier.code.strip().lower() == clean:
                    return idx + 1
        return (ord(clean) - ord("a") + 1) if len(clean) == 1 and "a" <= clean <= "z" else 0

    return gamedata.cached(("facility_req_lv", tree_id, game_mode, clean), _compute)


def resolve_upgrade_entry(
    entries: list[dict[str, Any]], default_bldg: str, default_tree: str,
    bmap: dict[str, BuildingSnapshot], gamedata: GameData, game_mode: str,
    level_override: int | None = None,
) -> dict[str, Any] | None:
    best, best_lv, default_id = None, -1, f"{default_bldg}.{default_tree}"
    for entry in entries:
        tid = str(entry.get("upgrade_tree_id") or default_id)
        bid, _, tname = tid.partition(".")
        cur = (
            level_override if (level_override is not None and tid == default_id)
            else (int(bmap[bid].upgrades.get(tname, 0)) if bid in bmap else 0)
        )
        req = req_code_level(entry.get("upgrade_requirement_code"), tid, gamedata, game_mode)
        if cur >= req and req >= best_lv:
            best_lv, best = req, entry
    return best


def _find_activity_data_raw(building_id: str, activity_id: str, gamedata: GameData) -> dict[str, Any] | None:
    def _compute() -> dict[str, Any] | None:
        bdef = gamedata.buildings.get(building_id)
        raw = bdef.raw_data if bdef and isinstance(bdef.raw_data, dict) else None
        if not raw:
            return None
        for act in raw.get("activities", []):
            if isinstance(act, dict) and act.get("id") == activity_id and isinstance(act.get("data"), dict):
                return act["data"]
        return None

    return gamedata.cached(("facility_act_data", building_id, activity_id), _compute)


def find_activity_data(building_id: str, activity_id: str, gamedata: GameData) -> dict[str, Any] | None:
    """Return a shallow copy of activity data so callers cannot mutate cached dicts."""
    raw = _find_activity_data_raw(building_id, activity_id, gamedata)
    return dict(raw) if raw is not None else None


def lookup_activity_cost(
    bldg: str, act: str, key: str, default_tree: str, bmap: dict[str, BuildingSnapshot],
    gamedata: GameData, game_mode: str, fallback: int, level_override: int | None = None,
) -> int:
    b_obj = bmap.get(bldg)
    up_sig = tuple(sorted(b_obj.upgrades.items())) if b_obj else ()

    def _compute() -> int:
        ups = (_find_activity_data_raw(bldg, act, gamedata) or {}).get(key)
        if isinstance(ups, list):
            entry = resolve_upgrade_entry(ups, bldg, default_tree, bmap, gamedata, game_mode, level_override)
            if entry and isinstance(entry.get("cost_currency"), dict):
                return int(entry["cost_currency"].get("amount", fallback))
        return fallback

    return gamedata.cached(
        ("facility_cost", bldg, act, key, default_tree, game_mode, fallback, level_override, up_sig),
        _compute,
    )


def town_affliction_cure_sessions(gamedata: GameData) -> int:
    for bid, acts in RELIEF_BRANCHES.items():
        for aid in acts:
            ups = (_find_activity_data_raw(bid, aid, gamedata) or {}).get("affliction_cure_upgrades")
            if isinstance(ups, list) and ups:
                base = next((u for u in ups if not u.get("upgrade_requirement_code")), ups[0])
                if float(base.get("chance", 1.0)) >= 1.0 - 1e-6:
                    return 1
    return 1


def sanitarium_quirk_cost(
    resolve_level: int, is_locked: bool, snapshot: SaveSnapshot, gamedata: GameData,
    level_override: int | None = None,
) -> int:
    key = "permanent_negative_quirk_cost_upgrades" if is_locked else "negative_quirk_cost_upgrades"
    bmap = {b.id: b for b in snapshot.buildings}
    base = lookup_activity_cost(
        "sanitarium", "treatment", key, "cost", bmap, gamedata, snapshot.game_mode,
        5000 if is_locked else 1500, level_override,
    )
    return int(round(base * gamedata.activity_cost_multiplier(resolve_level, snapshot.game_mode)))


def sanitarium_disease_cost(
    resolve_level: int, snapshot: SaveSnapshot, gamedata: GameData, level_override: int | None = None
) -> int:
    bmap = {b.id: b for b in snapshot.buildings}
    base = lookup_activity_cost(
        "sanitarium", "disease_treatment", "disease_quirk_cost_upgrades", "disease_quirk_cost",
        bmap, gamedata, snapshot.game_mode, 750, level_override,
    )
    return int(round(base * gamedata.activity_cost_multiplier(resolve_level, snapshot.game_mode)))


def branch_allows_hero(bid: str, aid: str, hero_quirk_ids: set[str], gamedata: GameData) -> bool:
    data = _find_activity_data_raw(bid, aid, gamedata)
    if not data:
        return True
    for req in data.get("requirements", []):
        if isinstance(req, dict) and req.get("type") == "not_have_quirks":
            if hero_quirk_ids & set(req.get("data", {}).get("quirk_library_names", [])):
                return False
    return True


def legal_stress_relief_options(
    hero: HeroSnapshot, snapshot: SaveSnapshot, gamedata: GameData, unlocked_only: bool = True
) -> list[ReliefBranchOption]:
    bmap, qids = {b.id: b for b in snapshot.buildings}, {q.id for q in hero.quirks}
    mult = gamedata.activity_cost_multiplier(hero.resolve_level, snapshot.game_mode)
    options: list[ReliefBranchOption] = []
    fallback: list[ReliefBranchOption] = []
    for bid, acts in RELIEF_BRANCHES.items():
        if unlocked_only and not (bmap.get(bid) and bmap[bid].unlocked):
            continue
        for aid in acts:
            raw_c = lookup_activity_cost(bid, aid, "cost_upgrades", aid, bmap, gamedata, snapshot.game_mode, 1000)
            opt = ReliefBranchOption(bid, aid, int(round(raw_c * mult)))
            fallback.append(opt)
            if branch_allows_hero(bid, aid, qids, gamedata):
                options.append(opt)
    chosen = options if unlocked_only else (options or fallback)
    return sorted(chosen, key=lambda o: (o.cost, o.building_id, o.activity_id))


def locked_legal_relief_buildings(hero: HeroSnapshot, snapshot: SaveSnapshot, gamedata: GameData) -> list[str]:
    bmap, qids = {b.id: b for b in snapshot.buildings}, {q.id for q in hero.quirks}
    return [
        bid for bid, acts in RELIEF_BRANCHES.items()
        if not (bmap.get(bid) and bmap[bid].unlocked) and any(branch_allows_hero(bid, a, qids, gamedata) for a in acts)
    ]


def slot_capacity_for_activity(
    bid: str, aid: str, tree: str, bmap: dict[str, BuildingSnapshot], gamedata: GameData, mode: str
) -> int:
    if not (bmap.get(bid) and bmap[bid].unlocked):
        return 0
    ups = (_find_activity_data_raw(bid, aid, gamedata) or {}).get("slot_upgrades")
    entry = resolve_upgrade_entry(ups, bid, tree, bmap, gamedata, mode) if isinstance(ups, list) else None
    return min(3, max(1, int(entry["number_of_slots"]))) if (entry and "number_of_slots" in entry) else 1


def all_facility_slot_capacities(snapshot: SaveSnapshot, gamedata: GameData) -> dict[str, int]:
    bmap, mode = {b.id: b for b in snapshot.buildings}, snapshot.game_mode
    caps = {
        f"sanitarium:{w}": slot_capacity_for_activity("sanitarium", w, "slots", bmap, gamedata, mode)
        for w in ("treatment", "disease_treatment")
    }
    for bid, acts in RELIEF_BRANCHES.items():
        for aid in acts:
            caps[f"{bid}:{aid}"] = slot_capacity_for_activity(bid, aid, aid, bmap, gamedata, mode)
    return caps


def sanitarium_slot_capacities(snapshot: SaveSnapshot, gamedata: GameData) -> tuple[int, int]:
    caps = all_facility_slot_capacities(snapshot, gamedata)
    return (caps["sanitarium:treatment"], caps["sanitarium:disease_treatment"])


def facility_staffed_counts(snapshot: SaveSnapshot, caps: dict[str, int] | None = None) -> dict[str, int]:
    counts: dict[str, int] = {}
    unknown = {"abbey": 0, "tavern": 0}
    for hero in snapshot.roster:
        if not hero.is_living() or hero.status.lower() != "staffed":
            continue
        bldg, act = hero.building_name.strip().lower(), hero.activity_id.strip().lower()
        if bldg == "sanitarium":
            wings = (act,) if act in ("treatment", "disease_treatment") else ("treatment", "disease_treatment")
            for w in wings:
                counts[f"sanitarium:{w}"] = counts.get(f"sanitarium:{w}", 0) + 1
        elif bldg in RELIEF_BRANCHES:
            if act in RELIEF_BRANCHES[bldg]:
                counts[f"{bldg}:{act}"] = counts.get(f"{bldg}:{act}", 0) + 1
            else:
                unknown[bldg] += 1
    for bid, rem in unknown.items():
        for aid in RELIEF_BRANCHES[bid]:
            slot = f"{bid}:{aid}"
            take = min(rem, max(0, caps.get(slot, 1) - counts.get(slot, 0))) if caps else rem
            counts[slot] = counts.get(slot, 0) + take
            rem -= take
    return counts


class FacilityAvailability:
    """Mutable weekly tracker for remaining facility slots after deducting staffed heroes."""

    def __init__(self, snapshot: SaveSnapshot, gamedata: GameData) -> None:
        self._snapshot, self._gamedata = snapshot, gamedata
        caps = all_facility_slot_capacities(snapshot, gamedata)
        staffed = facility_staffed_counts(snapshot, caps)
        self._sanit = {
            w: max(0, caps[f"sanitarium:{w}"] - staffed.get(f"sanitarium:{w}", 0))
            for w in ("treatment", "disease_treatment")
        }
        self._relief = {
            (b, a): max(0, caps[f"{b}:{a}"] - staffed.get(f"{b}:{a}", 0))
            for b, acts in RELIEF_BRANCHES.items()
            for a in acts
        }

    def free_sanitarium_slots(self) -> tuple[int, int]:
        return (self._sanit["treatment"], self._sanit["disease_treatment"])

    def has_sanitarium_slot(self, activity_id: str) -> bool:
        return self._sanit.get(activity_id, 0) > 0

    def reserve_sanitarium(self, activity_id: str) -> bool:
        if self._sanit.get(activity_id, 0) <= 0:
            return False
        self._sanit[activity_id] -= 1
        return True

    def best_available_relief(self, hero: HeroSnapshot) -> ReliefBranchOption | None:
        opts = legal_stress_relief_options(hero, self._snapshot, self._gamedata, True)
        return next((o for o in opts if self._relief.get((o.building_id, o.activity_id), 0) > 0), None)

    def reserve_relief(self, building_id: str, activity_id: str) -> bool:
        if self._relief.get((building_id, activity_id), 0) <= 0:
            return False
        self._relief[(building_id, activity_id)] -= 1
        return True


def sanitarium_free_slots(snapshot: SaveSnapshot, gamedata: GameData) -> tuple[int, int]:
    return FacilityAvailability(snapshot, gamedata).free_sanitarium_slots()
