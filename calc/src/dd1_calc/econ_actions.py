"""Snapshot-to-EconProblem action pool builder for the H=3 unified economic CP-SAT solver."""

from __future__ import annotations

from dd1_calc import econ_models as em, econ_pricing as ep, econ_valuation as ev
from dd1_calc.facility_rules import sanitarium_disease_cost, sanitarium_quirk_cost
from dd1_calc.gamedata import GameData
from dd1_calc.models import HeroSnapshot, SaveSnapshot, ScenarioConstraints
from dd1_calc.roster_rules import HeroInvestmentAssessment, assess_hero_investment


def _tier_code_for_rank(gd: GameData, tree_id: str, rank_1based: int, mode: str) -> str:
    utree = gd.effective_building_upgrade(tree_id, mode)
    if utree and 1 <= rank_1based <= len(utree.tiers) and utree.tiers[rank_1based - 1].code:
        return utree.tiers[rank_1based - 1].code
    return chr(ord("a") + max(0, rank_1based - 1))


def _effective_max_quest_diff(snap: SaveSnapshot) -> int:
    lv5_plus = sum(1 for h in snap.roster if h.is_living() and h.resolve_level >= 5)
    diffs = [q.difficulty for q in snap.quests if q.dungeon.lower() != "darkestdungeon" or lv5_plus >= 4]
    return max(diffs, default=1)


def _select_primary_starters(
    snap: SaveSnapshot, routes: list[em.RouteEconCandidate], pin_heroes: set[int]
) -> set[int]:
    """Identify immediate starters from top route only, excluding high-stress rehab candidates."""
    if not routes:
        return set(pin_heroes)
    best_r = max(
        routes,
        key=lambda r: (
            r.expected_raw_inflow - r.provision_gold - r.expected_repair_cost
            + r.expected_assets_value - r.level_cliff_cost - r.expected_tail_loss
        ),
    )
    rmap = {h.guid: h for h in snap.roster if h.is_living()}
    starters: set[int] = set(pin_heroes)
    for guid in best_r.party_guids:
        hero = rmap.get(guid)
        if hero is None or guid in pin_heroes or ((not hero.is_afflicted()) and hero.stress < 75.0):
            starters.add(guid)
    return starters


def _stress_relief_ev(
    h: HeroSnapshot, aid: str, ev_m: ep.TownEventModifiers,
    assess: HeroInvestmentAssessment, allow_dismiss: bool, has_healthy_backup: bool = False,
) -> tuple[float, float, float]:
    if not assess.is_keeper:
        if h.is_afflicted() and h.resolve_level >= 1 and not allow_dismiss:
            return (1550.0, 1550.0, 80.0)
        cap = 400.0 if allow_dismiss else 550.0
        val = min(cap, max(120.0, assess.keep_ceiling * (0.25 if allow_dismiss else 0.45)))
        return (val, val, 0.0)
    if h.is_afflicted():
        base = round(1700.0 + min(1000.0, max(0.0, assess.n_keep) * 0.25), 1)
        return (base, base, round(760.0 + h.resolve_level * 90.0, 1))
    urg = max(0.0, min(1.0, (h.stress - 65.0) / 25.0))
    eff_keep = max(0.0, assess.n_keep) + max(0.0, assess.keep_ceiling - assess.n_keep) * 0.45
    backup_m = 0.45 if has_healthy_backup else 1.0
    tot_val = ((1000.0 + 1300.0 * urg) + min(3400.0, eff_keep * (0.35 + 0.35 * urg) + h.resolve_level * 140.0)) * backup_m
    mult0 = ev_m.in_activity_stress_mult.get(aid, 1.0) / max(1.0, 0.7 + 0.3 * ev_m.idle_stress_heal_mult)
    return (round(tot_val * 0.15 * mult0, 1), round(tot_val * 0.15, 1), round(tot_val * 0.85 / 3.0, 1))


