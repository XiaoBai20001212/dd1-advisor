"""Clean Hamlet planning facade uniting 3-horizon advice with Step-3 unified economic CP-SAT."""

from __future__ import annotations

from dd1_calc.econ_models import EconProblem, EconSolveResult, RouteEconCandidate
from dd1_calc.econ_pricing import building_tree_level, unmet_building_prerequisites, upgrade_tree_name_zh
from dd1_calc.econ_solver import build_economic_problem_from_snapshot, solve_economy
from dd1_calc.econ_valuation import derive_role_class_sets, evaluate_building_upgrade_ev
from dd1_calc.gamedata import GameData
from dd1_calc.hamlet_budget import assemble_budget_and_checklist_from_econ
from dd1_calc.hamlet_diagnose import diagnose_heroes
from dd1_calc.models import (
    BudgetSummary, BuildingPriorityAdvice, ChecklistItem, EndgameRosterTracker, HamletAdvice,
    HeroSnapshot, HistoryPoint, HorizonWarning, QuestRecommendation, RecruitAdvice, RoleGap,
    SaveSnapshot, ScenarioConstraints, WarningItem,
)
from dd1_calc.roster_rules import building_name_zh, heirloom_name_zh
from dd1_calc.scoring import score_quirk

ENDGAME_ROLE_DEFS: list[tuple[str, set[str], int, str]] = [
    ("主奶位（修女/神秘）", {"vestal", "occultist", "flagellant"}, 4, "极暗地牢 4 队各需 1 名主力奶妈"),
    ("守护位（老兵/训犬，DD2 与狼王刚需）", {"man_at_arms", "houndmaster"}, 2, "DD2 仅 3 护符必须 1 人守护，第 40 周狼王需老兵守炸弹"),
    ("后排打击与控制位", {"plague_doctor", "arbalest", "musketeer", "grave_robber", "highwayman", "hellion", "bounty_hunter"}, 6, "DD3 需首回合秒杀 4 号位白细胞"),
    ("灵动/舞步前排位", {"highwayman", "crusader", "jester", "grave_robber", "shieldbreaker", "man_at_arms"}, 4, "DD1 防打乱阵型与高机动输出刚需"),
]
_ENDGAME_SLOT_PRIORITY = (1, 0, 2, 3)
_CORE_BUILDINGS: frozenset[str] = frozenset({"stage_coach", "blacksmith", "guild", "sanitarium"})
_UNLOCK_TIPS = {
    "abbey": "请留存雕像",
    "tavern": "请留存画像",
    "guild": "请预留画像与纹章",
    "blacksmith": "请预留地契与纹章",
    "sanitarium": "请预留雕像与纹章",
    "camping_trainer": "提升任意区域至 2 级解锁",
}


def _living_roster(snap: SaveSnapshot) -> list[HeroSnapshot]:
    return [h for h in snap.roster if h.is_living()]


def _bipartite_role_counts(living: list[HeroSnapshot]) -> list[int]:
    slot_roles = [r for r in _ENDGAME_SLOT_PRIORITY for _ in range(ENDGAME_ROLE_DEFS[r][2])]
    heroes = sorted(living, key=lambda h: (-h.resolve_level, h.guid))
    matched = [-1] * len(slot_roles)

    def _aug(hi: int, vis: set[int]) -> bool:
        cls = heroes[hi].hero_class
        for si, ri in enumerate(slot_roles):
            if si not in vis and cls in ENDGAME_ROLE_DEFS[ri][1]:
                vis.add(si)
                if matched[si] == -1 or _aug(matched[si], vis):
                    matched[si] = hi
                    return True
        return False

    for hi in range(len(heroes)):
        _aug(hi, set())
    counts = [0] * len(ENDGAME_ROLE_DEFS)
    for si, hi in enumerate(matched):
        if hi != -1:
            counts[slot_roles[si]] += 1
    return counts


