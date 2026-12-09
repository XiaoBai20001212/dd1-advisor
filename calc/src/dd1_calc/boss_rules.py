"""Data-driven boss, Vvulf, Shrieker, and Darkest Dungeon (DD1-DD4) tactical checks."""

from __future__ import annotations

from dataclasses import dataclass

from dd1_calc.gamedata import CombatSkillLevel, GameData, TargetSpec, parse_target_spec
from dd1_calc.models import BossCheckItem, PartyMemberPlan, ProvisionPlanSet, QuestSnapshot
from dd1_calc.scoring import evaluate_buff_ids
from dd1_calc.skill_profiles import SkillCapability, resolve_skill_capability

GUARD_CLASSES = {"man_at_arms", "houndmaster"}
MOBILE_CLASSES = {"highwayman", "grave_robber", "jester", "crusader", "shieldbreaker", "man_at_arms"}
HEAVY_STRIKER_CLASSES = {"leper", "hellion", "highwayman", "bounty_hunter", "crusader", "abomination", "shieldbreaker"}


@dataclass(frozen=True)
class BossProfile:
    key: str
    name_zh: str
    forbid_backline_aoe: bool = False
    forbid_riposte: bool = False
    require_backline_reach_count: int = 0
    require_guard: bool = False
    require_dd_trinkets: bool = False
    require_holy_water: bool = False
    require_mobile_count: int = 0
    require_bleed_cure: bool = False
    require_dot_count: int = 0
    require_frontline_burst: int = 0
    require_high_acc_or_survival: bool = False


def detect_boss_profile(quest: QuestSnapshot) -> BossProfile | None:
    """Identify boss / Vvulf / Shrieker / DD1-DD4 special rules from quest metadata."""
    tokens = " ".join([quest.id, quest.quest_type, quest.dungeon, *quest.goal_ids]).lower()
    if any(k in tokens for k in ("swine_prince", "swine_king", "swine_god", "kill_swine")):
        return BossProfile("swine", "猪王（威尔伯保护机制）", forbid_backline_aoe=True, forbid_riposte=True)
    if any(k in tokens for k in ("brigand_pounder", "cannon", "pounder")):
        return BossProfile("pounder", "土匪大炮（点灯兵速杀机制）", require_backline_reach_count=3)
    if "hag" in tokens or "cauldron" in tokens:
        return BossProfile("hag", "巫婆（后排爆发机制）", require_backline_reach_count=3)
    if "siren" in tokens:
        return BossProfile("siren", "海妖（圣水抗魅惑与诱饵检查）", require_holy_water=True)
    if any(k in tokens for k in ("town_invasion", "vvulf", "wolf")):
        return BossProfile("vvulf", "狼王入侵（炸弹守护机制）", require_guard=True, require_backline_reach_count=2)
    if "shrieker" in tokens or "crow" in tokens:
        return BossProfile(
            "shrieker", "尖叫魔（高闪避 4 回合速战/防流血）",
            require_backline_reach_count=2, require_high_acc_or_survival=True,
        )
    if quest.dungeon.lower() == "darkestdungeon":
        if "plot_darkest_dungeon_1" in tokens or "shuffling" in tokens or quest.id.endswith("_1"):
            return BossProfile("dd1", "极暗地牢 DD1（乱阵与高流血）", require_mobile_count=2, require_bleed_cure=True)
        if "plot_darkest_dungeon_2" in tokens or "templar" in tokens or quest.id.endswith("_2"):
            return BossProfile("dd2", "极暗地牢 DD2（3 火焰护符 + 真守护）", require_guard=True, require_dd_trinkets=True)
        if "plot_darkest_dungeon_3" in tokens or "belly" in tokens or quest.id.endswith("_3"):
            return BossProfile("dd3", "极暗地牢 DD3（白细胞 4 号位秒杀）", require_backline_reach_count=3)
        if "plot_darkest_dungeon_4" in tokens or "heart" in tokens or quest.id.endswith("_4"):
            return BossProfile("dd4", "极暗地牢 DD4（终局决战）", require_backline_reach_count=2)
    if "necromancer" in tokens:
        return BossProfile("necromancer", "死灵法师", require_backline_reach_count=2)
    if "prophet" in tokens:
        return BossProfile("prophet", "先知（4 号位打击与减伤）", require_backline_reach_count=2)
    if "flesh" in tokens:
        return BossProfile("flesh", "血肉魔像（高防多部位，优先流血/腐蚀）", require_dot_count=2)
    if "drowned_crew" in tokens or "crew" in tokens:
        return BossProfile("crew", "沉溺船员（破锚与强力前排输出）", require_frontline_burst=2)
    return None