def _stress_relief_actions(
    h: HeroSnapshot, snap: SaveSnapshot, gd: GameData, ev_m: ep.TownEventModifiers,
    assess: HeroInvestmentAssessment, caps: dict[str, int], staffed: dict[str, int],
    expandable: set[str], allow_dismiss: bool, pinned_actions: set[str],
) -> list[em.CandidateAction]:
    if not (h.is_afflicted() or h.stress >= 65.0):
        return []
    has_backup = any(
        o.guid != h.guid and o.hero_class == h.hero_class and (not o.is_afflicted()) and o.stress < 50.0
        and o.is_living() and o.status.lower() in ("available", "idle", "")
        and (o.resolve_level >= h.resolve_level or h.resolve_level <= 1)
        for o in (*snap.roster, *snap.stage_coach_recruits)
    )
    c0_m = {(b, a): c for b, a, c in ep.event_legal_relief_options(h, snap, gd, ev_m, t=0)}
    c1_m = {(b, a): c for b, a, c in ep.event_legal_relief_options(h, snap, gd, ev_m, t=1)}
    pairs = sorted(dict.fromkeys([*c0_m, *c1_m]), key=lambda ba: (c0_m.get(ba, c1_m.get(ba, 9999)), ba[0], ba[1]))
    out: list[em.CandidateAction] = []
    for bid, aid in pairs:
        slot, aid_full = f"{bid}:{aid}", f"stress_relief:{h.guid}:{bid}:{aid}"
        can_t0 = (bid, aid) in c0_m and ((caps.get(slot, 0) - staffed.get(slot, 0) > 0) or slot in expandable or aid_full in pinned_actions)
        wks = tuple(t for t in (0, 1, 2) if (t == 0 and can_t0) or (t >= 1 and (bid, aid) in c1_m))
        if not wks:
            continue
        c0 = c0_m.get((bid, aid), c1_m.get((bid, aid), 1000))
        c12 = c1_m.get((bid, aid), c0)
        e0, e12, ew = _stress_relief_ev(h, aid, ev_m, assess, allow_dismiss, has_backup)
        out.append(em.CandidateAction(
            action_id=aid_full, kind="stress_relief", title_zh=f"{h.name}进{ep.town_activity_name_zh(aid, gd)}减压",
            allowed_weeks=wks, cost_gold_by_t={t: (c0 if t == 0 else c12) for t in wks},
            ev_once_by_t={t: (e0 if t == 0 else e12) for t in wks}, ev_per_wk_by_t={t: ew for t in wks},
            eff_weeks=3.0, immediate_benefit=True, hero_guid=h.guid, facility_slot=slot,
            metadata={"building": bid, "activity": aid, "has_trinkets": bool(h.trinkets), "is_afflicted": h.is_afflicted()},
        ))
    return out


