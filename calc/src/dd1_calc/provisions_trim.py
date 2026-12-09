"""Two-pass dynamic 16-slot backpack trimmer, supply catalog/event pricing, and assembly."""

from __future__ import annotations

from dataclasses import dataclass, field
import math

from dd1_calc.curio_cheatsheet import is_curio_in_region
from dd1_calc.gamedata import GameData
from dd1_calc.models import FreeHeroItem, HeroSnapshot, ProvisionItem, ProvisionPlan, QuestSnapshot

MAX_BACKPACK_SLOTS = 16
SUPPLY_NAME_ZH: dict[str, str] = {
    "provision": "食物", "torch": "火把", "shovel": "铁铲", "bandage": "绷带",
    "antivenom": "解毒剂", "medicinal_herbs": "药草", "skeleton_key": "万能钥匙",
    "holy_water": "圣水", "laudanum": "鸦片酊", "dog_treats": "狗粮", "firewood": "木柴",
}
_LAYER1_TRIM_PRIORITY: tuple[str, ...] = (
    "laudanum", "medicinal_herbs", "skeleton_key", "holy_water",
    "antivenom", "bandage", "shovel", "torch", "provision",
)


@dataclass(frozen=True, slots=True)
class ProvisionEventModifiers:
    """Parsed active town-event multipliers for provision prices and store limits."""

    cost_scale: dict[str, float] = field(default_factory=dict)
    amount_scale: dict[str, float] = field(default_factory=dict)

    def price_mult(self, item_type: str) -> float:
        return max(0.0, 1.0 + self.cost_scale.get(item_type, 0.0))

    def amount_mult(self, item_type: str) -> float:
        return max(0.0, 1.0 + self.amount_scale.get(item_type, 0.0))


@dataclass
class SupplyCandidate:
    """Two-layer supply entry carrying survival floor, curio ROI, and hard protection flags."""

    item_id: str
    layer: int
    survival_qty: int
    curio_qty: int
    ev_per_slot: float
    is_secret_room_key: bool = False
    protected_floor: int = 0
    reason: str = ""

    @property
    def target_total(self) -> int:
        return max(0, self.survival_qty) + max(0, self.curio_qty)


def normalize_item_id(item_type: str, item_id: str) -> str:
    return "provision" if (item_type == "provision" or item_id == "") else item_id

def supply_name_zh(item_id: str, gamedata: GameData) -> str:
    key = "str_inventory_title_provision" if item_id == "provision" else f"str_inventory_title_supply{item_id}"
    found = gamedata.tr(key, "")
    return found if (found and found != key) else SUPPLY_NAME_ZH.get(item_id, item_id)

def _supply_item_type(item_id: str, gamedata: GameData) -> str:
    return "provision" if item_id == "provision" else (gamedata.supplies[item_id].item_type if item_id in gamedata.supplies else "supply")


def resolve_provision_event_modifiers(town_event_id: str | None, gamedata: GameData) -> ProvisionEventModifiers:
    """Parse active town event provision_item_type_{cost,amount}_change modifiers."""
    ev = gamedata.town_events.get(town_event_id) if town_event_id else None
    if ev is None:
        return ProvisionEventModifiers()
    cost_d: dict[str, float] = {}
    amt_d: dict[str, float] = {}
    for e in ev.data:
        if not isinstance(e, dict):
            continue
        et, it, num = str(e.get("type", "")), str(e.get("string_data", "")).lower().strip(), float(e.get("number_data", 0.0) or 0.0)
        if et == "provision_item_type_cost_change" and it:
            cost_d[it] = cost_d.get(it, 0.0) + num
        elif et == "provision_item_type_amount_change" and it:
            amt_d[it] = amt_d.get(it, 0.0) + num
    return ProvisionEventModifiers(cost_scale=cost_d, amount_scale=amt_d)


def supply_price(item_id: str, gamedata: GameData, ev_mod: ProvisionEventModifiers) -> int:
    base = next((int(s.purchase_gold_value) for k in (item_id, "" if item_id == "provision" else item_id) if (s := gamedata.supplies.get(k)) and s.purchase_gold_value > 0), 0)
    return max(0, int(round(base * ev_mod.price_mult(_supply_item_type(item_id, gamedata)))))


def stack_limit(item_id: str, gamedata: GameData) -> int:
    for k in (item_id, "" if item_id == "provision" else item_id):
        if (s := gamedata.supplies.get(k)) is not None and s.base_stack_limit > 0:
            return int(s.base_stack_limit)
    return 1 if item_id == "firewood" else 6


