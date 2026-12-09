import { useMemo } from 'react';
import { QuirkChip } from './HeroQuirkList';
import { ShieldIcon } from './Icons';
import { HeroRow } from './RosterRow';
import { isHeroLiving } from '../format';
import type {
  DisplayLabels,
  HeroManagementAdvice,
  HeroSnapshot,
  HeroViewMeta,
  RosterSortKey,
  ScenarioConstraints,
} from '../types';

export { QuirkChip };

interface RosterTableProps {
  roster: HeroSnapshot[];
  management: HeroManagementAdvice[];
  heroMeta?: Record<string, HeroViewMeta>;
  labels?: DisplayLabels | null;
  sortBy: RosterSortKey;
  onChangeSortBy: (sort: RosterSortKey) => void;
  onInspectHero: (guid: number) => void;
  constraints?: ScenarioConstraints;
  inRaid?: boolean;
  onToggleKeepHero?: (guid: number) => void;
}

const SORT_OPTIONS: { key: RosterSortKey; label: string }[] = [
  { key: 'default', label: '默认编号' },
  { key: 'stress', label: '按压力排序' },
  { key: 'level', label: '按等级排序' },
];

export function RosterTable({
  roster,
  management,
  heroMeta,
  labels,
  sortBy,
  onChangeSortBy,
  onInspectHero,
  constraints,
  inRaid = false,
  onToggleKeepHero,
}: RosterTableProps) {
  const adviceByGuid = useMemo(() => {
    const map = new Map<number, HeroManagementAdvice>();
    for (const item of management) map.set(item.guid, item);
    return map;
  }, [management]);

  const keptSet = useMemo(
    () => new Set(constraints?.keep_heroes ?? []),
    [constraints?.keep_heroes],
  );

  const sortedRoster = useMemo(() => {
    const list = [...roster];
    if (sortBy === 'stress') {
      list.sort((a, b) => b.stress - a.stress || a.guid - b.guid);
    } else if (sortBy === 'level') {
      list.sort(
        (a, b) =>
          b.resolve_level - a.resolve_level ||
          b.resolve_xp - a.resolve_xp ||
          a.guid - b.guid,
      );
    } else {
      list.sort((a, b) => a.guid - b.guid);
    }
    return list;
  }, [roster, sortBy]);

  const livingCount = useMemo(
    () => roster.filter((h) => isHeroLiving(h.status)).length,
    [roster],
  );

  return (
    <section className="panel">
      <div className="panel-header">
        <h2 className="panel-title" id="roster-heading">
          <ShieldIcon size={16} />
          <span>在编英雄全表（存活 {livingCount} / 共 {roster.length} 人）</span>
        </h2>

        <div className="seg-group" role="group" aria-label="名册排序方式">
          {SORT_OPTIONS.map((opt) => (
            <button
              key={opt.key}
              type="button"
              className="seg-btn"
              aria-pressed={sortBy === opt.key}
              onClick={() => onChangeSortBy(opt.key)}
            >
              {opt.label}
            </button>
          ))}
        </div>
      </div>

      <div className="panel-body">
        {sortedRoster.length === 0 ? (
          <p className="score-detail">当前名册为空，请先从驿站马车招募新英雄。</p>
        ) : (
          <div className="table-wrapper" tabIndex={0} role="region" aria-labelledby="roster-heading">
            <table className="roster-table">
              <caption>
                点击英雄姓名查看详情抽屉；压力按 200 制渲染（100 折磨警戒，200 心脏病上限），可用「不踢他」在试算中保护主力
              </caption>
              <thead>
                <tr>
                  <th scope="col">英雄与状态</th>
                  <th scope="col">决心等级</th>
                  <th scope="col">装备 / 技能</th>
                  <th scope="col">生命值</th>
                  <th scope="col">压力（200 制）</th>
                  <th scope="col">怪癖与疾病</th>
                  <th scope="col">经营动作建议</th>
                </tr>
              </thead>
              <tbody>
                {sortedRoster.map((hero) => (
                  <HeroRow
                    key={hero.guid}
                    hero={hero}
                    advice={adviceByGuid.get(hero.guid)}
                    meta={heroMeta?.[String(hero.guid)]}
                    labels={labels}
                    isKept={keptSet.has(hero.guid)}
                    inRaid={inRaid}
                    onInspectHero={onInspectHero}
                    onToggleKeepHero={onToggleKeepHero}
                  />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
