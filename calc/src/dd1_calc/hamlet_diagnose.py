"""Hero management diagnosis aligned with the unified economic CP-SAT decisions."""

from __future__ import annotations

from dd1_calc.econ_models import CandidateAction, EconSolveResult
from dd1_calc.facility_rules import (
    legal_stress_relief_options,
    locked_legal_relief_buildings,
    relief_activity_name_zh,
)
from dd1_calc.gamedata import GameData
from dd1_calc.models import HeroManagementAdvice, HeroSnapshot, SaveSnapshot
from dd1_calc.roster_rules import (
    HeroInvestmentAssessment,
    affliction_name_zh,
    assess_hero_investment,
    building_name_zh,
)


def _diagnose_starter(hero: HeroSnapshot, aff_zh: str) -> HeroManagementAdvice | None:
    if hero.is_afflicted():
        return HeroManagementAdvice(
            guid=hero.guid, name=hero.name, action="high_stress_caution", estimated_cost=0,
            reason=(
                f"已折磨({aff_zh})（压力 {hero.stress:.0f}），因人手紧缺被迫带病出征；进本会向队友传染加压、"
                "拒奶乱动并面临 200 压心脏病风险，返程后务必送入教堂/酒馆休整 1 周即可解除折磨"
            ),
        )
    if hero.stress >= 80.0:
        return HeroManagementAdvice(
            guid=hero.guid, name=hero.name, action="high_stress_caution", estimated_cost=0,
            reason=(
                f"因本周健康人手紧缺被迫带压出征（压力 {hero.stress:.0f}），副本中极易触发折磨，"
                "请优先走短本并准备应急撤退，返程后立刻减压或换血"
            ),
        )
    return None


def _relief_block_reason(
    hero: HeroSnapshot, snapshot: SaveSnapshot, gamedata: GameData, any_relief_unlocked: bool
) -> str:
    if not any_relief_unlocked:
        return "教堂与酒馆尚未解锁"
    locked_legal = locked_legal_relief_buildings(hero, snapshot, gamedata)
    if locked_legal:
        names = "/".join(building_name_zh(bid, gamedata) for bid in locked_legal)
        return f"受怪癖限制，当前已解锁减压建筑无合法分支（仅可进入尚未解锁的{names}）"
    return "受多重怪癖限制，教堂与酒馆所有减压分支均被禁止（需先在疗养院洗除限制怪癖）"


def _diagnose_scheduled(
    hero: HeroSnapshot,
    act: CandidateAction,
    real_cost: int,
    assess: HeroInvestmentAssessment,
    gamedata: GameData,
    aff_tag: str,
    cure_hint: str,
) -> HeroManagementAdvice:
    perk_note = f"自带优质神癖【{assess.best_good_name}】值得保留培养，" if assess.best_good_name else "已投入培养进度，"
    if act.kind == "stress_relief":
        bid = str(act.metadata.get("building") or "abbey")
        aid = str(act.metadata.get("activity") or "meditation")
        b_zh = building_name_zh(bid, gamedata)
        a_zh = relief_activity_name_zh(bid, aid, gamedata)
        return HeroManagementAdvice(
            guid=hero.guid, name=hero.name, action="stress_relief", estimated_cost=real_cost,
            reason=f"{aff_tag}压力 {hero.stress:.0f}{cure_hint}，{perk_note}本周安排送入{b_zh}（推荐{a_zh}）休整 1 周（预计 {real_cost} 金）",
        )
    q_zh = str(act.metadata.get("quirk_name_zh") or act.title_zh)
    if act.kind == "lock_quirk":
        return HeroManagementAdvice(
            guid=hero.guid, name=hero.name, action="lock_quirk", estimated_cost=real_cost,
            reason=f"主力英雄已近满正癖，本周安排进入疗养院（怪癖科）锁定神癖【{q_zh}】（预计 {real_cost} 金）",
        )
    extra = (
        f"（单周费用 {real_cost} 金；共 {len(assess.quirk_treatments)} 项待清，总康复预估 {assess.quirk_fix_cost} 金）"
        if len(assess.quirk_treatments) > 1
        else f"（预计 {real_cost} 金）"
    )
    if act.kind == "sanitarium_disease":
        return HeroManagementAdvice(
            guid=hero.guid, name=hero.name, action="sanitarium_disease", estimated_cost=real_cost,
            reason=f"主力/潜力英雄染有疾病，本周安排进入疗养院（治病科）治愈【{q_zh}】{extra}",
        )
    return HeroManagementAdvice(
        guid=hero.guid, name=hero.name, action="sanitarium_treatment", estimated_cost=real_cost,
        reason=f"主力/潜力英雄染有恶癖，本周安排进入疗养院（怪癖科）清除【{q_zh}】{extra}",
    )