def _triggers_wilbur_retaliation(sk: CombatSkillLevel | SkillCapability, gd: GameData) -> bool:
    """Single shared pure check for skills that inevitably/randomly hit Wilbur (rank 4) and trigger rage."""
    if isinstance(sk, SkillCapability):
        spec = parse_target_spec(sk.target_spec) if sk.target_spec else TargetSpec(
            is_friendly=sk.is_friendly, is_self=sk.is_self, is_aoe=sk.is_aoe,
            ranks=sk.target_ranks, is_random=sk.is_random,
        )
        dmg_mod, effect_ids = float(sk.dmg_mod), sk.effects
    else:
        spec, dmg_mod, effect_ids = parse_target_spec(sk.target_spec), float(sk.dmg_mod), sk.effects

    if spec.is_friendly or spec.is_self or (4 not in spec.ranks):
        return False
    if not (spec.is_aoe or spec.is_random or tuple(spec.ranks) == (4,)):
        return False
    if dmg_mod > -1.0 + 1e-9:
        return True
    for eff_id in effect_ids:
        eff = gd.effects.get(eff_id)
        if eff is None or (eff.target or "").lower() != "target":
            continue
        if (
            eff.stun
            or (eff.dot_bleed and eff.dot_bleed > 0)
            or (eff.dot_poison and eff.dot_poison > 0)
            or (eff.push and eff.push > 0)
            or (eff.pull and eff.pull > 0)
            or eff.combat_stat_buff
            or (eff.curio_result_type or "").lower() == "negative"
        ):
            return True
    return False


def is_riposte_skill(gamedata: GameData, hero_class: str, skill_id: str) -> bool:
    return resolve_skill_capability(gamedata, hero_class, skill_id).is_riposte


def is_true_guard_skill(gamedata: GameData, hero_class: str, skill_id: str) -> bool:
    return resolve_skill_capability(gamedata, hero_class, skill_id).is_guard


def is_bleed_cure_skill(gamedata: GameData, hero_class: str, skill_id: str) -> bool:
    return resolve_skill_capability(gamedata, hero_class, skill_id).clears_ally_bleed


def _resolve_party_caps(
    party: list[PartyMemberPlan], gamedata: GameData, equipped_caps: list[list[SkillCapability]] | None
) -> list[list[SkillCapability]]:
    if equipped_caps is not None and len(equipped_caps) == len(party):
        return equipped_caps
    return [[resolve_skill_capability(gamedata, m.hero_class, sk.id) for sk in m.recommended_skills] for m in party]


def _hits_rank(cap: SkillCapability, rank: int, launch_pos: int | None = None) -> tuple[bool, bool]:
    if launch_pos is not None and cap.launch_ranks and launch_pos not in cap.launch_ranks:
        return False, False
    if not cap.is_friendly and not cap.is_self and rank in cap.target_ranks:
        return True, cap.is_aoe
    return False, False


def _evaluate_siren_check(
    party: list[PartyMemberPlan], gamedata: GameData, provisions: ProvisionPlanSet | None
) -> BossCheckItem:
    hw_total = 0
    if provisions is not None:
        hw_total += sum(i.qty for i in provisions.free_from_heroes if i.item_id == "holy_water")
        hw_total += sum(i.qty for i in provisions.steady_plan.items if i.item_id == "holy_water")
    hw_ok = (provisions is None) or (hw_total >= 3)

    res_list: list[tuple[float, PartyMemberPlan]] = []
    for m in party:
        hdef = gamedata.heroes.get(m.hero_class)
        base_deb = float(hdef.resistances.debuff) if hdef else 0.30
        extra_deb = sum(
            evaluate_buff_ids(gamedata.trinkets[t.id].buffs, gamedata, t.name_zh).res_debuff
            for t in m.recommended_trinkets
            if t.id in gamedata.trinkets
        )
        res_list.append((base_deb + extra_deb, m))
    res_list.sort(key=lambda row: (row[0], row[1].hero_guid))

    lowest_res, bait = res_list[0] if res_list else (0.30, None)
    heavy_bait_risk = bool(bait is not None and bait.hero_class in HEAVY_STRIKER_CLASSES and lowest_res < 0.50)
    passed = hw_ok and not heavy_bait_risk
    if not hw_ok:
        detail = f"海妖战圣水不足（当前仅 {hw_total} 瓶，建议 >= 3 瓶），进门前无圣水提减益抗性易被连续魅惑。"
    elif heavy_bait_risk and bait is not None:
        detail = (
            f"诱饵高危：主力输出 {bait.name}（减益抗性仅 {int(round(lowest_res * 100))}%）为队内最低，"
            "海妖 70% 优先魅惑最低减益抗性目标！请进战前给其喝圣水，或携带低输出低抗诱饵（如古董商）。"
        )
    else:
        bait_txt = f"最低减益抗性目标为 {bait.name}（{int(round(lowest_res * 100))}%）" if bait else ""
        detail = f"已配足圣水且无高爆发主 C 裸奔当魅惑靶子（{bait_txt}），进 Boss 房前给主输出喝圣水即可稳控。"
    return BossCheckItem(name="海妖圣水与低减益抗性诱饵检查", passed=passed, detail=detail)


