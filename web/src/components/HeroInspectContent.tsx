import { useEffect, useState } from 'react';
import { fetchInspect } from '../api';
import {
  afflictionLabel,
  buildingLabel,
  formatGold,
  heroActionInfo,
  heroStatusInfo,
  isHeroLiving,
  isPlanFulfilledInBuilding,
  isStressReliefBuilding,
  recruitVerdictBadgeClass,
  stressToneClass,
  virtueLabel,
} from '../format';
import type {
  DisplayLabels,
  HeroInspectData,
  HeroManagementAdvice,
  HeroSnapshot,
  HeroViewMeta,
  InspectResult,
  RecruitAdvice,
} from '../types';
import {
  HeroLoadoutCard,
  HeroSkillsCard,
  resolveCampingSkills,
  resolveCombatSkills,
  resolveTrinkets,
} from './HeroLoadoutCards';
import { formatAfflictionCureHint, HeroQuirkList } from './HeroQuirkList';
import { AlertIcon, RefreshIcon } from './Icons';

function HeroVitalsCard({
  hero, fromStageCoach, affliction, virtue, labels, meta,
}: {
  hero: HeroSnapshot; fromStageCoach: boolean; affliction: string; virtue: string;
  labels?: DisplayLabels | null; meta?: HeroViewMeta;
}) {
  const status = heroStatusInfo(hero.status, hero.building_name, labels, meta);
  const stressRounded = Math.round(hero.stress);
  const stressPct = Math.max(0, Math.min(100, (hero.stress / 200) * 100));
  const stressTone =
    affliction || meta?.stress_tone === 'danger' ? 'is-danger' : stressToneClass(hero.stress, false, meta?.stress_tone);
  const fillTone = stressTone === 'is-danger' ? 'is-danger' : stressTone === 'is-safe' ? 'is-safe' : '';
  const isStaffed = hero.status.toLowerCase() === 'staffed';
  const staffedBuilding = isStaffed
    ? (meta?.building_name_zh?.trim() || (hero.building_name ? buildingLabel(hero.building_name, labels) : '城镇设施'))
    : undefined;

  return (
    <section className="drawer-card">
      <div className="drawer-hero-head">
        <div>
          <h3 className="drawer-hero-name">{hero.name}</h3>
          <p className="score-detail">
            {hero.class_name_zh} · 决心 Lv.{hero.resolve_level}（经验 {hero.resolve_xp}
            {hero.xp_to_next > 0 ? `，距升级差 ${hero.xp_to_next}` : '，已满级'}）
          </p>
        </div>
        <div className="check-meta">
          <span className={`badge ${status.tone === 'neutral' ? '' : `badge-${status.tone}`}`}>
            {fromStageCoach ? '驿站马车待招' : status.label}
          </span>
          {(hero.dd_quests_completed ?? 0) > 0 && <span className="badge badge-accent">已通极暗</span>}
          {affliction && <span className="badge badge-danger">折磨·{affliction}</span>}
          {!affliction && virtue && <span className="badge badge-safe">美德·{virtue}</span>}
        </div>
      </div>

      <div className="drawer-vitals num">
        <div className="drawer-vital-box">
          <span className="budget-metric-label">生命值</span>
          <strong>{Math.round(hero.hp)} / {Math.round(hero.max_hp)}</strong>
          {hero.base_max_hp !== undefined && hero.base_max_hp > 0
            && Math.round(hero.base_max_hp) !== Math.round(hero.max_hp) && (
              <span className="score-detail">基础护甲基血 {Math.round(hero.base_max_hp)}</span>
            )}
        </div>
        <div className="drawer-vital-box">
          <span className="budget-metric-label">武器 / 护甲</span>
          <strong>武器 Lv.{hero.weapon_rank + 1} · 护甲 Lv.{hero.armour_rank + 1}</strong>
          <span className="score-detail">满级为 Lv.5</span>
        </div>
      </div>

      <div className="stress-cell" style={{ marginBlockStart: '0.5rem' }}>
        <div className="stress-head-line">
          <span className="budget-metric-label">压力进度（200 制）</span>
          <span className={`stress-value num ${stressTone}`}>{stressRounded} / 200</span>
        </div>
        <div className="bar-track has-stress-mark" role="progressbar" aria-label={`${hero.name} 压力值`} aria-valuenow={stressRounded} aria-valuemin={0} aria-valuemax={200}>
          <div className={`bar-fill ${fillTone}`} style={{ inlineSize: `${stressPct}%` }} />
          <span className="stress-threshold-mark" aria-hidden="true" />
        </div>
        <div className="stress-scale-hint num" aria-hidden="true">
          <span>0</span><span>100 折磨警戒</span><span>200 心脏病</span>
        </div>
        {affliction && (
          <p className="score-detail">
            {formatAfflictionCureHint(affliction, {
              buildingName: staffedBuilding,
              inReliefBuilding: isStressReliefBuilding(hero.building_name),
            })}
          </p>
        )}
      </div>
    </section>
  );
}