def _sanitarium_extra_actions(
    h: HeroSnapshot, snap: SaveSnapshot, gd: GameData, ev_m: ep.TownEventModifiers, rlv: dict[int, int],
    wks: tuple[int, ...], w_life: float, cap_wk: float, assess: HeroInvestmentAssessment, roles: dict[str, set[str]],
) -> list[em.CandidateAction]:
    out: list[em.CandidateAction] = []
    if dis := [q for q in h.quirks if q.is_disease]:
        d0, dz = dis[0], dis[0].name_zh or gd.tr(f"str_quirk_name_{dis[0].id}", dis[0].id)
        ew_d = min(cap_wk, 260.0 * (1.0 + max(0, len(dis) - 1) * ep.sanitarium_disease_cure_all_chance(snap, gd))) if assess.is_keeper else min(cap_wk, 80.0)
        out.append(em.CandidateAction(
            action_id=f"sanitarium_disease:{h.guid}:{d0.id}", kind="sanitarium_disease", title_zh=f"{h.name}治愈【{dz}】",
            allowed_weeks=wks,
            cost_gold_by_t={t: ep.effective_activity_cost(sanitarium_disease_cost(rlv[t], snap, gd), "disease_treatment", t, ev_m) for t in wks},
            ev_per_wk_by_t={t: round(ew_d, 1) for t in wks}, eff_weeks=w_life, hero_guid=h.guid,
            facility_slot="sanitarium:disease_treatment", discount_tree_id="sanitarium.disease_quirk_cost",
            discount_step_gold_by_t=ep.discount_step_gold_for_action("sanitarium_disease", snap, gd, resolve_levels_by_t=rlv, events=ev_m),
            metadata={"quirk_id": d0.id, "quirk_name_zh": dz, "is_locked": False, "is_disease": True, "activity": "disease_treatment"},
        ))
    pos = [
        (ev.quirk_weekly_gold_value(q.id, h.hero_class, gd, roles), q)
        for q in h.quirks if q.is_positive and not q.is_locked and ev.quirk_weekly_gold_value(q.id, h.hero_class, gd, roles) >= 260.0
    ]
    if assess.is_keeper and pos and sum(1 for q in h.quirks if q.is_positive) >= 4:
        pv, pq = sorted(pos, key=lambda row: (-row[0], row[1].id))[0]
        pz = pq.name_zh or gd.tr(f"str_quirk_name_{pq.id}", pq.id)
        out.append(em.CandidateAction(
            action_id=f"lock_quirk:{h.guid}:{pq.id}", kind="lock_quirk", title_zh=f"{h.name}锁定神癖【{pz}】",
            allowed_weeks=wks,
            cost_gold_by_t={t: ep.effective_activity_cost(ep.sanitarium_lock_positive_cost(rlv[t], snap, gd), "treatment", t, ev_m) for t in wks},
            ev_per_wk_by_t={t: round(pv * 0.45, 1) for t in wks}, eff_weeks=w_life, hero_guid=h.guid,
            facility_slot="sanitarium:treatment", discount_tree_id="sanitarium.cost",
            discount_step_gold_by_t=ep.discount_step_gold_for_action("lock_quirk", snap, gd, resolve_levels_by_t=rlv, events=ev_m),
            metadata={"quirk_id": pq.id, "quirk_name_zh": pz, "activity": "treatment"},
        ))
    return out


def _sanitarium_actions(
    h: HeroSnapshot, snap: SaveSnapshot, gd: GameData, ev_m: ep.TownEventModifiers,
    rlv: dict[int, int], w_life: float, assess: HeroInvestmentAssessment, roles: dict[str, set[str]],
) -> list[em.CandidateAction]:
    san_wk = ep.building_unlock_week("sanitarium", snap, gd)
    if san_wk > 2:
        return []
    wks, out = tuple(range(san_wk, 3)), []
    cap_wk = 9999.0 if assess.is_keeper else (assess.keep_ceiling / max(1.0, w_life))
    neg = sorted(
        ((abs(ev.quirk_weekly_gold_value(q.id, h.hero_class, gd, roles)) + (500.0 if q.is_locked else 0.0), q)
         for q in h.quirks if ev.is_actionable_negative_quirk(q, h.hero_class, gd, roles)),
        key=lambda row: (-row[0], row[1].id),
    )
    for _, q in neg[:4]:
        qz = q.name_zh or gd.tr(f"str_quirk_name_{q.id}", q.id)
        ew_r = abs(ev.quirk_weekly_gold_value(q.id, h.hero_class, gd, roles))
        ew = min(cap_wk, max(180.0, ew_r)) if assess.is_keeper else min(cap_wk, ew_r * 0.4)
        cliff = 0.0 if (q.is_locked or not assess.is_keeper) else ev.quirk_lock_cliff_weekly(h.resolve_level, snap, gd)
        out.append(em.CandidateAction(
            action_id=f"sanitarium_quirk:{h.guid}:{q.id}", kind="sanitarium_quirk", title_zh=f"{h.name}洗除【{qz}】",
            allowed_weeks=wks,
            cost_gold_by_t={t: ep.effective_activity_cost(sanitarium_quirk_cost(rlv[t], q.is_locked, snap, gd), "treatment", t, ev_m) for t in wks},
            ev_once_by_t={t: (cliff if t == 0 else 0.0) for t in wks}, ev_per_wk_by_t={t: round(ew, 1) for t in wks},
            tail_per_wk_by_t={t: (50.0 if assess.is_keeper else 0.0) for t in wks}, eff_weeks=w_life,
            hero_guid=h.guid, facility_slot="sanitarium:treatment", discount_tree_id="sanitarium.cost",
            discount_step_gold_by_t=ep.discount_step_gold_for_action("sanitarium_quirk", snap, gd, resolve_levels_by_t=rlv, is_locked=q.is_locked, events=ev_m),
            is_notable=(san_wk == 0) and assess.is_keeper and (q.is_locked or ew_r >= 350.0),
            metadata={"quirk_id": q.id, "quirk_name_zh": qz, "is_locked": q.is_locked, "is_disease": False, "activity": "treatment"},
        ))
    out.extend(_sanitarium_extra_actions(h, snap, gd, ev_m, rlv, wks, w_life, cap_wk, assess, roles))
    return out