def build_endgame_tracker(snapshot: SaveSnapshot) -> EndgameRosterTracker:
    living = _living_roster(snapshot)
    matched = _bipartite_role_counts(living)
    is_rad = snapshot.game_mode.lower().strip() == "radiant"
    gaps = [RoleGap(role=n, current=matched[i], target=t, note=nt) for i, (n, _, t, nt) in enumerate(ENDGAME_ROLE_DEFS)]
    return EndgameRosterTracker(
        target_lv6_count=16,
        current_lv5_plus=sum(1 for h in living if h.resolve_level >= 5),
        never_again_enforced=not is_rad,
        recommended_core_count=12 if is_rad else 16,
        role_gaps=gaps,
    )


def build_past_trend(snapshot: SaveSnapshot, history: list[HistoryPoint], gamedata: GameData | None = None) -> str:
    living = _living_roster(snapshot)
    cur_s = sum(h.stress for h in living) / len(living) if living else 0.0
    if not history:
        return f"第 {snapshot.week} 周：当前金币 {snapshot.wallet.gold:,}，存活名册 {len(living)} 人，全队平均压力 {cur_s:.1f}。"
    prev = sorted(history, key=lambda p: p.week)[-1]
    w = snapshot.wallet
    wm = {"deed": w.deed, "portrait": w.portrait, "bust": w.bust, "crest": w.crest}
    hd = [
        f"{heirloom_name_zh(k, gamedata)} {wm[k] - int(prev.heirlooms.get(k, 0)):+d}"
        for k in ("deed", "portrait", "bust", "crest")
        if wm[k] - int(prev.heirlooms.get(k, 0)) != 0
    ]
    ds = cur_s - prev.avg_stress
    sn = (
        f"全队平均压力从 {prev.avg_stress:.1f} 飙升至 {cur_s:.1f}，本周首要目标是安全减压/换血。"
        if ds >= 20.0
        else f"全队平均压力 {prev.avg_stress:.1f} -> {cur_s:.1f}（{ds:+.1f}）。"
    )
    return f"第 {prev.week} 周 -> 第 {snapshot.week} 周：金币 {w.gold - prev.gold:+,}，{'、'.join(hd) if hd else '传家宝持平'}；{sn}"


def build_horizon_warnings(snapshot: SaveSnapshot, gamedata: GameData, tracker: EndgameRosterTracker) -> list[HorizonWarning]:
    warns: list[HorizonWarning] = []
    bmap, max_dlv = {b.id: b for b in snapshot.buildings}, max(snapshot.dungeon_levels.values(), default=0)
    for bid, tip in _UNLOCK_TIPS.items():
        if ((bs := bmap.get(bid)) and bs.unlocked) or (bd := gamedata.buildings.get(bid)) is None:
            continue
        lbl = building_name_zh(bid, gamedata, bs.name_zh if bs else "")
        if bd.required_quests_finished > 0 and 0 < (rem := bd.required_quests_finished - snapshot.total_quests_finished) <= 2:
            warns.append(HorizonWarning(
                horizon="short_term", severity="warn", title=f"再完成 {rem} 局解锁{lbl}",
                detail=f"当前已完成 {snapshot.total_quests_finished} 局，满 {bd.required_quests_finished} 局解锁{lbl}，{tip}。",
            ))
        elif bd.required_highest_dungeon_level > 0 and 0 < (bd.required_highest_dungeon_level - max_dlv) <= 1:
            warns.append(HorizonWarning(
                horizon="short_term", severity="info",
                title=f"任意区域升至 {bd.required_highest_dungeon_level} 级将解锁{lbl}",
                detail=f"当前最高区域等级 {max_dlv}，{tip}。",
            ))
    living = _living_roster(snapshot)
    m2, m3, m5 = (gamedata.activity_cost_multiplier(lv, snapshot.game_mode) for lv in (2, 3, 5))
    hike = int(round((m3 / max(0.01, m2) - 1.0) * 100))
    for h in living:
        if h.resolve_level == 2 and h.xp_to_next <= 3:
            warns.append(HorizonWarning(
                horizon="mid_term", severity="warn", title=f"{h.name} 即将升 3 级（跨老兵档且疗养/减压涨价 {hike}%）",
                detail=f"升至 3 级后标准难度无法再进学徒本，且服务费从 {m2:.2g}x 涨至 {m3:.2g}x，如需洗恶癖请趁 2 级完成。",
            ))
        elif h.resolve_level == 4 and h.xp_to_next <= 4:
            warns.append(HorizonWarning(
                horizon="mid_term", severity="warn", title=f"{h.name} 即将升 5 级（跨冠军档且服务费涨至 {m5:.2g}x）",
                detail="升至 5 级后将跨入冠军本门槛，请提前备好 4 级武器护甲与满级技能。",
            ))
    ev = gamedata.town_events.get("plot_quest_town_invasion_0")
    vw = ev.minimum_week if (ev and ev.minimum_week > 0) else 40
    if snapshot.week >= max(1, vw - 4):
        has_g = any(h.hero_class == "man_at_arms" and h.resolve_level >= 4 for h in living)
        active = any("town_invasion" in q.id.lower() or "vvulf" in q.id.lower() for q in snapshot.quests)
        guard_txt = "已备好高等级老兵守护炸弹。" if has_g else "尚未练出高等级老兵（守护炸弹刚需），请尽快拉练！"
        warns.append(HorizonWarning(
            horizon="long_term", severity="danger" if (active or snapshot.week >= vw) else "warn",
            title="狼王正在入侵城镇！" if active else f"狼王入侵持续预警（第 {vw} 周窗口起）",
            detail=f"第 {vw} 周起且拥有 ≥4 名 5 级英雄随时可能触发狼王突袭（直至击败为止）；当前 5 级以上 {tracker.current_lv5_plus}/4，{guard_txt}",
        ))
    return warns


