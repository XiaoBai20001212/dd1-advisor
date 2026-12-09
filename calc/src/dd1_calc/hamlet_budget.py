"""Map Step-3 EconSolveResult to BudgetSummary and strictly-ordered 14-matcher ChecklistItems."""

from __future__ import annotations

from dd1_calc.econ_models import CandidateAction, EconExchangePlan, EconProblem, EconSolveResult
from dd1_calc.econ_pricing import upgrade_tree_name_zh
from dd1_calc.facility_rules import (
    FacilityAvailability, building_name_zh, heirloom_name_zh, relief_activity_name_zh,
)
from dd1_calc.gamedata import GameData
from dd1_calc.models import (
    BudgetBreakdown, BudgetSummary, BuildingUpgradeMatcher, BuyNomadTrinketMatcher, ChecklistItem,
    DismissHeroMatcher, EmbarkQuestMatcher, EquipTrinketMatcher, ExchangeHeirloomMatcher,
    HeroManagementAdvice, LockQuirkMatcher, QuestRecommendation, RecruitAdvice, RecruitHeroMatcher,
    SanitariumTreatmentMatcher, SaveSnapshot, StressReliefMatcher, UnlockSkillMatcher,
    UpgradeArmourMatcher, UpgradeSkillMatcher, UpgradeWeaponMatcher, WarningItem,
)
from dd1_calc.roster_rules import HeroInvestmentAssessment

_TRINKET_WARN_12 = "进设施前先卸饰品防丢失"
_LENGTH_ZH = {1: "短本", 2: "中本", 3: "长本", 4: "极长本"}
_QUEST_TYPE_ZH = {
    "cleanse": "清理战斗", "explore": "探索房间", "gather": "收集物品",
    "activate": "激活奇物", "inventory_activate": "激活奇物",
    "kill_boss": "讨伐首领", "plot_quest": "剧情任务",
}
_LOADOUT_ORDER = {
    "upgrade_weapon": 1, "upgrade_armour": 2, "unlock_skill": 3,
    "upgrade_skill": 4, "unlock_camp_skill": 5, "nomad_trinket": 6,
}
_CARE_ORDER = {"sanitarium_quirk": 1, "sanitarium_disease": 2, "lock_quirk": 3, "stress_relief": 4}


def _embark_quest_label(top1: QuestRecommendation, snapshot: SaveSnapshot, gd: GameData) -> str:
    len_zh = _LENGTH_ZH.get(top1.length, f"长度{top1.length}")
    qtype_zh = _QUEST_TYPE_ZH.get(top1.quest_type, top1.quest_type)
    quest = next((q for q in snapshot.quests if q.index == top1.quest_index or q.id == top1.quest_id), None)
    tags: list[str] = []
    if quest is not None:
        if quest.rewards.trinkets:
            tid = quest.rewards.trinkets[0]
            tags.append(gd.tr(f"str_inventory_title_trinket{tid}", tid))
        for hk, cnt in quest.rewards.heirlooms.items():
            if cnt > 0:
                tags.append(f"{cnt}{heirloom_name_zh(hk, gd)}")
                break
        if not tags and quest.rewards.gold > 0:
            tags.append(f"{quest.rewards.gold}金")
    reward_suffix = f"（奖 {' / '.join(tags)}）" if tags else ""
    return f"{top1.dungeon_name_zh} · {len_zh}{qtype_zh}{reward_suffix}"


def _exchange_item(ex: EconExchangePlan, pri: int, gd: GameData) -> ChecklistItem:
    f_zh, t_zh = heirloom_name_zh(ex.from_type, gd), heirloom_name_zh(ex.to_type, gd)
    tf, tt = ex.count * ex.from_amount, ex.count * ex.to_amount
    deps = "、".join(upgrade_tree_name_zh(f"{d.building}.{d.tree}", gd) for d in ex.dependent_upgrades)
    rsn = f"用 {tf} {f_zh} 兑换 {tt} {t_zh}，供给本周建筑升级（{deps}）" if deps else f"按原厂汇率用 {tf} {f_zh} 兑换 {tt} {t_zh}"
    return ChecklistItem(
        id=f"act_exchange_{ex.from_type}_{ex.to_type}",
        action_id=f"exchange_heirloom:{ex.from_type}:{ex.to_type}",
        category="building", priority=pri,
        title=f"传家宝兑换：{tf} {f_zh} -> {tt} {t_zh}（{ex.count} 次）",
        reason=rsn, cost_heirlooms={ex.from_type: tf},
        matcher=ExchangeHeirloomMatcher(
            from_type=ex.from_type, to_type=ex.to_type, target_to_amount=ex.target_to_amount,
            target_building=ex.target_building, target_tree=ex.target_tree, min_level=ex.min_level,
            dependent_upgrades=list(ex.dependent_upgrades),
        ),
    )