def _req_unlock_actions(
    h: HeroSnapshot, snap: SaveSnapshot, gd: GameData, rlv: dict[int, int],
    req_unlocks: set[str], w_life: float, from_coach: bool,
) -> list[em.CandidateAction]:
    out, gld_wk = [], ep.building_unlock_week("guild", snap, gd)
    if gld_wk > 2 or h.hero_class not in gd.heroes:
        return out
    cpre = (f"recruit:{h.guid}",) if from_coach else ()
    for rid in sorted(req_unlocks):
        if not rid.startswith(f"unlock_skill:{h.guid}:"):
            continue
        sid = rid.split(":", 2)[2]
        if sid not in gd.heroes[h.hero_class].combat_skills or sid in h.unlocked_combat_skills:
            continue
        cu, wks = ep.hero_skill_upgrade_cost(h.hero_class, sid, 0, snap, gd), ((0,) if from_coach else tuple(range(gld_wk, 3)))
        sz = gd.tr(f"combat_skill_name_{h.hero_class}_{sid}", sid)
        out.append(em.CandidateAction(
            action_id=rid, kind="unlock_skill", title_zh=f"{h.name}解锁技能【{sz}】", allowed_weeks=wks,
            cost_gold_by_t={t: cu for t in wks}, ev_per_wk_by_t={t: 0.0 for t in wks}, eff_weeks=w_life,
            hero_guid=h.guid, discount_tree_id="guild.cost", prerequisites=cpre,
            discount_step_gold_by_t=ep.discount_step_gold_for_action("unlock_skill", snap, gd, hero_class=h.hero_class, skill_id=sid, target_rank=0, resolve_levels_by_t=rlv),
            metadata={"skill_id": sid, "skill_name_zh": sz},
        ))
    return out