def _has_pending_core_upgrades(snapshot: SaveSnapshot, gamedata: GameData) -> bool:
    for tid in gamedata.building_upgrades:
        bid, _, tree = tid.partition(".")
        if bid in _CORE_BUILDINGS:
            utree = gamedata.effective_building_upgrade(tid, snapshot.game_mode)
            if utree and building_tree_level(snapshot, bid, tree) < len(utree.tiers):
                return True
    return False


def _remaining_after_t0(
    snapshot: SaveSnapshot, gamedata: GameData, wm: dict[str, int], sel0: set[str], free0: set[str]
) -> dict[str, int]:
    rem = dict(wm)
    for tid in sorted(gamedata.building_upgrades):
        bid, _, tree = tid.partition(".")
        utree, cur = gamedata.effective_building_upgrade(tid, snapshot.game_mode), building_tree_level(snapshot, bid, tree)
        if utree and 0 <= cur < len(utree.tiers):
            tier = utree.tiers[cur]
            aid = f"building_upgrade:{tid}:{tier.code}"
            if aid in sel0 and aid not in free0:
                for rk, amt in tier.costs.items():
                    rem[rk] = max(0, rem.get(rk, 0) - int(amt))
    return rem


def _plan_building_upgrades(
    snapshot: SaveSnapshot, gamedata: GameData, econ_res: EconSolveResult | None = None
) -> list[BuildingPriorityAdvice]:
    """Rank unlocked building upgrades bound to Step-3 CP-SAT; never push rejected low-priority buildings."""
    bmap, w = {b.id: b for b in snapshot.buildings}, snapshot.wallet
    wm = {"gold": w.gold, "bust": w.bust, "portrait": w.portrait, "deed": w.deed, "crest": w.crest}
    sel0 = set(econ_res.selected_actions_by_t.get(0, [])) if econ_res else set()
    sel_fut = (set(econ_res.selected_actions_by_t.get(1, [])) | set(econ_res.selected_actions_by_t.get(2, []))) if econ_res else set()
    free0 = set(econ_res.t0_free_actions) if econ_res else set()
    core_pending = _has_pending_core_upgrades(snapshot, gamedata)
    locked_core = [building_name_zh(b, gamedata) for b in ("blacksmith", "guild", "sanitarium") if not (bmap.get(b) and bmap[b].unlocked)]
    rem = _remaining_after_t0(snapshot, gamedata, wm, sel0, free0)

    rows: list[tuple[int, float, BuildingPriorityAdvice]] = []
    for tid in sorted(gamedata.building_upgrades):
        bid, _, tree = tid.partition(".")
        if not ((bs := bmap.get(bid)) and bs.unlocked):
            continue
        utree, cur = gamedata.effective_building_upgrade(tid, snapshot.game_mode), building_tree_level(snapshot, bid, tree)
        if not utree or not (0 <= cur < len(utree.tiers)) or unmet_building_prerequisites(tid, utree.tiers[cur].code, snapshot, gamedata):
            continue
        tier = utree.tiers[cur]
        aid = f"building_upgrade:{tid}:{tier.code}"
        is_core, now, fut, is_free = bid in _CORE_BUILDINGS, aid in sel0, aid in sel_fut, aid in free0
        if econ_res is not None and (not is_core) and (not now) and (not fut) and core_pending:
            continue
        hc = {k: int(v) for k, v in tier.costs.items() if k != "gold" and v > 0}
        raw_aff = all(wm.get(k, 0) >= v for k, v in hc.items()) and wm["gold"] >= int(tier.costs.get("gold", 0))
        post_aff = all(rem.get(k, 0) >= v for k, v in hc.items()) and rem["gold"] >= int(tier.costs.get("gold", 0))
        e0, ew = evaluate_building_upgrade_ev(tid, cur + 1, snapshot, gamedata=gamedata)
        if now:
            bucket, aff_out, hc_out = 3, True, ({} if is_free else hc)
            rsn = "使用本周免费升级券（免传家宝），优先提升庄园长期产出与上限" if is_free else "本周经济规划优先升级，立即提升庄园长期收益"
        elif is_core:
            bucket, hc_out, aff_out = (2 if fut else 1), hc, (post_aff if econ_res is not None else raw_aff)
            if fut:
                rsn = "后续周次核心基建计划，请留存传家宝供给后续推进"
            elif aff_out and not locked_core:
                rsn = "核心基建传家宝充足，建议按序优先推进"
            elif locked_core:
                rsn = f"建议优先预留传家宝给待解锁的{'/'.join(locked_core)}与核心马车升级"
            else:
                rsn = "后续核心升级目标，建议预留对应传家宝"
        else:
            bucket, aff_out, hc_out = 0, (post_aff if fut else False), hc
            rsn = "核心基建规划已满足，可按经济计划择机升级" if fut else "非核心减压/商业建筑，建议核心基建齐备后再按需升级"
        rows.append((
            bucket, e0 + ew * 10.0,
            BuildingPriorityAdvice(
                building_id=bid, tree=tree, name_zh=upgrade_tree_name_zh(tid, gamedata),
                cost_heirlooms=hc_out, affordable_now=aff_out, reason=rsn,
            ),
        ))
    rows.sort(key=lambda r: (-r[0], -r[1], r[2].building_id, r[2].tree))
    return [item for _, _, item in rows[:6]]