def _sanitarium_reason(
    ao: CandidateAction, cost: int, assess: HeroInvestmentAssessment | None,
    avail: FacilityAvailability, gold_pool: int,
) -> str:
    wing = "治病科" if str(ao.metadata.get("activity") or "treatment") == "disease_treatment" else "怪癖科"
    qz = str(ao.metadata.get("quirk_name_zh") or ao.title_zh)
    extra = (
        f"，共 {len(assess.quirk_treatments)} 项待清、总康复预估 {assess.quirk_fix_cost} 金"
        if (assess and len(assess.quirk_treatments) > 1) else ""
    )
    base = f"主力/潜力英雄本周安排进入疗养院（{wing}）清除【{qz}】（单周费用 {cost} 金{extra}）"
    top = assess.primary_treatment if assess else None
    if top is None or top.quirk_id == str(ao.metadata.get("quirk_id") or ""):
        return base
    tw = "治病科" if top.activity_id == "disease_treatment" else "怪癖科"
    full, over = not avail.has_sanitarium_slot(top.activity_id), top.cost > gold_pool
    if full and over:
        return f"{base}；更高优【{top.name_zh}】因{tw}床位已满且超出当前余款（{gold_pool} 金）暂顺延"
    if full:
        return f"{base}；更高优【{top.name_zh}】因{tw}床位已满暂顺延"
    if over:
        return f"{base}；更高优【{top.name_zh}】需 {top.cost} 金，因当前可用余款仅 {gold_pool} 金（优先保障补给与首发预算）暂顺延"
    return f"{base}；更高优【{top.name_zh}】暂顺延至后续周次处理"


def _loadout_item(
    ao: CandidateAction, cost: int, pri: int, snap: SaveSnapshot, gd: GameData, is_free: bool = False
) -> ChecklistItem:
    g = int(ao.hero_guid or 0)
    hn = next((h.name for h in (*snap.roster, *snap.stage_coach_recruits) if h.guid == g), f"#{g}")
    ftag = "使用本周免费升级券，" if (is_free and cost == 0) else ""
    if ao.kind in ("upgrade_weapon", "upgrade_armour"):
        rk, is_w = int(ao.metadata.get("target_rank", 1)), ao.kind == "upgrade_weapon"
        m = UpgradeWeaponMatcher(guid=g, min_rank=rk) if is_w else UpgradeArmourMatcher(guid=g, min_rank=rk)
        return ChecklistItem(
            id=f"act_{'weapon' if is_w else 'armour'}_{g}_{rk}", action_id=ao.action_id,
            category="weapon" if is_w else "armour", priority=pri,
            title=f"铁匠铺锻造：{hn} {'武器' if is_w else '护甲'}升至 Lv{rk + 1}",
            reason=f"{ftag}提升核心战力与生存（费用 {cost} 金）", cost_gold=cost, matcher=m,
        )
    if ao.kind == "unlock_skill":
        sid, sz = str(ao.metadata.get("skill_id", "")), str(ao.metadata.get("skill_name_zh", ""))
        return ChecklistItem(
            id=f"act_unlock_{g}_{sid}", action_id=ao.action_id, category="skill", priority=pri,
            title=f"在公会为 {hn} 解锁技能【{sz or sid}】", reason=f"{ftag}补齐本周首发站位关键战斗技能",
            cost_gold=cost, matcher=UnlockSkillMatcher(guid=g, skill_id=sid),
        )
    if ao.kind == "upgrade_skill":
        sid, sz = str(ao.metadata.get("skill_id", "")), str(ao.metadata.get("skill_name_zh", ""))
        lv = int(ao.metadata.get("target_lv", 1))
        return ChecklistItem(
            id=f"act_upskill_{g}_{sid}_{lv}", action_id=ao.action_id, category="skill", priority=pri,
            title=f"在公会升级 {hn} 技能【{sz or sid}】至 Lv{lv + 1}",
            reason=f"{ftag}提升核心技能命中与控场（费用 {cost} 金）", cost_gold=cost,
            matcher=UpgradeSkillMatcher(guid=g, skill_id=sid, min_level=lv),
        )
    if ao.kind == "unlock_camp_skill":
        sid, sz = str(ao.metadata.get("skill_id", "")), str(ao.metadata.get("skill_name_zh", ""))
        return ChecklistItem(
            id=f"act_camp_{g}_{sid}", action_id=ao.action_id, category="skill", priority=pri,
            title=f"在生存大师为 {hn} 解锁扎营技【{sz or sid}】",
            reason=f"{ftag}补齐中长本防夜袭底线（费用 {cost} 金）", cost_gold=cost,
            matcher=UnlockSkillMatcher(guid=g, skill_id=sid),
        )
    tid = str(ao.metadata.get("trinket_id") or ao.action_id.partition(":")[2])
    tz = str(ao.metadata.get("trinket_name_zh") or gd.tr(f"str_inventory_title_trinket{tid}", tid))
    return ChecklistItem(
        id=f"act_nomad_{tid}", action_id=ao.action_id, category="trinket", priority=pri,
        title=f"游牧民货车购买饰品【{tz}】", reason=f"高性价比稀缺强力装（实付 {cost:,} 金）", cost_gold=cost,
        matcher=BuyNomadTrinketMatcher(trinket_id=tid, min_owned_total=int(ao.metadata.get("owned_before", 0)) + 1),
    )


