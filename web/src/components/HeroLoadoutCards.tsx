import type {
  HeroCampingSkillInspect,
  HeroCombatSkillInspect,
  HeroInspectData,
  TrinketRef,
} from '../types';

export function resolveCombatSkills(data: HeroInspectData): HeroCombatSkillInspect[] {
  if (Array.isArray(data.combat_skills)) {
    return data.combat_skills;
  }
  const { hero } = data;
  return hero.unlocked_combat_skills.map((id) => ({
    id,
    name_zh: id,
    level: (hero.combat_skill_levels?.[id] ?? 0) + 1,
    selected: hero.selected_combat_skills.includes(id),
  }));
}

export function resolveCampingSkills(data: HeroInspectData): HeroCampingSkillInspect[] {
  if (Array.isArray(data.camping_skills)) {
    return data.camping_skills;
  }
  const { hero } = data;
  return hero.unlocked_camping_skills.map((id) => ({
    id,
    name_zh: id,
    selected: hero.selected_camping_skills.includes(id),
  }));
}

export function resolveTrinkets(data: HeroInspectData): TrinketRef[] {
  if (Array.isArray(data.trinkets)) {
    return data.trinkets;
  }
  return data.hero.trinkets.map((id) => ({ id, name_zh: id }));
}

export function HeroSkillsCard({ skills }: { skills: HeroCombatSkillInspect[] }) {
  return (
    <section className="drawer-card">
      <h3 className="drawer-section-title">战斗技能与等级（{skills.length}）</h3>
      {skills.length === 0 ? (
        <p className="score-detail">暂无已解锁战斗技能记录。</p>
      ) : (
        <ul className="drawer-skill-grid">
          {skills.map((sk) => (
            <li
              key={sk.id}
              className={`drawer-skill-item ${sk.selected ? 'is-selected' : ''}`}
            >
              <span className="drawer-skill-name">{sk.name_zh || sk.id}</span>
              <span className="check-meta num">
                <span className="badge">Lv.{sk.level}</span>
                {sk.selected && <span className="badge badge-safe">已勾选</span>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function HeroLoadoutCard({
  trinkets,
  campingSkills,
}: {
  trinkets: TrinketRef[];
  campingSkills: HeroCampingSkillInspect[];
}) {
  return (
    <section className="drawer-card">
      <h3 className="drawer-section-title">饰品与扎营技能</h3>
      <div className="drawer-subblock">
        <div className="slot-sublabel">已穿戴饰品</div>
        {trinkets.length === 0 ? (
          <p className="score-detail">当前未穿戴饰品</p>
        ) : (
          <div className="trinket-shelf">
            {trinkets.map((trinket, idx) => (
              <span key={`${trinket.id}-${idx}`} className="badge badge-accent">
                {trinket.name_zh || trinket.id}
              </span>
            ))}
          </div>
        )}
      </div>
      <div className="drawer-subblock">
        <div className="slot-sublabel">已解锁扎营技能</div>
        {campingSkills.length === 0 ? (
          <p className="score-detail">暂无已解锁扎营技能</p>
        ) : (
          <div className="trinket-shelf">
            {campingSkills.map((skill) => (
              <span
                key={skill.id}
                className={`badge ${skill.selected ? 'badge-safe' : ''}`}
              >
                {skill.name_zh || skill.id}
                {skill.selected ? ' · 已勾选' : ''}
              </span>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
