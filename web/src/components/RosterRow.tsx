import { formatAfflictionCureHint, QuirkChip } from './HeroQuirkList';
import { LockIcon } from './Icons';
import {
  afflictionLabel, buildingLabel, formatGold, heroActionInfo, heroStatusInfo,
  isHeroLiving, isPlanFulfilledInBuilding, isStressReliefBuilding, stressToneClass, virtueLabel,
} from '../format';
import type { DisplayLabels, HeroManagementAdvice, HeroSnapshot, HeroViewMeta } from '../types';

const MAX_STRESS = 200;
const KEEP_STYLE = { display: 'inline-flex', alignItems: 'center', gap: '0.24rem' } as const;
const KEPT_BRASS_STYLE = {
  ...KEEP_STYLE, borderColor: 'var(--brass)', backgroundColor: 'var(--brass-fill)', color: 'var(--ink-on-brass)',
} as const;

const NON_LIVING_BADGES: Record<string, { label: string; cls: string }> = {
  dead: { label: '已阵亡 · 无法出战', cls: 'badge-danger' },
  missing: { label: '失踪中 · 暂不可用', cls: 'badge-danger' },
  gone: { label: '已离队 · 不可出战', cls: '' },
  inactive: { label: '非激活 · 不可出战', cls: '' },
};

interface HeroRowProps {
  hero: HeroSnapshot;
  advice?: HeroManagementAdvice;
  meta?: HeroViewMeta;
  labels?: DisplayLabels | null;
  isKept?: boolean;
  inRaid?: boolean;
  onInspectHero: (guid: number) => void;
  onToggleKeepHero?: (guid: number) => void;
}

export function HeroRow({
  hero, advice, meta, labels, isKept = false, inRaid = false, onInspectHero, onToggleKeepHero,
}: HeroRowProps) {
  const status = heroStatusInfo(hero.status, hero.building_name, labels, meta);
  const living = isHeroLiving(hero.status);
  const stressRounded = Math.round(hero.stress);
  const stressPct = Math.max(0, Math.min(100, (hero.stress / MAX_STRESS) * 100));
  const affliction = meta?.affliction_name_zh?.trim() || afflictionLabel(hero.affliction_type_id);
  const virtue = meta?.virtue_name_zh?.trim() || virtueLabel(hero.virtue_type_id);
  const isMetaDanger = meta?.stress_tone === 'danger';
  const stressTone = affliction || isMetaDanger ? 'is-danger' : stressToneClass(hero.stress, false, meta?.stress_tone);
  const fillTone = stressTone === 'is-danger' ? 'is-danger' : stressTone === 'is-safe' ? 'is-safe' : '';

  return (
    <tr className={!living ? 'is-non-living' : ''}>
      <th scope="row">
        <div className="hero-name-row">
          <button type="button" className="hero-name-btn" onClick={() => onInspectHero(hero.guid)} title={`查看 ${hero.name} 的详细技能等级与怪癖说明`}>
            {hero.name}
          </button>
          <span className="hero-inspect-hint">详情</span>
        </div>
        <div className="hero-cell-sub">
          <span>{hero.class_name_zh}</span>
          <span className="mono">#{hero.guid}</span>
          <span className={`badge ${status.tone === 'neutral' ? '' : `badge-${status.tone}`}`}>{status.label}</span>
          {(hero.dd_quests_completed ?? 0) > 0 && <span className="badge badge-accent" title="已通关极暗地牢">已通极暗</span>}
        </div>
      </th>

      <td data-label="决心等级" className="num">
        <div>Lv.{hero.resolve_level}</div>
        <div className="score-detail">
          经验 {hero.resolve_xp}{hero.xp_to_next > 0 ? `（距升级 ${hero.xp_to_next}）` : '（已满级）'}
        </div>
      </td>

      <td data-label="装备 / 技能" className="num">
        <div>武器 Lv.{hero.weapon_rank + 1} / 护甲 Lv.{hero.armour_rank + 1}</div>
        <div className="score-detail">
          战技 {hero.unlocked_combat_skills.length} · 扎营 {hero.unlocked_camping_skills.length}
        </div>
      </td>

      <td data-label="生命值" className="num">{Math.round(hero.hp)} / {Math.round(hero.max_hp)}</td>

      <td data-label="压力（200 制）">
        <div className="stress-cell">
          <div className="stress-head-line">
            <span className={`stress-value num ${stressTone}`}>{stressRounded} / {MAX_STRESS}</span>
            {affliction && <span className="badge badge-danger">折磨·{affliction}</span>}
            {!affliction && virtue && <span className="badge badge-safe">美德·{virtue}</span>}
            {!affliction && !virtue && (isMetaDanger || stressRounded >= 100) && (
              <span className="badge badge-danger">{stressRounded >= 100 ? '超 100 警戒' : '压力危急'}</span>
            )}
          </div>
          <div
            className="bar-track has-stress-mark"
            role="progressbar"
            aria-label={`${hero.name} 压力值`}
            aria-valuenow={stressRounded}
            aria-valuemin={0}
            aria-valuemax={MAX_STRESS}
            aria-valuetext={`${stressRounded} / ${MAX_STRESS}（100 折磨警戒，200 心脏病上限）`}
          >
            <div className={`bar-fill ${fillTone}`} style={{ inlineSize: `${stressPct}%` }} />
            <span className="stress-threshold-mark" aria-hidden="true" title="100 折磨警戒线" />
          </div>
          <div className="stress-scale-hint num" aria-hidden="true">
            <span>0</span><span>100 折磨</span><span>200</span>
          </div>
        </div>
      </td>

      <td data-label="怪癖与疾病">
        {hero.quirks.length === 0 ? <span className="score-detail">无怪癖</span> : (
          <div className="quirk-wrap">
            {hero.quirks.map((quirk) => <QuirkChip key={`${hero.guid}-${quirk.id}`} quirk={quirk} />)}
          </div>
        )}
      </td>

      <td data-label="经营动作建议">
        <HeroAdviceCell
          hero={hero} advice={advice} meta={meta} labels={labels}
          living={living} affliction={affliction} virtue={virtue}
          isKept={isKept} inRaid={inRaid} onToggleKeepHero={onToggleKeepHero}
        />
      </td>
    </tr>
  );
}