def _add_equip_items(cl: list[ChecklistItem], top1: QuestRecommendation | None, snap: SaveSnapshot, pri: int) -> int:
    if top1 is None:
        return pri
    rmap = {h.guid: h for h in snap.roster}
    rem: dict[str, int] = {}
    for s in snap.trinket_storage:
        if s.count > 0:
            rem[s.id] = rem.get(s.id, 0) + int(s.count)
    for m in top1.party:
        cur = set(rmap[m.hero_guid].trinkets) if m.hero_guid in rmap else set()
        for tr in m.recommended_trinkets:
            if tr.id in cur:
                continue
            if rem.get(tr.id, 0) > 0:
                rem[tr.id] -= 1
                rsn = "提升本周主力阵容命中/速度/生存收益且全局唯一不冲突"
            else:
                ws = [h.name for h in snap.roster if h.is_living() and h.guid != m.hero_guid and tr.id in h.trinkets]
                rsn = (
                    f"提升本周主力阵容关键收益（当前正由【{'、'.join(ws[:2])}】穿戴，可一键卸下后装备）"
                    if ws else "提升本周主力阵容关键收益（如饰品正由其他在编英雄穿戴，可一键卸下后装备）"
                )
            cl.append(ChecklistItem(
                id=f"act_equip_{m.hero_guid}_{tr.id}", action_id=None, category="trinket", priority=pri,
                title=f"为 {m.name} 装备饰品【{tr.name_zh}】", reason=rsn,
                matcher=EquipTrinketMatcher(guid=m.hero_guid, trinket_id=tr.id),
            ))
            pri += 1
    return pri


def _care_item(
    ao: CandidateAction, cost: int, pri: int, snap: SaveSnapshot, gd: GameData,
    assessments: dict[int, HeroInvestmentAssessment], avail: FacilityAvailability, gold_pool: int,
) -> ChecklistItem:
    g = int(ao.hero_guid or 0)
    hero = next((h for h in snap.roster if h.guid == g), None)
    hn = hero.name if hero else f"#{g}"
    if ao.kind == "stress_relief":
        bid, aid = str(ao.metadata.get("building") or "abbey"), str(ao.metadata.get("activity") or "meditation")
        bz, az = building_name_zh(bid, gd), relief_activity_name_zh(bid, aid, gd)
        tip = f"；{_TRINKET_WARN_12}" if (ao.metadata.get("has_trinkets") or (hero and hero.trinkets)) else ""
        cure = "（休整 1 周即 100% 解除折磨）" if ao.metadata.get("is_afflicted") else ""
        return ChecklistItem(
            id=f"act_relief_{g}", action_id=ao.action_id, category="stress_relief", priority=pri,
            title=f"安排 {hn} 进入{bz}（推荐{az}）休整",
            reason=f"推荐前往{bz}·{az}{cure}（预计 {cost} 金；进教堂/酒馆任一合法房间均可完成休整{tip}）",
            cost_gold=cost, matcher=StressReliefMatcher(guid=g, expected_activity=None),
        )
    if ao.kind == "lock_quirk":
        qid, qz = str(ao.metadata.get("quirk_id", "")), str(ao.metadata.get("quirk_name_zh", ""))
        return ChecklistItem(
            id=f"act_lock_{g}_{qid}", action_id=ao.action_id, category="sanitarium", priority=pri,
            title=f"安排 {hn} 进入疗养院（怪癖科）锁定神癖【{qz or qid}】",
            reason=f"防止满 5 条正面怪癖后核心神癖被顶掉（费用 {cost} 金）", cost_gold=cost,
            matcher=LockQuirkMatcher(guid=g, quirk_id=qid, expected_activity="treatment"),
        )
    act = str(ao.metadata.get("activity") or "treatment")
    wing = "治病科" if act == "disease_treatment" else "怪癖科"
    qz = str(ao.metadata.get("quirk_name_zh") or ao.title_zh)
    return ChecklistItem(
        id=f"act_sanitarium_{g}", action_id=ao.action_id, category="sanitarium", priority=pri,
        title=f"安排 {hn} 进入疗养院（{wing}）清除【{qz}】",
        reason=_sanitarium_reason(ao, cost, assessments.get(g), avail, gold_pool),
        cost_gold=cost, matcher=SanitariumTreatmentMatcher(guid=g, expected_activity=act),
    )