def _score_recruits(snap: SaveSnapshot, gd: GameData, tracker: EndgameRosterTracker, coach_g: set[int]) -> list[RecruitAdvice]:
    roles = derive_role_class_sets(gd)
    healthy = sum(1 for h in snap.roster if h.status.lower() in ("available", "idle", "") and h.stress < 75.0)
    out: list[RecruitAdvice] = []
    for rec in sorted(snap.stage_coach_recruits, key=lambda r: r.guid):
        score, rsns, is_h = 52.0, [], rec.hero_class in roles["main_healer"]
        for q in rec.quirks:
            qs, _, _ = score_quirk(q, gd, hero_stress=rec.stress, is_healer=is_h, hero_class=rec.hero_class)
            score += qs * 1.4
            qn = q.name_zh or gd.tr(f"str_quirk_name_{q.id}", q.id)
            if qs >= 4.0:
                rsns.append(f"自带优质正面怪癖【{qn}】")
            elif qs <= -5.0:
                rsns.append(f"注意恶劣负面怪癖【{qn}】")
        for (rn, clss, tgt, _), gap in zip(ENDGAME_ROLE_DEFS, tracker.role_gaps):
            if rec.hero_class in clss and gap.current < tgt:
                score += 10.0 * ((tgt - gap.current) / float(tgt)) + (5.0 if ("守护位" in rn and gap.current == 0) else 0.0)
                rsns.append(f"补齐终局缺口：{rn}（当前 {gap.current}/{tgt}）")
                break
        if healthy < 4:
            score, rsns = score + 14.0, [*rsns, "本周健康可用人手不足 4 人，急需零压力即战力"]
        if rec.guid in coach_g:
            score, rsns = score + 8.0, [*rsns, "已入选本周推荐首发阵容"]
        sc = round(min(100.0, max(5.0, score)), 1)
        vd = "强烈推荐招募" if sc >= 74.0 else ("推荐招募" if sc >= 58.0 else ("可作备选" if sc >= 44.0 else "暂不推荐"))
        tone = "safe" if sc >= 74.0 else ("accent" if sc >= 58.0 else "warn")
        cls_zh = rec.class_name_zh or gd.tr(f"hero_class_name_{rec.hero_class}", rec.hero_class)
        out.append(RecruitAdvice(
            guid=rec.guid, name=rec.name, class_name_zh=cls_zh, score=sc,
            verdict=vd, verdict_tone=tone, reasons=rsns or ["标准白板胚子，按需补充名册"],
        ))
    out.sort(key=lambda a: (-a.score, a.guid))
    return out