def store_limit(item_id: str, length: int, gamedata: GameData, ev_mod: ProvisionEventModifiers) -> int:
    clamped, lists = max(1, min(4, int(length))), gamedata.provisions.store_limits_by_length
    if 0 <= clamped < len(lists) and lists[clamped]:
        base_lim = next((int(e.amount) for e in lists[clamped] if normalize_item_id(e.item_type, e.id) == item_id), 0)
    else:
        base_lim = stack_limit(item_id, gamedata) * (clamped + 1)
    return max(0, int(math.floor(base_lim * ev_mod.amount_mult(_supply_item_type(item_id, gamedata)))))


def firewood_count(length: int, gamedata: GameData) -> int:
    clamped, lists = max(1, min(4, int(length))), gamedata.provisions.starting_by_length
    return sum(max(0, int(e.amount)) for e in lists[clamped] if normalize_item_id(e.item_type, e.id) == "firewood") if 0 <= clamped < len(lists) else 0


def fixed_starting_slots(quest: QuestSnapshot, length: int, gamedata: GameData) -> int:
    clamped, lists = max(1, min(4, int(length))), gamedata.provisions.starting_by_length
    fw = sum(math.ceil(int(e.amount) / stack_limit(normalize_item_id(e.item_type, e.id), gamedata)) for e in (lists[clamped] if 0 <= clamped < len(lists) else []) if e.amount > 0)
    return fw + (3 if "activate" in f"{quest.quest_type} {' '.join(quest.goal_ids)}".lower() else 0)


def slots_for_item(buy_qty: int, free_qty: int, lim: int) -> int:
    total = max(0, int(buy_qty)) + max(0, int(free_qty))
    return math.ceil(total / max(1, int(lim))) if total > 0 else 0

def count_backpack_slots(buy_qtys: dict[str, int], free_totals: dict[str, int], quest: QuestSnapshot, gamedata: GameData) -> int:
    slots = fixed_starting_slots(quest, max(1, min(4, int(quest.length))), gamedata)
    return slots + sum(slots_for_item(buy_qtys.get(iid, 0), free_totals.get(iid, 0), stack_limit(iid, gamedata)) for iid in set(buy_qtys) | set(free_totals))


def region_purge_items(dungeon: str, gamedata: GameData) -> tuple[set[str], set[str]]:
    if dungeon.lower().strip() in ("darkestdungeon", "darkest_dungeon"):
        return set(), set()
    reg_s, all_s = set(), set()
    for c in gamedata.curios.values():
        inc, is_reg = is_curio_in_region(c, dungeon)
        if not inc:
            continue
        for i in c.item_interactions:
            if i.result_type.strip().lower() == "purge" and any("negative" in r.value.lower() for r in i.results) and i.item_id.strip():
                (reg_s if is_reg else all_s).add(i.item_id.strip())
    return reg_s, all_s


def collect_free_hero_items(heroes: list[HeroSnapshot], gamedata: GameData) -> tuple[list[FreeHeroItem], dict[str, int]]:
    flist, totals = [], {}
    for h in heroes:
        cz = h.class_name_zh or gamedata.tr(f"hero_class_name_{h.hero_class}", h.hero_class)
        for it in gamedata.provisions.hero_class_starting_items.get(h.hero_class, []):
            nid, qty = normalize_item_id(it.item_type, it.id), int(it.amount)
            if qty > 0:
                totals[nid] = totals.get(nid, 0) + qty
                flist.append(FreeHeroItem(item_id=nid, name_zh=supply_name_zh(nid, gamedata), qty=qty, source=f"{cz}白送"))
    return flist, totals


def _try_release_one_slot(
    iid: str, buy_qtys: dict[str, int], reasons: dict[str, str], free_totals: dict[str, int],
    gd: GameData, min_total: int, note: str, *, only_partial: bool = False, min_old_slots: int = 1,
) -> bool:
    if (cur := buy_qtys.get(iid, 0)) <= 0:
        return False
    lim, fq = stack_limit(iid, gd), free_totals.get(iid, 0)
    old_s = slots_for_item(cur, fq, lim)
    if old_s < min_old_slots or old_s <= slots_for_item(0, fq, lim) or (only_partial and (cur + fq) % lim == 0):
        return False
    new_b = max(0, (old_s - 1) * lim - fq)
    if new_b >= cur or (new_b + fq) < min_total or slots_for_item(new_b, fq, lim) >= old_s:
        return False
    buy_qtys[iid] = new_b
    if "16 格" not in reasons.get(iid, ""):
        reasons[iid] = reasons.get(iid, "") + note
    return True