def _diagnose_unscheduled(
    hero: HeroSnapshot,
    assess: HeroInvestmentAssessment,
    snapshot: SaveSnapshot,
    gamedata: GameData,
    any_relief_unlocked: bool,
    can_sanit: bool,
    aff_tag: str,
    cure_hint: str,
) -> HeroManagementAdvice | None:
    perk_note = f"自带优质神癖【{assess.best_good_name}】值得保留培养，" if assess.best_good_name else "已投入培养进度，"
    hero_can_relief = bool(legal_stress_relief_options(hero, snapshot, gamedata, unlocked_only=True))
    block_reason = "" if hero_can_relief else _relief_block_reason(hero, snapshot, gamedata, any_relief_unlocked)

    if assess.is_dismissible:
        bad_str = "、".join(n for n, _ in assess.bad_quirks[:3])
        bad_note = f" 且染【{bad_str}】" if bad_str else ""
        return HeroManagementAdvice(
            guid=hero.guid, name=hero.name, action="rest_or_dismiss_watch",
            estimated_cost=assess.total_fix_cost,
            reason=(
                f"{aff_tag}压力 {hero.stress:.0f}{bad_note}，{hero.resolve_level} 级新人总康复预估 "
                f"{assess.total_fix_cost} 金，高于驿站马车免费换人成本"
            ),
        )
    if assess.is_afflicted or hero.stress >= 70.0:
        if (not assess.is_keeper) and hero.resolve_level == 0 and not assess.is_afflicted:
            return HeroManagementAdvice(
                guid=hero.guid, name=hero.name, action="idle_rest_watch", estimated_cost=0,
                reason=f"压力 {hero.stress:.0f} 的 0 级白板新人无须抢占减压预算，建议留镇休整或由驿站马车免费替补",
            )
        if not hero_can_relief:
            return HeroManagementAdvice(
                guid=hero.guid, name=hero.name, action="idle_rest_watch", estimated_cost=0,
                reason=f"{aff_tag}压力 {hero.stress:.0f}{cure_hint}，{perk_note}{block_reason}，请先保留在镇上休整，切勿误解雇",
            )
        return HeroManagementAdvice(
            guid=hero.guid, name=hero.name, action="stress_relief", estimated_cost=assess.relief_cost,
            reason=f"{aff_tag}压力 {hero.stress:.0f}{cure_hint}，{perk_note}建议在床位与预算富余时送入教堂/酒馆休整 1 周（预计 {assess.relief_cost} 金）",
        )
    if assess.quirk_treatments and can_sanit and assess.is_keeper:
        top = assess.primary_treatment
        if top is not None:
            if top.is_disease:
                return HeroManagementAdvice(
                    guid=hero.guid, name=hero.name, action="sanitarium_disease", estimated_cost=top.cost,
                    reason=f"主力/潜力英雄染有疾病，后续优先在疗养院（治病科）治愈【{top.name_zh}】（单周费用 {top.cost} 金）",
                )
            return HeroManagementAdvice(
                guid=hero.guid, name=hero.name, action="sanitarium_treatment", estimated_cost=top.cost,
                reason=f"主力/潜力英雄染有恶癖，后续优先在疗养院（怪癖科）清除【{top.name_zh}】（单周费用 {top.cost} 金）",
            )
    if assess.bad_quirks and not can_sanit and assess.is_keeper:
        bad_str = "、".join(n for n, _ in assess.bad_quirks[:3])
        return HeroManagementAdvice(
            guid=hero.guid, name=hero.name, action="idle_rest_watch", estimated_cost=0,
            reason=f"含【{bad_str}】但{perk_note}疗养院尚未解锁，请先保留待解锁后洗癖",
        )
    return None


def diagnose_heroes(
    snapshot: SaveSnapshot,
    gamedata: GameData,
    top_party_guids: set[int],
    *,
    econ_result: EconSolveResult | None = None,
    act_map: dict[str, CandidateAction] | None = None,
    keep_heroes: set[int] | None = None,
) -> tuple[list[HeroManagementAdvice], dict[int, HeroInvestmentAssessment]]:
    """Diagnose roster heroes in lockstep with N_keep and Step-3 CP-SAT facility assignments."""
    bmap = {b.id: b for b in snapshot.buildings}
    any_relief_unlocked = bool(
        (bmap.get("abbey") and bmap["abbey"].unlocked) or (bmap.get("tavern") and bmap["tavern"].unlocked)
    )
    can_sanit = bool(bmap.get("sanitarium") and bmap["sanitarium"].unlocked)
    scheduled_care: dict[int, tuple[CandidateAction, int]] = {}
    if econ_result is not None and act_map is not None:
        for aid in econ_result.selected_actions_by_t.get(0, []):
            ao = act_map.get(aid)
            if ao and ao.hero_guid is not None and ao.kind in ("stress_relief", "sanitarium_quirk", "sanitarium_disease", "lock_quirk"):
                scheduled_care[ao.hero_guid] = (ao, int(econ_result.t0_action_real_costs.get(aid, ao.cost_gold_by_t.get(0, 0))))

    out: list[HeroManagementAdvice] = []
    assessments: dict[int, HeroInvestmentAssessment] = {}
    for h in sorted(snapshot.roster, key=lambda x: x.guid):
        if h.status.lower() not in ("available", "idle", ""):
            continue
        aff_zh = affliction_name_zh(h.affliction_type_id, gamedata)
        if h.guid in top_party_guids:
            if (advice := _diagnose_starter(h, aff_zh)) is not None:
                out.append(advice)
            continue

        assess = assess_hero_investment(h, snapshot, gamedata, keep_heroes=keep_heroes)
        assessments[h.guid] = assess
        aff_tag = f"已折磨({aff_zh})且" if assess.is_afflicted else ""
        cure_hint = "（送入教堂/酒馆休整 1 周即可解除折磨）" if assess.is_afflicted else ""
        if h.guid in scheduled_care:
            ao, real_cost = scheduled_care[h.guid]
            out.append(_diagnose_scheduled(h, ao, real_cost, assess, gamedata, aff_tag, cure_hint))
            continue
        advice = _diagnose_unscheduled(
            h, assess, snapshot, gamedata, any_relief_unlocked, can_sanit, aff_tag, cure_hint
        )
        if advice is not None:
            out.append(advice)
    return out, assessments
