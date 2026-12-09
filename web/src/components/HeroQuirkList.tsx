import { LockIcon } from './Icons';
import type { HeroQuirk } from '../types';

export function formatAfflictionCureHint(
  affliction: string,
  options?: { buildingName?: string; inReliefBuilding?: boolean },
): string {
  if (options?.buildingName) {
    return options.inReliefBuilding
      ? `当前处于「${affliction}」折磨，在${options.buildingName}休整 1 周即 100% 解除`
      : `当前处于「${affliction}」折磨，该设施不解折磨，下周须进教堂或酒馆休整 1 周`;
  }
  return `当前处于「${affliction}」折磨，进教堂或酒馆休整 1 周即 100% 解除（无需把压力清零）`;
}

export function QuirkChip({ quirk }: { quirk: HeroQuirk }) {
  const tone = quirk.is_disease
    ? 'badge-disease'
    : quirk.is_positive
      ? 'badge-safe'
      : 'badge-danger';
  const prefix = quirk.is_disease ? '病' : quirk.is_positive ? '+' : '-';

  return (
    <span className={`badge ${tone}`}>
      {quirk.is_locked && <LockIcon size={11} />}
      <span>
        {prefix} {quirk.name_zh}
      </span>
      {quirk.is_new && <span>（新）</span>}
    </span>
  );
}

export function HeroQuirkList({
  quirks,
  descriptions,
}: {
  quirks: HeroQuirk[];
  descriptions: Record<string, string>;
}) {
  return (
    <section className="drawer-card">
      <h3 className="drawer-section-title">怪癖与疾病详情（{quirks.length}）</h3>
      {quirks.length === 0 ? (
        <p className="score-detail">当前无怪癖或疾病。</p>
      ) : (
        <ul className="drawer-quirk-list">
          {quirks.map((quirk) => {
            const desc = descriptions[quirk.id];
            return (
              <li key={quirk.id} className="drawer-quirk-row">
                <QuirkChip quirk={quirk} />
                <p className="score-detail">
                  {desc || '暂无详细效果词条（以游戏内鼠标悬停说明为准）'}
                </p>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