def _gear_upgrade_actions(
    h: HeroSnapshot, snap: SaveSnapshot, gd: GameData, rlv: dict[int, int], starter: bool,
    max_q_diff: int, w_life: float, v_reset: float, pins: set[str], allow_spec: bool, ftags: dict[str, int],
) -> list[em.CandidateAction]:
    out, bs_wk = [], ep.building_unlock_week("blacksmith", snap, gd)
    for slot, cur, fn in (("weapon", h.weapon_rank, ev.weapon_upgrade_weekly_ev), ("armour", h.armour_rank, ev.armour_upgrade_weekly_ev)):
        nxt, aid = cur + 1, f"upgrade_{slot}:{h.guid}:{cur + 1}"
        is_pin = aid in pins
        if not allow_spec and not is_pin and not ftags.get(slot):
            continue
        min_wk = bs_wk if (starter or is_pin or ftags.get(slot)) else max(bs_wk, 1)
        wks = tuple(t for t in range(min_wk, 3) if ep.hero_can_upgrade_rank(h.resolve_level, nxt, t, starter)) if (min_wk <= 2 and nxt <= 4) else ()
        if wks and gd.effective_hero_upgrade(f"{h.hero_class}.{slot}", snap.game_mode) is not None:
            cg, (ew, tw) = ep.hero_gear_upgrade_cost(h.hero_class, slot, nxt, snap, gd), fn(h.hero_class, cur, nxt, gd, max_q_diff, v_reset)
            req = () if ep.building_tree_level(snap, "blacksmith", slot) >= nxt else (f"building_upgrade:blacksmith.{slot}:{_tier_code_for_rank(gd, f'blacksmith.{slot}', nxt, snap.game_mode)}",)
            out.append(em.CandidateAction(
                action_id=aid, kind=f"upgrade_{slot}", title_zh=f"{h.name}升Lv{nxt + 1}{'武器' if slot == 'weapon' else '护甲'}",
                allowed_weeks=wks, cost_gold_by_t={t: cg for t in wks}, ev_per_wk_by_t={t: ew for t in wks},
                tail_per_wk_by_t={t: tw for t in wks}, eff_weeks=w_life, immediate_benefit=starter, hero_guid=h.guid,
                discount_tree_id="blacksmith.cost", free_tag=slot, prerequisites=req, is_notable=(nxt >= 3),
                discount_step_gold_by_t=ep.discount_step_gold_for_action(f"upgrade_{slot}", snap, gd, hero_class=h.hero_class, target_rank=nxt, resolve_levels_by_t=rlv),
                metadata={"target_rank": nxt},
            ))
    return out


def _skill_and_camp_actions(
    h: HeroSnapshot, snap: SaveSnapshot, gd: GameData, rlv: dict[int, int], starter: bool,
    max_q_diff: int, w_life: float, v_reset: float, pins: set[str], allow_spec: bool, allow_camp: bool,
) -> list[em.CandidateAction]:
    out, gld_wk = [], ep.building_unlock_week("guild", snap, gd)
    if gld_wk <= 2 and h.hero_class in gd.heroes:
        for sid in list(dict.fromkeys([*h.selected_combat_skills, *h.unlocked_combat_skills]))[:4]:
            if sid not in gd.heroes[h.hero_class].combat_skills:
                continue
            cur_lv, nxt = int(h.combat_skill_levels.get(sid, 0)), int(h.combat_skill_levels.get(sid, 0)) + 1
            aid_s = f"upgrade_skill:{h.guid}:{sid}:{nxt}"
            is_pin = aid_s in pins
            if not allow_spec and not is_pin:
                continue
            min_wk = gld_wk if (starter or is_pin) else max(gld_wk, 1)
            wks = tuple(t for t in range(min_wk, 3) if ep.hero_can_upgrade_rank(h.resolve_level, nxt, t, starter)) if (min_wk <= 2 and nxt <= 4) else ()
            if wks and gd.effective_hero_upgrade(f"{h.hero_class}.{sid}", snap.game_mode) is not None:
                cs = ep.hero_skill_upgrade_cost(h.hero_class, sid, nxt, snap, gd)
                ew_s, tw_s = ev.skill_upgrade_weekly_ev(h.hero_class, sid, cur_lv, nxt, gd, max_q_diff, v_reset)
                req = () if ep.building_tree_level(snap, "guild", "skill_levels") >= nxt else (f"building_upgrade:guild.skill_levels:{_tier_code_for_rank(gd, 'guild.skill_levels', nxt, snap.game_mode)}",)
                sz = gd.tr(f"combat_skill_name_{h.hero_class}_{sid}", sid)
                out.append(em.CandidateAction(
                    action_id=aid_s, kind="upgrade_skill", title_zh=f"{h.name}升【{sz}】至Lv{nxt + 1}",
                    allowed_weeks=wks, cost_gold_by_t={t: cs for t in wks}, ev_per_wk_by_t={t: ew_s for t in wks},
                    tail_per_wk_by_t={t: tw_s for t in wks}, eff_weeks=w_life, immediate_benefit=starter, hero_guid=h.guid,
                    discount_tree_id="guild.cost", prerequisites=req, is_notable=(nxt >= 3),
                    discount_step_gold_by_t=ep.discount_step_gold_for_action("upgrade_skill", snap, gd, hero_class=h.hero_class, skill_id=sid, target_rank=nxt, resolve_levels_by_t=rlv),
                    metadata={"skill_id": sid, "skill_name_zh": sz, "target_lv": nxt},
                ))
    if ep.building_unlock_week("camping_trainer", snap, gd) == 0 and h.resolve_level >= 1:
        for cid, cdef in gd.camping_skills.items():
            if not (cdef.prevents_ambush and (not cdef.hero_classes or h.hero_class in cdef.hero_classes)):
                continue
            if cid in h.unlocked_camping_skills:
                break
            aid_c = f"unlock_camp_skill:{h.guid}:{cid}"
            if allow_camp or aid_c in pins:
                cc, cz = ep.camping_skill_unlock_cost(cid, snap, gd), gd.tr(f"camping_skill_name_{cid}", cid)
                out.append(em.CandidateAction(
                    action_id=aid_c, kind="unlock_camp_skill", title_zh=f"{h.name}解锁防夜袭扎营技【{cz}】",
                    allowed_weeks=(0, 1, 2), cost_gold_by_t={0: cc, 1: cc, 2: cc}, ev_per_wk_by_t={0: 140.0, 1: 140.0, 2: 140.0},
                    eff_weeks=w_life, immediate_benefit=starter, hero_guid=h.guid, discount_tree_id="camping_trainer.cost",
                    metadata={"skill_id": cid, "skill_name_zh": cz},
                ))
            break
    return out