def build_hamlet_and_budget(
    snapshot: SaveSnapshot, history: list[HistoryPoint], recommendations: list[QuestRecommendation],
    gamedata: GameData, constraints: ScenarioConstraints | None = None, *,
    econ_problem: EconProblem | None = None, econ_result: EconSolveResult | None = None,
) -> tuple[HamletAdvice, BudgetSummary, list[ChecklistItem], list[WarningItem]]:
    """Assemble 3-horizon Hamlet advice, BudgetSummary, and Checklist bound to Step-3 CP-SAT."""
    top1 = recommendations[0] if recommendations else None
    if econ_problem is None or econ_result is None:
        routes = [RouteEconCandidate(
            route_id=f"route:{top1.quest_index}:0:steady", quest_index=top1.quest_index, quest_id=top1.quest_id,
            party_guids=tuple(m.hero_guid for m in top1.party),
            coach_recruit_guids=tuple(m.hero_guid for m in top1.party if m.is_recruit_from_coach),
            provision_gold=int(top1.physics_metrics.expected_provision_cost),
            expected_raw_inflow=float(top1.physics_metrics.expected_gross_loot),
            expected_repair_cost=float(top1.physics_metrics.expected_repair_cost),
        )] if top1 is not None else []
        econ_problem = build_economic_problem_from_snapshot(snapshot, gamedata, routes, constraints=constraints)
        econ_result = solve_economy(econ_problem, gamedata.heirloom_exchanges, constraints=constraints)

    tracker = build_endgame_tracker(snapshot)
    top_g = {m.hero_guid for m in top1.party} if top1 else set()
    coach_g = {m.hero_guid for m in top1.party if m.is_recruit_from_coach} if top1 else set()
    recruits = _score_recruits(snapshot, gamedata, tracker, coach_g)
    keep_s = set(constraints.keep_heroes) if constraints else set()
    hero_mgmt, assessments = diagnose_heroes(
        snapshot, gamedata, top_g, econ_result=econ_result,
        act_map={a.action_id: a for a in econ_problem.actions}, keep_heroes=keep_s,
    )
    budget, checklist, b_warns = assemble_budget_and_checklist_from_econ(
        snapshot, top1, econ_problem, econ_result, recruits, hero_mgmt, assessments, gamedata
    )
    advice = HamletAdvice(
        recruits=recruits, hero_management=hero_mgmt,
        building_priorities=_plan_building_upgrades(snapshot, gamedata, econ_result),
        nomad_trinket_advice=list(econ_result.nomad_trinket_advice[:3]),
        horizon_warnings=build_horizon_warnings(snapshot, gamedata, tracker),
        endgame_roster_tracker=tracker, past_trend_summary=build_past_trend(snapshot, history, gamedata),
    )
    return advice, budget, checklist, [*b_warns, *econ_result.warnings]