def _building_item(
    ao: CandidateAction, cost: int, pri: int, bmap: dict[str, object], is_free: bool, gd: GameData
) -> ChecklistItem:
    bid, tree, mlv = str(ao.metadata.get("building", "")), str(ao.metadata.get("tree", "")), int(ao.metadata.get("min_level", 1))
    b_obj = bmap.get(bid)
    bz = building_name_zh(bid, gd, getattr(b_obj, "name_zh", "") if b_obj else "")
    tz = upgrade_tree_name_zh(f"{bid}.{tree}", gd)
    if is_free:
        hc: dict[str, int] = {}
        rsn = "使用本周免费升级券（免传家宝），提升庄园长期产出与上限"
    else:
        hc = {k: int(v) for k, v in ao.cost_resources.items() if k != "gold" and v > 0}
        hd = " + ".join(f"{v} {heirloom_name_zh(k, gd)}" for k, v in hc.items())
        rsn = f"消耗 {hd}，提升庄园长期产出与上限" if hd else "本周免传家宝升级窗口"
    return ChecklistItem(
        id=f"act_upgrade_{bid}_{tree}_{mlv}", action_id=ao.action_id, category="building", priority=pri,
        title=f"升级{bz}：{tz}（Lv {mlv - 1} -> {mlv}）", reason=rsn, cost_gold=cost, cost_heirlooms=hc,
        matcher=BuildingUpgradeMatcher(building=bid, tree=tree, min_level=mlv),
    )