def _select_camp_unlock_guids(
    snap: SaveSnapshot, gd: GameData, primary_starters: set[int], assessments: dict[int, HeroInvestmentAssessment]
) -> set[int]:
    """Limit anti-ambush camping skill unlocks to actual roster/party deficit (max 1 per primary party)."""
    living = [h for h in snap.roster if h.is_living()]
    has_anti = {h.guid for h in living if any(gd.camping_skills.get(c) and gd.camping_skills[c].prevents_ambush for c in h.unlocked_camping_skills)}
    deficit = max(0, (1 if len(living) < 10 else (2 if len(living) < 18 else 3)) - len(has_anti))
    if deficit == 0:
        return set()
    cands = sorted(
        (h for h in living if h.guid not in has_anti and h.status.lower() != "staffed" and h.resolve_level >= 1
         and assessments[h.guid].is_keeper and not assessments[h.guid].is_dismissible
         and any(cd.prevents_ambush and (not cd.hero_classes or h.hero_class in cd.hero_classes) for cd in gd.camping_skills.values())),
        key=lambda h: (0 if h.guid in primary_starters else 1, -h.resolve_level, h.guid),
    )
    chosen, primary_picked = set(), bool(has_anti & primary_starters)
    for h in cands:
        if len(chosen) >= deficit:
            break
        if h.guid in primary_starters:
            if primary_picked:
                continue
            primary_picked = True
        chosen.add(h.guid)
    return chosen


def _prune_missing_prereqs(actions: list[em.CandidateAction], pin_actions: set[str]) -> list[em.CandidateAction]:
    while True:
        am_ids = {a.action_id for a in actions}
        pruned = [a for a in actions if a.action_id in pin_actions or all(pre in am_ids for pre in a.prerequisites)]
        if len(pruned) == len(actions):
            return actions
        actions = pruned


