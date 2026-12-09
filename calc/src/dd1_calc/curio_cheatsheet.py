"""Data-driven regional curio cheatsheet and recursive loot-table EV evaluator."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from dd1_calc.gamedata import CurioDef, CurioItemInteraction, GameData, LootTableDef
from dd1_calc.models import CurioAvoidTip, CurioBarehandTip, CurioCheatsheet, CurioItemTip
from dd1_calc.quest_geometry import curio_region_for_dungeon

_EXCLUDED_IDS: frozenset[str] = frozenset({"incursion_knapsack", "goal_strongbox", "thanks_chest"})
_DEFAULT_HEIRLOOM_GOLD: dict[str, float] = {"bust": 240.0, "deed": 240.0, "portrait": 400.0, "crest": 120.0}
_TRAP_TRACKERS: frozenset[str] = frozenset({"stress", "quirk_neg", "debuff", "summon"})
_BUFF_TRACKERS: frozenset[str] = frozenset({"buff", "heal_stress", "heal_gen", "torch_up", "scouting"})
_BUFF_VAL_MAP: dict[str, tuple[float, str]] = {
    "buff": (650.0, "稳定获得强力正面增益"), "heal_stress": (600.0, "稳定大幅减压"),
    "scouting": (550.0, "必定触发地牢侦察"), "heal_gen": (500.0, "稳定恢复生命与减压"),
    "torch_up": (300.0, "大幅恢复火把光照"),
}


def _build_loot_base(gd: GameData) -> tuple[Mapping[tuple[str, int, str], LootTableDef], Mapping[str, float], float, dict[tuple[str, int, str], float]]:
    index: dict[tuple[str, int, str], LootTableDef] = {}
    for lt in gd.loot_tables:
        index.setdefault((lt.id, int(lt.difficulty), lt.dungeon.lower().strip()), lt)
    buckets: dict[str, list[float]] = {}
    for t in gd.trinkets.values():
        if t.rarity and t.rarity != "kickstarter":
            buckets.setdefault(t.rarity, []).append(float(t.price) * 0.15)
    tr_means = {r: (sum(vs) / len(vs) if vs else 400.0) for r, vs in buckets.items()}
    pdef = gd.supplies.get("provision") or gd.supplies.get("")
    prov_price = float(pdef.purchase_gold_value) if pdef and pdef.purchase_gold_value > 0 else 75.0
    return MappingProxyType(index), MappingProxyType(tr_means), prov_price, {}

@dataclass
class LootEvalContext:
    """Reusable per-call index and memoization table for recursive loot EV queries."""
    index: Mapping[tuple[str, int, str], LootTableDef]
    trinket_means: Mapping[str, float]
    prov_price: float
    heirloom_values: dict[str, float] = field(default_factory=lambda: dict(_DEFAULT_HEIRLOOM_GOLD))
    memo: dict[tuple[str, int, str], float] = field(default_factory=dict)

    @classmethod
    def from_gamedata(cls, gd: GameData, heirloom_values: dict[str, float] | None = None) -> LootEvalContext:
        ck = ("loot_ctx_base", len(gd.loot_tables), len(gd.trinkets), len(gd.supplies))
        index, tr_means, prov_price, shared_memo = gd.cached(ck, lambda: _build_loot_base(gd))
        hv = dict(_DEFAULT_HEIRLOOM_GOLD) if heirloom_values is None else dict(heirloom_values)
        return cls(index, tr_means, prov_price, hv, shared_memo if heirloom_values is None else {})

@dataclass(frozen=True, slots=True)
class InteractionValuation:
    item_id: str
    tier: int
    ev_gold: float
    is_purge_negative: bool
    summary: str

def _norm_reg(s: str) -> str:
    return s.strip().lower().replace(" ", "").replace("_", "")

def is_curio_in_region(curio: CurioDef, dungeon: str) -> tuple[bool, bool]:
    """Return (included, is_regional) using shared quest_geometry region mapping."""
    cid = curio.id
    if cid.startswith("tutorial_") or cid.endswith("_tutorial") or curio.display_name.lower().startswith("tutorial ") or cid in _EXCLUDED_IDS:
        return False, False
    reg = _norm_reg(curio.region)
    return (True, False) if reg in ("all", "") else ((reg in (_norm_reg(curio_region_for_dungeon(dungeon)), _norm_reg(dungeon))), True)

def curio_display_name_zh(curio: CurioDef, gamedata: GameData) -> str:
    """Resolve official Chinese curio name from Rust single-source curio.name_zh."""
    if curio.name_zh and not curio.name_zh.isascii():
        return curio.name_zh
    tr_key = f"str_curio_title_{curio.id}"
    tr_val = gamedata.tr(tr_key, "")
    return tr_val if (tr_val and tr_val != tr_key and not tr_val.isascii()) else (curio.name_zh or curio.display_name or curio.id)

def _lookup_loot_table(table_id: str, difficulty: int, dng: str, ctx: LootEvalContext) -> LootTableDef | None:
    for key in ((table_id, difficulty, dng), (table_id, difficulty, ""), (table_id, 0, "")):
        if key in ctx.index:
            return ctx.index[key]
    cands = sorted((lt for (tid, _d, dn), lt in ctx.index.items() if tid == table_id and dn in (dng, "")), key=lambda x: (abs(int(x.difficulty) - difficulty), 0 if x.dungeon.lower() == dng else 1))
    return cands[0] if cands else None


def _eval_loot_table_gold(
    table_id: str, gamedata: GameData, difficulty: int, dng: str,
    ev_ctx: LootEvalContext, visiting: frozenset[str], depth: int,
) -> tuple[float, bool]:
    if not table_id:
        return 0.0, False
    if depth > 8 or table_id in visiting:
        return 0.0, True
    ck = (table_id, difficulty, dng)
    if ck in ev_ctx.memo:
        return ev_ctx.memo[ck], False
    tbl = _lookup_loot_table(table_id, difficulty, dng, ev_ctx)
    tot_w = sum(max(0.0, float(e.chances)) for e in tbl.entries) if tbl else 0.0
    if tbl is None or tot_w <= 1e-9:
        ev_ctx.memo[ck] = 0.0
        return 0.0, False
    ev, truncated, nxt_v = 0.0, False, visiting | {table_id}
    for e in tbl.entries:
        p = max(0.0, float(e.chances)) / tot_w
        if p <= 0.0:
            continue
        et, d = e.entry_type.lower(), e.data
        if et == "item":
            iid, amt, it = str(d.get("id", "")), float(d.get("amount", 1) or 1), str(d.get("type", "")).lower()
            sup = gamedata.supplies.get(iid)
            sup_v = max(float(sup.sell_gold_value), float(sup.purchase_gold_value) * 0.5) if sup else 0.0
            unit = 1.0 if it == "gold" else (ev_ctx.heirloom_values.get(iid, 120.0) if it == "heirloom" else (ev_ctx.prov_price if it == "provision" else sup_v))
            ev += p * amt * unit
        elif et == "trinket":
            ev += p * max(300.0, ev_ctx.trinket_means.get(str(d.get("rarity", "common")), 400.0) * 2.0)
        elif et == "table":
            sub_ev, sub_trunc = _eval_loot_table_gold(str(d.get("table", "")), gamedata, difficulty, dng, ev_ctx, nxt_v, depth + 1)
            ev, truncated = ev + p * sub_ev, truncated or sub_trunc
    if not truncated:
        ev_ctx.memo[ck] = ev
    return ev, truncated


def expected_loot_table_gold(
    table_id: str, gamedata: GameData, difficulty: int = 1, dungeon: str = "",
    heirloom_values: dict[str, float] | None = None, *,
    ctx: LootEvalContext | None = None, _visiting: frozenset[str] = frozenset(), _depth: int = 0,
) -> float:
    """Recursively evaluate expected gold value of a DD1 loot table with cycle & depth guards."""
    ev_ctx = ctx if ctx is not None else LootEvalContext.from_gamedata(gamedata, heirloom_values)
    return _eval_loot_table_gold(table_id, gamedata, difficulty, dungeon.lower().strip(), ev_ctx, _visiting, _depth)[0]

def _is_negative_effect(eff_name: str, gd: GameData) -> bool:
    eff = gd.effects.get(eff_name)
    if eff is not None:
        crt = (eff.curio_result_type or "").lower()
        if crt == "negative" or bool(eff.disease):
            return True
        if (eff.stress_amount or 0.0) > 0.0 or (eff.dot_stress or 0) > 0 or (eff.dot_bleed or 0) > 0 or (eff.dot_poison or 0) > 0 or (eff.torch_delta or 0) < 0:
            return True
        if crt == "positive":
            return False
    low = eff_name.lower()
    return False if any(k in low for k in ("buff", "heal", "light")) else (not eff_name or any(k in low for k in ("stress", "bleed", "blight", "darkness", "debuff", "curse")))

def estimate_curio_barehand_ev(
    curio: CurioDef, gd: GameData, difficulty: int = 1, dungeon: str = "",
    purge_gold: float = 1500.0, *, ctx: LootEvalContext | None = None,
) -> tuple[float, float, float]:
    """Return (barehand_baseline_ev_gold, neg_prob, disease_prob) from barehand_outcomes."""
    ev_ctx = ctx if ctx is not None else LootEvalContext.from_gamedata(gd)
    ev, neg_p, dis_p = 0.0, 0.0, 0.0
    for o in curio.barehand_outcomes:
        ch, rt, res = max(0.0, float(o.chance)), o.result_type.lower(), o.results
        if rt == "loot":
            ev += ch * ((sum(expected_loot_table_gold(r.value, gd, difficulty, dungeon, ctx=ev_ctx) for r in res) / len(res)) if res else 350.0)
        elif rt == "disease":
            neg_p, dis_p, ev = neg_p + ch, dis_p + ch, ev - ch * 750.0
        elif rt in ("purge", "scouting"):
            ev += ch * (purge_gold if rt == "purge" else 300.0)
        elif rt == "quirk":
            nf = (sum(1 for r in res if r.value.lower() != "positive" and not (gd.quirks.get(r.value) and gd.quirks[r.value].is_positive)) / len(res)) if res else 1.0
            neg_p, ev = neg_p + ch * nf, ev + ch * ((1.0 - nf) * 500.0 - nf * 900.0)
        elif rt == "effect":
            nf = (sum(1 for r in res if _is_negative_effect(r.value, gd)) / len(res)) if res else 1.0
            df = (sum(1 for r in res if gd.effects.get(r.value) and gd.effects[r.value].disease) / len(res)) if res else 0.0
            neg_p, dis_p, ev = neg_p + ch * nf, dis_p + ch * df, ev + ch * ((1.0 - nf) * 250.0 - nf * 450.0)
    return max(0.0, ev), neg_p, dis_p

def estimate_curio_interaction_ev(
    inter: CurioItemInteraction, gd: GameData, difficulty: int = 1, dungeon: str = "",
    purge_gold: float = 2500.0, *, ctx: LootEvalContext | None = None,
) -> InteractionValuation | None:
    """Classify and value a beneficial curio item interaction (None if harmful/destructive)."""
    rt, tk = inter.result_type.lower(), inter.tracker_id.lower()
    if rt == "summon" or tk in _TRAP_TRACKERS or tk == "nothing" or "stress" in inter.notes.lower():
        return None
    if rt == "purge" and (tk == "purge_neg" or any("negative" in r.value.lower() for r in inter.results)):
        return InteractionValuation(inter.item_id, 1, purge_gold, True, "100% 清除 1 条负面怪癖")
    if rt == "loot":
        ev_ctx = ctx if ctx is not None else LootEvalContext.from_gamedata(gd)
        val = sum(expected_loot_table_gold(r.value, gd, difficulty, dungeon, ctx=ev_ctx) * max(1.0, float(r.weight_or_draws)) for r in inter.results) if inter.results else 600.0
        return InteractionValuation(inter.item_id, 2, val, False, "稳定高收益战利品（规避陷阱）")
    if rt == "quirk" and (tk == "quirk_pos" or any("positive" in r.value.lower() for r in inter.results)):
        return InteractionValuation(inter.item_id, 3, 1200.0, False, "100% 获得正面怪癖")
    if rt in ("effect", "buff", "scouting") and (tk in _BUFF_TRACKERS or not tk):
        if rt == "effect" and inter.results and all(_is_negative_effect(r.value, gd) for r in inter.results):
            return None
        ev_v, desc = _BUFF_VAL_MAP.get("scouting" if rt == "scouting" else (tk or "buff"), (500.0, "稳定正面收益"))
        return InteractionValuation(inter.item_id, 4, ev_v, False, desc)
    return None

def _rank_must_use(curio: CurioDef, cz: str, gd: GameData, diff: int, dng: str, names: dict[str, str], ctx: LootEvalContext) -> tuple[tuple[int, float, str], CurioItemTip] | None:
    recs = {r.item_id: r for r in curio.recommended_interactions}
    vals = [v for i in curio.item_interactions if (v := estimate_curio_interaction_ev(i, gd, diff, dng, ctx=ctx)) is not None]
    if not vals and curio.recommended_interactions:
        vals = [InteractionValuation(r.item_id, 2, 700.0, False, r.effect_summary) for r in curio.recommended_interactions]
    if not vals:
        return None
    vals.sort(key=lambda v: (v.tier, -v.ev_gold, v.item_id))
    pri = vals[0]
    p_rec = recs.get(pri.item_id)
    p_zh = (p_rec.item_name_zh if p_rec and p_rec.item_name_zh else None) or names.get(pri.item_id, pri.item_id)
    eff = (p_rec.effect_summary if p_rec and p_rec.effect_summary else None) or pri.summary
    alts = list(dict.fromkeys(((recs[a.item_id].item_name_zh if a.item_id in recs and recs[a.item_id].item_name_zh else None) or names.get(a.item_id, a.item_id)) for a in vals[1:] if a.item_id != pri.item_id))
    return (pri.tier, -pri.ev_gold, curio.id), CurioItemTip(curio_zh=cz, item_zh=f"{p_zh}（次选：{'/'.join(alts)}）" if alts else p_zh, effect=eff)


def _rank_avoid(curio: CurioDef, cz: str, neg_p: float, dis_p: float, names: dict[str, str]) -> tuple[tuple[int, float, str], CurioAvoidTip] | None:
    items: list[tuple[int, float, str]] = []
    for w in curio.warnings:
        t, s = ((1, 1000.0) if ("召唤" in w or "高危警告" in w) else (1, 900.0) if ("严禁" in w or "+100" in w) else (1, 800.0) if "避坑警告" in w else (3, 100.0) if "损毁" in w else (2, max(40.0, neg_p * 100.0 + dis_p * 60.0)))
        items.append((t, s, w))
    if not curio.warnings:
        for i in curio.item_interactions:
            rt, tk, iz = i.result_type.lower(), i.tracker_id.lower(), names.get(i.item_id, i.item_id)
            if rt == "summon" or tk == "summon":
                items.append((1, 1000.0, f"高危警告：严禁随意使用{iz}，会直接召唤强力 Boss！"))
            elif tk in ("stress", "quirk_neg", "debuff") or "stress" in i.notes.lower():
                items.append((1, 900.0, f"严禁使用{iz}：触发高额压力或负面惩罚！"))
            elif tk == "nothing":
                items.append((3, 100.0, f"注意：使用{iz}存在损毁战利品/空手风险，优先使用更稳妥道具。"))
        if neg_p + 1e-6 >= 0.40 or dis_p + 1e-6 >= 0.25:
            items.append((2, neg_p * 100.0 + dis_p * 60.0, f"徒手高危（负面概率约 {int(round(neg_p * 100))}%），无对应道具建议跳过"))
    if not items:
        return None
    best_t, best_s = min((t, -s) for t, s, _ in items)
    msgs = list(dict.fromkeys(m for _, _, m in items if m))
    return (best_t, best_s, curio.id), CurioAvoidTip(curio_zh=cz, warning="；".join(msgs))

def build_curio_cheatsheet(
    dungeon: str, gamedata: GameData, supply_name_zh: dict[str, str] | None = None, difficulty: int = 1,
) -> CurioCheatsheet:
    """Build deduplicated, value-ranked curio cheatsheet directly from gamedata.curios."""
    if not gamedata.curios:
        return CurioCheatsheet()
    names = supply_name_zh or {}
    ck = ("curio_cheatsheet", len(gamedata.curios), len(gamedata.loot_tables), len(gamedata.trinkets), dungeon.lower().strip(), int(difficulty), tuple(sorted(names.items())))

    def _build() -> CurioCheatsheet:
        ctx = LootEvalContext.from_gamedata(gamedata)
        must_r, safe_r, avoid_r = [], [], []
        for c in gamedata.curios.values():
            inc, is_reg = is_curio_in_region(c, dungeon)
            if not inc:
                continue
            cz = curio_display_name_zh(c, gamedata)
            bh_ev, neg_p, dis_p = estimate_curio_barehand_ev(c, gamedata, difficulty, dungeon, ctx=ctx)
            if (m := _rank_must_use(c, cz, gamedata, difficulty, dungeon, names, ctx)) is not None:
                must_r.append(m)
            if (c.barehand_risk == "safe" and (bool(c.barehand_outcomes) or not cz.isascii())) or (not c.barehand_risk and bool(c.barehand_outcomes) and neg_p <= 0.05 and bh_ev > 0.0):
                safe_r.append(((0 if is_reg else 1, -bh_ev, c.id), CurioBarehandTip(curio_zh=cz, effect=c.barehand_summary or "徒手安全（稳定正收益，无陷阱风险）")))
            if (a := _rank_avoid(c, cz, neg_p, dis_p, names)) is not None:
                avoid_r.append(a)
        return CurioCheatsheet(must_use_item=[t for _, t in sorted(must_r, key=lambda x: x[0])[:8]], safe_barehand=[t for _, t in sorted(safe_r, key=lambda x: x[0])[:6]], avoid=[t for _, t in sorted(avoid_r, key=lambda x: x[0])[:8]])

    return gamedata.cached(ck, _build).model_copy(deep=True)