def _evaluate_guard_check(
    profile: BossProfile, party: list[PartyMemberPlan], caps: list[list[SkillCapability]]
) -> BossCheckItem:
    true_guards, fake_protect_me = [], []
    for m, m_caps in zip(party, caps):
        for cap in m_caps:
            launch_ok = (not cap.launch_ranks) or (m.position in cap.launch_ranks)
            if launch_ok and cap.is_guard:
                true_guards.append(f"{m.name}({cap.name_zh})")
                break
            if cap.is_guarded_by_ally or cap.skill_id == "protect_me":
                fake_protect_me.append(m.name)
    if true_guards:
        detail = f"已配备真实守护他人技能（{', '.join(true_guards)}），可安全承接核心秒杀机制。"
    elif fake_protect_me:
        detail = (
            f"警告：{', '.join(fake_protect_me)} 的【保护我！】是让队友替自己挡刀，并非守护他人！"
            "必须携带老兵【守护】或训犬师【护卫犬】。"
        )
    else:
        detail = "缺少实际配备并可用的守护他人技能（老兵【守护】或训犬师【护卫犬】）！"
    return BossCheckItem(name=f"{profile.name_zh}：真实守护技能检查", passed=len(true_guards) >= 1, detail=detail)


def _append_swine_and_dd2_checks(
    checks: list[BossCheckItem], profile: BossProfile, party: list[PartyMemberPlan],
    caps: list[list[SkillCapability]], gamedata: GameData, available_dd_trinkets: int | None,
) -> None:
    if profile.forbid_backline_aoe:
        bad_wilbur = [
            f"{m.name}({cap.name_zh})"
            for m, m_caps in zip(party, caps) for cap in m_caps
            if _triggers_wilbur_retaliation(cap, gamedata)
        ]
        checks.append(BossCheckItem(
            name="猪王禁打小猪（禁波及 4 号位 AOE/随机/专打 4 号位）", passed=not bad_wilbur,
            detail="未携带会触发威尔伯激怒的后排 AOE、随机技或专打 4 号位技，且切记不要先击杀小猪。" if not bad_wilbur
            else f"警告：{', '.join(bad_wilbur)} 会击中 4 号位威尔伯，触发猪王全屏狂暴！",
        ))
    if profile.forbid_riposte:
        bad_rip = [f"{m.name}({cap.name_zh})" for m, m_caps in zip(party, caps) for cap in m_caps if cap.is_riposte]
        checks.append(BossCheckItem(
            name="猪王禁用反击技（防反死小猪）", passed=not bad_rip,
            detail="未携带反击技能，安全规避反击误杀威尔伯。" if not bad_rip
            else f"警告：{', '.join(bad_rip)} 容易被威尔伯标记反击触发猪王狂暴！",
        ))
    if profile.require_dd_trinkets:
        wearers = [m.name for m in party if any(t.id == "dd_trinket" for t in m.recommended_trinkets)]
        need = min(3, len(party))
        avail_hint = f"（庄园可用 {available_dd_trinkets} 件）" if available_dd_trinkets is not None else ""
        checks.append(BossCheckItem(
            name="DD2 火焰护符（dd_trinket）穿戴检查", passed=len(wearers) >= need,
            detail=f"已为 {len(wearers)}/{need} 人穿戴火焰护符（{', '.join(wearers) if wearers else '无'}）{avail_hint}，未穿戴者须全程被守护。"
            if len(wearers) >= need
            else f"高危：仅 {len(wearers)}/{need} 人穿戴火焰护符{avail_hint}！圣殿骑士【启示】将造成毁灭性血量与压力打击。",
        ))
    if profile.require_guard:
        checks.append(_evaluate_guard_check(profile, party, caps))