def build_economic_actions_from_snapshot(
    snapshot: SaveSnapshot, gamedata: GameData, routes: list[em.RouteEconCandidate],
    constraints: ScenarioConstraints | None = None, w_life: float = em.DEFAULT_AMORTIZATION_WEEKS,
) -> tuple[list[em.CandidateAction], dict[str, tuple[str, ...]]]:
    """Assemble full 9-category CandidateAction pool aligned with single-source N_keep."""
    ev_m = ep.extract_town_event_modifiers(snapshot, gamedata)
    keep_set = set(constraints.keep_heroes) if constraints else set()
    pin_heroes, pin_actions = (set(constraints.pin_heroes), set(constraints.pin_actions)) if constraints else (set(), set())
    living = [h for h in snapshot.roster if h.is_living()]
    living_cnt, roster_cap = len(living), ep.roster_capacity(snapshot, gamedata)
    full_roster = living_cnt >= roster_cap
    if constraints and constraints.skip_town_spending and not pin_actions and not constraints.ban_actions:
        skip_acts = [
            em.CandidateAction(action_id=f"recruit:{rec.guid}", kind="recruit", title_zh=f"招募{rec.name}", allowed_weeks=(0,), ev_once_by_t={0: -1.0}, hero_guid=rec.guid)
            for rec in snapshot.stage_coach_recruits
        ]
        if full_roster and snapshot.stage_coach_recruits:
            tier_drop = ev.compute_tier_drop_weekly(snapshot, gamedata, routes)
            for h in living:
                assess = assess_hero_investment(h, snapshot, gamedata, w_life=w_life, keep_heroes=keep_set, events=ev_m, tier_drop_wk=tier_drop, routes=routes)
                if assess.is_dismissible and h.guid not in pin_heroes:
                    skip_acts.append(em.CandidateAction(action_id=f"dismiss:{h.guid}", kind="dismiss", title_zh=f"解雇{h.name}", allowed_weeks=(0,), ev_once_by_t={0: -2.0}, hero_guid=h.guid))
        return skip_acts, {}
    actions, disc = ev.build_building_and_nomad_actions(snapshot, gamedata, w_life)
    roles, tier_drop = ev.derive_role_class_sets(gamedata), ev.compute_tier_drop_weekly(snapshot, gamedata, routes)
    starters, max_q_diff = _select_primary_starters(snapshot, routes, pin_heroes), _effective_max_quest_diff(snapshot)
    req_unlocks, caps = {aid for r in routes for aid in r.required_unlock_action_ids}, ep.all_facility_slot_capacities(snapshot, gamedata)
    staffed, expandable = ep.facility_staffed_counts(snapshot, caps), {s for a in actions if 0 in a.allowed_weeks for s in a.facility_slot_deltas}
    healthy = sum(1 for h in snapshot.roster if h.status.lower() in ("available", "idle", "") and not h.is_afflicted() and h.stress < 75.0)
    for rec in snapshot.stage_coach_recruits:
        rec_a = assess_hero_investment(rec, snapshot, gamedata, w_life=w_life, events=ev_m, tier_drop_wk=tier_drop, routes=routes)
        rec_ev = (220.0 if full_roster else 450.0) + max(0.0, rec_a.n_keep * 0.25) + (700.0 if healthy < 4 else 0.0)
        actions.append(em.CandidateAction(action_id=f"recruit:{rec.guid}", kind="recruit", title_zh=f"招募{rec.name}", allowed_weeks=(0,), ev_once_by_t={0: round(rec_ev, 1)}, hero_guid=rec.guid))
        actions.extend(_req_unlock_actions(rec, snapshot, gamedata, {t: rec.resolve_level for t in em.HORIZON_WEEKS}, req_unlocks, w_life, True))
    assessments = {h.guid: assess_hero_investment(h, snapshot, gamedata, w_life=w_life, keep_heroes=keep_set, events=ev_m, tier_drop_wk=tier_drop, routes=routes) for h in living}
    camp_guids = _select_camp_unlock_guids(snapshot, gamedata, starters, assessments)
    upgrade_bench = {h.guid for h in sorted((h for h in living if h.guid not in starters and h.status.lower() != "staffed" and assessments[h.guid].is_keeper), key=lambda h: (-h.resolve_level, h.stress, h.guid))[:4]}
    for h in living:
        assess = assessments[h.guid]
        allow_dis = assess.is_dismissible and h.guid not in pin_heroes and not (h.is_afflicted() and h.resolve_level >= 1 and living_cnt <= 5 and not full_roster)
        if allow_dis:
            dis_ev = round(min(500.0, max(120.0, -assess.n_keep * 0.12)), 1)
            actions.append(em.CandidateAction(action_id=f"dismiss:{h.guid}", kind="dismiss", title_zh=f"解雇{h.name}", allowed_weeks=(0,), ev_once_by_t={0: dis_ev}, hero_guid=h.guid))
        if h.status.lower() != "staffed":
            is_p = h.guid in starters
            rlv = {t: min(6, h.resolve_level + (1 if t >= 1 and is_p and 0 < h.xp_to_next <= 4 else 0)) for t in em.HORIZON_WEEKS}
            actions.extend(_stress_relief_actions(h, snapshot, gamedata, ev_m, assess, caps, staffed, expandable, allow_dis, pin_actions))
            actions.extend(_sanitarium_actions(h, snapshot, gamedata, ev_m, rlv, w_life, assess, roles))
            actions.extend(_req_unlock_actions(h, snapshot, gamedata, rlv, req_unlocks, w_life, False))
            if assess.is_keeper and not assess.is_dismissible:
                v_rst, spec = ev.hero_reset_value(h, snapshot, gamedata), (is_p or h.guid in upgrade_bench)
                actions.extend(_gear_upgrade_actions(h, snapshot, gamedata, rlv, is_p, max_q_diff, w_life, v_rst, pin_actions, spec, ev_m.free_upgrade_tags))
                actions.extend(_skill_and_camp_actions(h, snapshot, gamedata, rlv, is_p, max_q_diff, w_life, v_rst, pin_actions, spec, h.guid in camp_guids))
    return _prune_missing_prereqs(actions, pin_actions), disc