def assemble_budget_and_checklist_from_econ(
    snapshot: SaveSnapshot, top1: QuestRecommendation | None, econ_problem: EconProblem,
    econ_result: EconSolveResult, recruits: list[RecruitAdvice], hero_mgmt: list[HeroManagementAdvice],
    assessments: dict[int, HeroInvestmentAssessment], gamedata: GameData,
) -> tuple[BudgetSummary, list[ChecklistItem], list[WarningItem]]:
    """Convert EconSolveResult into BudgetSummary and strictly-ordered 14-matcher ChecklistItems."""
    act_map = {a.action_id: a for a in econ_problem.actions}
    t0 = [act_map[aid] for aid in econ_result.selected_actions_by_t.get(0, []) if aid in act_map]
    rc, free_set = econ_result.t0_action_real_costs, set(econ_result.t0_free_actions)
    rec_m, hm_m = {r.guid: r for r in recruits}, {m.guid: m for m in hero_mgmt}
    rmap, bmap = {h.guid: h for h in snapshot.roster}, {b.id: b for b in snapshot.buildings}
    avail = FacilityAvailability(snapshot, gamedata)
    chosen_r = next((r for r in econ_problem.routes if r.route_id == econ_result.selected_route_id), None)
    prov_g = int(chosen_r.provision_gold) if (chosen_r is not None and top1 is not None) else 0
    gold_pool = max(0, int(snapshot.wallet.gold) - prov_g)

    cl: list[ChecklistItem] = []
    pri = 1
    for ao in sorted((a for a in t0 if a.kind == "dismiss"), key=lambda a: int(a.hero_guid or 0)):
        g = int(ao.hero_guid or 0)
        cl.append(ChecklistItem(
            id=f"act_dismiss_{g}", action_id=ao.action_id, category="roster", priority=pri,
            title=f"解雇高康复成本低级新人 {rmap[g].name if g in rmap else f'#{g}'} 以腾出名册空位",
            reason=hm_m[g].reason if g in hm_m else "总康复成本高于马车免费换人成本",
            matcher=DismissHeroMatcher(guid=g),
        ))
        pri += 1
    for ex in econ_result.exchanges_by_t.get(0, []):
        cl.append(_exchange_item(ex, pri, gamedata))
        pri += 1
    for ao in sorted(
        (a for a in t0 if a.kind == "building_upgrade"),
        key=lambda a: (str(a.metadata.get("building", "")), str(a.metadata.get("tree", "")), int(a.metadata.get("min_level", 1))),
    ):
        cl.append(_building_item(ao, int(rc.get(ao.action_id, 0)), pri, bmap, ao.action_id in free_set, gamedata))
        pri += 1
    for ao in sorted((a for a in t0 if a.kind == "recruit"), key=lambda a: int(a.hero_guid or 0)):
        g, rec = int(ao.hero_guid or 0), rec_m.get(int(ao.hero_guid or 0))
        cl.append(ChecklistItem(
            id=f"act_recruit_{g}", action_id=ao.action_id, category="recruit", priority=pri,
            title=f"从驿站马车招募：{rec.name if rec else ao.title_zh}" + (f"（{rec.class_name_zh}）" if rec else ""),
            reason="；".join(rec.reasons[:2]) if rec else "补充健康战力与终局梯队",
            matcher=RecruitHeroMatcher(guid=g),
        ))
        pri += 1
    for ao in sorted(
        (a for a in t0 if a.kind in _LOADOUT_ORDER),
        key=lambda a: (_LOADOUT_ORDER[a.kind], int(a.hero_guid or 0), a.action_id),
    ):
        cl.append(_loadout_item(ao, int(rc.get(ao.action_id, 0)), pri, snapshot, gamedata, ao.action_id in free_set))
        pri += 1
    pri = _add_equip_items(cl, top1, snapshot, pri)
    for ao in sorted(
        (a for a in t0 if a.kind in _CARE_ORDER),
        key=lambda a: (_CARE_ORDER[a.kind], int(a.hero_guid or 0), a.action_id),
    ):
        cl.append(_care_item(ao, int(rc.get(ao.action_id, 0)), pri, snapshot, gamedata, assessments, avail, gold_pool))
        pri += 1
    if top1 is not None:
        _, _, tier = (econ_result.selected_route_id or "").rpartition(":")
        tier_note = (
            "（精简生存档补给，优先保现金底线）" if tier == "budget"
            else ("（零补给应急兜底档，高风险请谨慎撤退）" if tier == "fallback" else "（稳健奇物盈利档补给）")
        )
        cl.append(ChecklistItem(
            id=f"act_embark_{top1.quest_id}", action_id=None, category="quest", priority=pri,
            title=f"采购补给并出发：{_embark_quest_label(top1, snapshot, gamedata)}",
            reason=f"按推荐 4-1 站位编队出发，补给预算 {prov_g} 金{tier_note}",
            cost_gold=prov_g, matcher=EmbarkQuestMatcher(quest_id=top1.quest_id),
        ))

    sg = sum(
        int(rc.get(a.action_id, 0))
        for a in t0 if a.kind in ("upgrade_weapon", "upgrade_armour", "unlock_skill", "upgrade_skill", "unlock_camp_skill")
    )
    ss = sum(int(rc.get(a.action_id, 0)) for a in t0 if a.kind in _CARE_ORDER)
    nt = sum(int(rc.get(a.action_id, 0)) for a in t0 if a.kind == "nomad_trinket")
    start_g, planned = int(snapshot.wallet.gold), sg + ss + nt + prov_g
    proj_net = int(round(top1.physics_metrics.expected_net_cashflow)) if top1 is not None else int(econ_result.projected_net_cashflow)
    budget = BudgetSummary(
        starting_gold=start_g, planned_spend=planned, remaining_gold=start_g - planned,
        fiscal_stage=econ_result.fiscal_stage, fiscal_stage_zh=econ_result.fiscal_stage_zh,
        cash_buffer_target=econ_result.cash_buffer_target, projected_net_cashflow=proj_net,
        breakdown=BudgetBreakdown(skills_gear=sg, sanitarium_stress=ss, nomad_trinkets=nt, provisions=prov_g),
        deferred_or_skipped=list(econ_result.deferred_or_skipped[:3]),
    )
    return budget, cl, []