def _run_trim_pass(
    order: list[str], floors: dict[str, int], buy_qtys: dict[str, int], reasons: dict[str, str],
    free_t: dict[str, int], quest: QuestSnapshot, gd: GameData, note: str,
    *, only_partial: bool = False, min_old_slots: int = 1,
) -> None:
    while count_backpack_slots(buy_qtys, free_t, quest, gd) > MAX_BACKPACK_SLOTS:
        changed = False
        for iid in order:
            if _try_release_one_slot(iid, buy_qtys, reasons, free_t, gd, floors.get(iid, 0), note, only_partial=only_partial, min_old_slots=min_old_slots):
                changed = True
                if count_backpack_slots(buy_qtys, free_t, quest, gd) <= MAX_BACKPACK_SLOTS:
                    return
        if not changed:
            return


def enforce_two_pass_backpack_cap(
    candidates: list[SupplyCandidate], buy_qtys: dict[str, int], reasons: dict[str, str],
    free_t: dict[str, int], quest: QuestSnapshot, gd: GameData,
) -> None:
    """Pass 1 trims low-ROI Layer 2 releasing full slots; Pass 2 trims Layer 1 honoring hard floors."""
    if count_backpack_slots(buy_qtys, free_t, quest, gd) <= MAX_BACKPACK_SLOTS:
        return
    l2 = sorted((c for c in candidates if c.curio_qty > 0 and not c.is_secret_room_key), key=lambda c: (c.ev_per_slot, c.item_id))
    _run_trim_pass([c.item_id for c in l2], {c.item_id: max(c.survival_qty, c.protected_floor) for c in l2}, buy_qtys, reasons, free_t, quest, gd, "（按 16 格上限裁剪低收益奇物项）")
    if count_backpack_slots(buy_qtys, free_t, quest, gd) <= MAX_BACKPACK_SLOTS:
        return
    by_id = {c.item_id: c for c in candidates}
    floors = {c.item_id: max(c.protected_floor, 1 if c.is_secret_room_key else 0) for c in candidates}
    l1 = [iid for iid in _LAYER1_TRIM_PRIORITY if iid in by_id] + [c.item_id for c in candidates if c.item_id not in _LAYER1_TRIM_PRIORITY]
    _run_trim_pass(l1, floors, buy_qtys, reasons, free_t, quest, gd, "（按 16 格上限对齐整组）", only_partial=True, min_old_slots=2)
    _run_trim_pass(l1, floors, buy_qtys, reasons, free_t, quest, gd, "（按 16 格上限微调冗余）", min_old_slots=2)
    _run_trim_pass(l1, floors, buy_qtys, reasons, free_t, quest, gd, "（按 16 格上限裁剪）")
    if count_backpack_slots(buy_qtys, free_t, quest, gd) > MAX_BACKPACK_SLOTS:
        _run_trim_pass(l1, {c.item_id: 1 for c in candidates if c.is_secret_room_key}, buy_qtys, reasons, free_t, quest, gd, "（极端满格保底裁剪）")


def assemble_provision_plan(
    cands: list[SupplyCandidate], free_t: dict[str, int], quest: QuestSnapshot, gd: GameData, ev_mod: ProvisionEventModifiers,
) -> ProvisionPlan:
    length, buy, reasons = max(1, min(4, int(quest.length))), {}, {}
    for c in cands:
        fq = free_t.get(c.item_id, 0)
        buy[c.item_id] = min(max(0, c.target_total - fq), store_limit(c.item_id, length, gd, ev_mod))
        reasons[c.item_id] = f"{c.reason}（已自动扣减职业白送 {fq} 件）" if fq > 0 else c.reason
    enforce_two_pass_backpack_cap(cands, buy, reasons, free_t, quest, gd)
    items, cost = [], 0
    for c in cands:
        if (q := buy.get(c.item_id, 0)) > 0:
            p = supply_price(c.item_id, gd, ev_mod)
            items.append(ProvisionItem(item_id=c.item_id, name_zh=supply_name_zh(c.item_id, gd), qty=q, unit_price=p, reason=reasons[c.item_id]))
            cost += q * p
    return ProvisionPlan(total_cost=cost, items=items)


def reserve_provisions_gold(steady_cost: int, budget_cost: int, starting_gold: int, priority_skills_gold: int = 0) -> tuple[int, str]:
    avail, sc, bc, sk = max(0, int(starting_gold)), max(0, int(steady_cost)), max(0, int(budget_cost)), max(0, int(priority_skills_gold))
    if sc + sk <= avail:
        return sc, "steady"
    if bc + sk <= avail:
        return bc, "budget"
    if sc <= avail:
        return sc, "steady"
    return (bc, "budget") if bc <= avail else (avail, "insufficient")