def build_economic_problem_from_snapshot(
    snapshot: SaveSnapshot, gamedata: GameData, routes: list[em.RouteEconCandidate],
    constraints: ScenarioConstraints | None = None, *, bank_override: tuple[int, int] | None = None,
) -> em.EconProblem:
    ev_m = ep.extract_town_event_modifiers(snapshot, gamedata)
    w_life = float(constraints.amortization_weeks) if (constraints and constraints.amortization_weeks is not None) else em.DEFAULT_AMORTIZATION_WEEKS
    w_rem, _, _, dl_warns = ev.compute_campaign_deadline_state(snapshot, gamedata)
    actions, disc_map = build_economic_actions_from_snapshot(snapshot, gamedata, routes, constraints, w_life)
    caps = ep.all_facility_slot_capacities(snapshot, gamedata)
    rate_bps, flat_g = em.weekly_passive_income_params(snapshot, gamedata) if bank_override is None else bank_override
    est_prov = max(800, min((r.provision_gold for r in routes if r.provision_gold > 0), default=1200))
    est_inflow = max(3500.0, max((r.expected_raw_inflow for r in routes), default=4200.0))
    return em.EconProblem(
        name=f"Week {snapshot.week} ({snapshot.estate_name})", gold_start=snapshot.wallet.gold,
        heirlooms_start={"bust": snapshot.wallet.bust, "portrait": snapshot.wallet.portrait, "deed": snapshot.wallet.deed, "crest": snapshot.wallet.crest},
        extra_currencies=dict(snapshot.wallet.extra_currencies), routes=routes, actions=actions,
        unbuilt_hamlet_upgrades=ev.collect_unbuilt_upgrades(snapshot, gamedata, w_life, w_rem),
        l_floor=ep.compute_liquidity_floor(gamedata, constraints), in_raid=snapshot.in_raid,
        bank_rate_bps=rate_bps, bank_flat_gold=flat_g, w_remain=w_rem,
        future_prov_est={1: est_prov, 2: est_prov}, future_raw_inflow={1: est_inflow, 2: est_inflow},
        facility_caps=caps, facility_staffed_t0=ep.facility_staffed_counts(snapshot, caps),
        n_alive=sum(1 for h in snapshot.roster if h.is_living()), roster_cap=ep.roster_capacity(snapshot, gamedata),
        free_tags_t0=dict(ev_m.free_upgrade_tags), discount_tree_actions=disc_map, preset_warnings=dl_warns,
    )