function KeepHeroControl({ guid, isKept, inRaid, onToggleKeepHero }: { guid: number; isKept: boolean; inRaid: boolean; onToggleKeepHero?: (guid: number) => void }) {
  return (
    <div className="advice-actions">
      {onToggleKeepHero ? (
        <button
          type="button"
          className="keep-hero-btn"
          aria-pressed={isKept}
          disabled={inRaid}
          style={isKept ? KEPT_BRASS_STYLE : KEEP_STYLE}
          onClick={() => onToggleKeepHero(guid)}
          title={inRaid ? '地牢探索中暂不可调整城镇试算' : isKept ? '取消「不踢他」锁定' : '保留该英雄，试算中不纳入裁员或替换'}
        >
          {isKept && <LockIcon size={11} />}
          <span>{isKept ? '已锁不踢' : '不踢他'}</span>
        </button>
      ) : <span className="badge badge-brass"><LockIcon size={11} /><span>已锁不踢</span></span>}
    </div>
  );
}

function HeroAdviceCell({
  hero, advice, meta, labels, living, affliction, virtue, isKept, inRaid, onToggleKeepHero,
}: {
  hero: HeroSnapshot; advice?: HeroManagementAdvice; meta?: HeroViewMeta;
  labels?: DisplayLabels | null; living: boolean; affliction: string;
  virtue: string; isKept: boolean; inRaid: boolean; onToggleKeepHero?: (guid: number) => void;
}) {
  const normalized = hero.status.toLowerCase();
  const nonLiving = NON_LIVING_BADGES[normalized];
  if (nonLiving) return <span className={`badge ${nonLiving.cls}`}>{nonLiving.label}</span>;

  const keepNode = living && (onToggleKeepHero || isKept)
    ? <KeepHeroControl guid={hero.guid} isKept={isKept} inRaid={inRaid} onToggleKeepHero={onToggleKeepHero} />
    : null;

  if (normalized === 'staffed') {
    const where = meta?.building_name_zh?.trim() || (hero.building_name ? buildingLabel(hero.building_name, labels) : '城镇设施');
    const fulfilled = isPlanFulfilledInBuilding(advice?.action, hero.building_name, meta, hero.activity_id);
    const inRelief = isStressReliefBuilding(hero.building_name);
    return (
      <div className="advice-cell">
        <span className={`badge ${fulfilled ? 'badge-safe' : 'badge-warn'}`}>
          正在{where}休整 · {fulfilled ? '已落实本周安排' : '本周免战'}
        </span>
        {affliction ? (
          <span className="advice-reason">{formatAfflictionCureHint(affliction, { buildingName: where, inReliefBuilding: inRelief })}</span>
        ) : fulfilled ? <span className="advice-reason">本周休整安排已执行，免于出战</span> : null}
        {keepNode}
      </div>
    );
  }

  if (advice) {
    const actionMeta = heroActionInfo(advice.action, meta);
    return (
      <div className="advice-cell">
        <div className="check-meta">
          <span className={`badge badge-${actionMeta.tone}`}>{actionMeta.label}</span>
          {advice.estimated_cost > 0 && <span className="badge num">约 {formatGold(advice.estimated_cost)}</span>}
          {affliction && <span className="badge badge-danger">折磨·{affliction}</span>}
          {!affliction && virtue && <span className="badge badge-safe">美德·{virtue}</span>}
        </div>
        {advice.reason.length <= 36 ? <span className="advice-reason">{advice.reason}</span> : (
          <details className="fold-details"><summary>查看理由</summary><span className="advice-reason">{advice.reason}</span></details>
        )}
        {affliction && !advice.reason.includes('折磨') && <span className="advice-reason">{formatAfflictionCureHint(affliction)}</span>}
        {keepNode}
      </div>
    );
  }

  const isDanger = meta?.stress_tone === 'danger' || hero.stress >= 100;
  return (
    <div className="advice-cell">
      {affliction ? (
        <>
          <span className="badge badge-danger">已折磨（{affliction}）· 亟需减压</span>
          <span className="advice-reason">{formatAfflictionCureHint(affliction)}</span>
        </>
      ) : isDanger ? (
        <span className="badge badge-danger">{hero.stress >= 100 ? '已达折磨警戒 · 建议休整' : '压力危急 · 建议休整'}</span>
      ) : meta?.stress_tone === 'warn' || hero.stress >= 70 ? (
        <span className="badge badge-warn">压力偏高 · 谨慎出战</span>
      ) : virtue ? (
        <span className="badge badge-safe">美德（{virtue}）· 状态极佳</span>
      ) : <span className="badge badge-safe">状态良好 · 可随时出战</span>}
      {keepNode}
    </div>
  );
}