def _append_specialist_boss_checks(
    checks: list[BossCheckItem], profile: BossProfile, party: list[PartyMemberPlan],
    caps: list[list[SkillCapability]], gamedata: GameData,
) -> None:
    if profile.require_dot_count > 0:
        dot_members = sum(
            1 for m, m_caps in zip(party, caps)
            if any((not c.launch_ranks or m.position in c.launch_ranks) and (c.bleed_dot > 0 or c.blight_dot > 0) for c in m_caps)
        )
        checks.append(BossCheckItem(
            name="血肉魔像：流血/腐蚀无视高防输出检查", passed=dot_members >= profile.require_dot_count,
            detail=f"队伍含 {dot_members} 名可施加流血/腐蚀 DOT 的队员（要求 >= {profile.require_dot_count} 名，优先群攻叠加）。",
        ))
    if profile.require_frontline_burst > 0:
        front_hitters = sum(1 for m, m_caps in zip(party, caps) if any(_hits_rank(c, 1, m.position)[0] for c in m_caps))
        checks.append(BossCheckItem(
            name="沉溺船员：1 号位破锚前排火力检查", passed=front_hitters >= profile.require_frontline_burst,
            detail=f"队伍含 {front_hitters} 名可稳定打击 1 号位定锚手的队员（要求 >= {profile.require_frontline_burst} 名）。",
        ))
    if profile.require_high_acc_or_survival:
        has_acc_trk = any(
            evaluate_buff_ids(gamedata.trinkets[t.id].buffs, gamedata, t.name_zh).acc > 0
            for m in party for t in m.recommended_trinkets if t.id in gamedata.trinkets
        )
        has_heal_or_cure = any(c.clears_ally_bleed or c.heal_max > 0 for m_caps in caps for c in m_caps)
        checks.append(BossCheckItem(
            name="尖叫魔：高精准与 4 回合抗流血续航检查", passed=has_acc_trk or has_heal_or_cure,
            detail="尖叫魔极高闪避且 4 回合后飞走（全队高压力），建议带精准饰品、治疗与绷带/草药稳过 4 回合。",
        ))


def _append_reach_and_utility_checks(
    checks: list[BossCheckItem], profile: BossProfile, party: list[PartyMemberPlan],
    caps: list[list[SkillCapability]], gamedata: GameData, provisions: ProvisionPlanSet | None,
) -> None:
    if profile.require_backline_reach_count > 0:
        reach = sum(
            1 for m, m_caps in zip(party, caps)
            if any(_hits_rank(c, 3, m.position)[0] or _hits_rank(c, 4, m.position)[0] for c in m_caps)
        )
        need = profile.require_backline_reach_count
        checks.append(BossCheckItem(
            name=f"{profile.name_zh}：后排 3-4 号位打击覆盖", passed=reach >= need,
            detail=f"当前 {reach} 名队员凭已配技能可从站位打击 3-4 号位（要求 >= {need} 名）。",
        ))
    if profile.require_holy_water:
        checks.append(_evaluate_siren_check(party, gamedata, provisions))
    if profile.require_mobile_count > 0:
        mobile = [m.name for m in party if m.hero_class in MOBILE_CLASSES]
        checks.append(BossCheckItem(
            name="DD1 乱阵适应性检查", passed=len(mobile) >= profile.require_mobile_count,
            detail=f"队伍含 {len(mobile)} 名灵动位移职业（要求 >= {profile.require_mobile_count} 名）。",
        ))
    if profile.require_bleed_cure:
        curers = [f"{m.name}({c.name_zh})" for m, m_caps in zip(party, caps) for c in m_caps if c.clears_ally_bleed]
        checks.append(BossCheckItem(
            name="DD1 高流血净化检查", passed=bool(curers),
            detail=f"已配备友方流血净化手段（{', '.join(curers)}），显著降低深层流血减员风险。" if curers
            else "队伍缺少主动友方流血净化技能（如战地医疗），请务必拉满绷带补给。",
        ))
    _append_specialist_boss_checks(checks, profile, party, caps, gamedata)


def evaluate_boss_checks(
    quest: QuestSnapshot, party: list[PartyMemberPlan], gamedata: GameData,
    provisions: ProvisionPlanSet | None = None, available_dd_trinkets: int | None = None,
    equipped_caps: list[list[SkillCapability]] | None = None,
) -> list[BossCheckItem]:
    """Evaluate special boss / Shrieker / Vvulf / DD1-DD4 constraints reusing real SkillCapability."""
    profile = detect_boss_profile(quest)
    if profile is None:
        return []
    caps = _resolve_party_caps(party, gamedata, equipped_caps)
    checks: list[BossCheckItem] = []
    _append_swine_and_dd2_checks(checks, profile, party, caps, gamedata, available_dd_trinkets)
    _append_reach_and_utility_checks(checks, profile, party, caps, gamedata, provisions)
    return checks