function HeroAdviceCard({
  hero, management, recruit, labels, meta,
}: {
  hero: HeroSnapshot; management: HeroManagementAdvice | null; recruit: RecruitAdvice | null;
  labels?: DisplayLabels | null; meta?: HeroViewMeta;
}) {
  const activeManagement = isHeroLiving(hero.status) ? management : null;
  if (!activeManagement && !recruit) return null;

  const isStaffed = hero.status.toLowerCase() === 'staffed';
  const where = meta?.building_name_zh?.trim()
    || (hero.building_name ? buildingLabel(hero.building_name, labels) : '城镇设施');
  const fulfilledPlan = isStaffed
    && isPlanFulfilledInBuilding(activeManagement?.action, hero.building_name, meta, hero.activity_id);
  const actionMeta = activeManagement ? heroActionInfo(activeManagement.action, meta) : null;

  return (
    <section className="drawer-card">
      <h3 className="drawer-section-title">军师评估与处置建议</h3>
      {activeManagement && actionMeta && (
        <div className="drawer-subblock">
          <div className="check-meta">
            {fulfilledPlan ? (
              <span className="badge badge-safe">正在{where}休整 · 已落实本周安排</span>
            ) : isStaffed ? (
              <span className="badge badge-warn">正在{where}休整 · 本周免战</span>
            ) : (
              <span className={`badge badge-${actionMeta.tone}`}>{actionMeta.label}</span>
            )}
            {!isStaffed && activeManagement.estimated_cost > 0 && (
              <span className="badge num">预估 {formatGold(activeManagement.estimated_cost)}</span>
            )}
          </div>
          <p className="score-detail">{activeManagement.reason}</p>
        </div>
      )}
      {recruit && (
        <div className="drawer-subblock">
          <div className="check-meta">
            <span className={`badge ${recruitVerdictBadgeClass(recruit.verdict_tone, recruit.verdict)}`}>
              {recruit.verdict}
            </span>
            <span className="badge num">招募评分 {recruit.score.toFixed(1)}</span>
          </div>
          {recruit.reasons.length > 0 && (
            <ul className="recruit-reasons">
              {recruit.reasons.map((reason, idx) => <li key={idx}>{reason}</li>)}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

export function HeroInspectContent({
  guid, labels, meta,
}: { guid: number; labels?: DisplayLabels | null; meta?: HeroViewMeta }) {
  const [result, setResult] = useState<InspectResult<HeroInspectData> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setResult(null);

    fetchInspect<HeroInspectData>('hero', guid, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setResult(res);
        setLoading(false);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : '加载英雄详情失败，请重试');
        setLoading(false);
      });

    return () => controller.abort();
  }, [guid, reloadKey]);

  if (loading) {
    return (
      <div className="drawer-skeleton" aria-busy="true" aria-label="正在加载英雄详情">
        <div className="skeleton" style={{ blockSize: 56 }} />
        <div className="skeleton" style={{ blockSize: 120 }} />
        <div className="skeleton" style={{ blockSize: 140 }} />
      </div>
    );
  }

  if (error || !result?.data?.hero) {
    return (
      <div className="alert-banner is-danger" role="alert">
        <div className="alert-lead">
          <AlertIcon size={16} />
          <span>{error || '未读取到该英雄的结构化信息。'}</span>
        </div>
        <button type="button" className="btn btn-compact" onClick={() => setReloadKey((k) => k + 1)}>
          <RefreshIcon size={14} /><span>重试加载</span>
        </button>
      </div>
    );
  }

  const { data } = result;
  const affliction = meta?.affliction_name_zh?.trim()
    || afflictionLabel(data.affliction_name_zh) || afflictionLabel(data.hero.affliction_type_id);
  const virtue = meta?.virtue_name_zh?.trim()
    || virtueLabel(data.virtue_name_zh) || virtueLabel(data.hero.virtue_type_id);

  return (
    <div className="drawer-stack">
      <HeroVitalsCard hero={data.hero} fromStageCoach={data.from_stage_coach} affliction={affliction} virtue={virtue} labels={labels} meta={meta} />
      <HeroSkillsCard skills={resolveCombatSkills(data)} />
      <HeroLoadoutCard trinkets={resolveTrinkets(data)} campingSkills={resolveCampingSkills(data)} />
      <HeroQuirkList quirks={data.hero.quirks} descriptions={data.quirk_descriptions ?? {}} />
      <HeroAdviceCard hero={data.hero} management={data.management_advice ?? null} recruit={data.recruit_advice ?? null} labels={labels} meta={meta} />
    </div>
  );
}
