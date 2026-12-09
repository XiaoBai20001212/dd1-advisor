import { useMemo } from 'react';
import { CheckIcon, ShieldIcon } from './Icons';
import {
  BuildingsStatusPanel,
  DungeonLevelsPanel,
  TrinketsOverview,
  UpgradePriorityPanel,
} from './HamletInfrastructure';
import { QuirkChip, RosterTable } from './RosterTable';
import { buildingLabel, recruitVerdictBadgeClass } from '../format';
import type {
  DisplayLabels,
  HeroSnapshot,
  PlanApiResponse,
  RecruitAdvice,
  RosterSortKey,
  ScenarioConstraints,
} from '../types';

interface HamletTabProps {
  data: PlanApiResponse;
  labels: DisplayLabels | null;
  rosterSortBy: RosterSortKey;
  onChangeRosterSortBy: (sort: RosterSortKey) => void;
  onInspectHero: (guid: number) => void;
  constraints?: ScenarioConstraints;
  inRaid?: boolean;
  onToggleKeepHero?: (guid: number) => void;
  onTogglePinAction?: (actionId: string) => void;
  onToggleBanAction?: (actionId: string) => void;
}

const DECORATIVE_BUILDINGS = new Set(['arena', 'circus', 'graveyard', 'statue']);

export function HamletTab({
  data,
  labels,
  rosterSortBy,
  onChangeRosterSortBy,
  onInspectHero,
  constraints,
  inRaid = false,
  onToggleKeepHero,
  onTogglePinAction,
  onToggleBanAction,
}: HamletTabProps) {
  const { snapshot, plan } = data;
  const advice = plan.hamlet_advice;

  const rosterByGuid = useMemo(() => {
    const map = new Map<number, HeroSnapshot>();
    for (const h of snapshot.roster) map.set(h.guid, h);
    return map;
  }, [snapshot.roster]);

  const coachByGuid = useMemo(() => {
    const map = new Map<number, HeroSnapshot>();
    for (const h of snapshot.stage_coach_recruits) map.set(h.guid, h);
    return map;
  }, [snapshot.stage_coach_recruits]);

  const functionalBuildings = useMemo(
    () => snapshot.buildings.filter((b) => !DECORATIVE_BUILDINGS.has(b.id)),
    [snapshot.buildings],
  );

  return (
    <div className="tabpanel-inner">
      <RosterTable
        roster={snapshot.roster}
        management={advice.hero_management}
        heroMeta={data.hero_meta}
        labels={labels}
        sortBy={rosterSortBy}
        onChangeSortBy={onChangeRosterSortBy}
        onInspectHero={onInspectHero}
        constraints={constraints}
        inRaid={inRaid}
        onToggleKeepHero={onToggleKeepHero}
      />

      <RecruitsSection
        recruits={advice.recruits}
        coachByGuid={coachByGuid}
        rosterByGuid={rosterByGuid}
        labels={labels}
        onInspectHero={onInspectHero}
      />

      <DungeonLevelsPanel
        dungeonLevels={snapshot.dungeon_levels}
        totalQuestsFinished={snapshot.total_quests_finished}
        labels={labels}
      />

      <div className="hamlet-two-col">
        <BuildingsStatusPanel buildings={functionalBuildings} labels={labels} />
        <UpgradePriorityPanel priorities={advice.building_priorities} labels={labels} />
      </div>

      <TrinketsOverview
        storage={snapshot.trinket_storage}
        nomad={snapshot.nomad_wagon_trinkets}
        nomadAdvice={advice.nomad_trinket_advice}
        labels={labels}
        constraints={constraints}
        inRaid={inRaid}
        onTogglePinAction={onTogglePinAction}
        onToggleBanAction={onToggleBanAction}
      />
    </div>
  );
}

function RecruitsSection({
  recruits,
  coachByGuid,
  rosterByGuid,
  labels,
  onInspectHero,
}: {
  recruits: RecruitAdvice[];
  coachByGuid: Map<number, HeroSnapshot>;
  rosterByGuid: Map<number, HeroSnapshot>;
  labels: DisplayLabels | null;
  onInspectHero: (guid: number) => void;
}) {
  const coachName = buildingLabel('stage_coach', labels);

  return (
    <section className="panel">
      <div className="panel-header">
        <h2 className="panel-title">
          <ShieldIcon size={16} />
          <span>{coachName}待招新人（{recruits.length} 人）</span>
        </h2>
        <span className="badge">实时同步招募状态</span>
      </div>

      <div className="panel-body">
        {recruits.length === 0 ? (
          <p className="score-detail">本周{coachName}暂无剩余待招新人。</p>
        ) : (
          <div className="recruit-grid">
            {recruits.map((rec) => {
              const inRoster = rosterByGuid.get(rec.guid);
              const inCoach = coachByGuid.get(rec.guid);
              const snap = inRoster ?? inCoach;
              const verdictTone = recruitVerdictBadgeClass(rec.verdict_tone, rec.verdict);

              return (
                <article
                  key={rec.guid}
                  className={`recruit-card ${inRoster ? 'is-recruited' : ''}`}
                >
                  <div className="recruit-head">
                    <div>
                      <div className="hero-name-row">
                        <button
                          type="button"
                          className="hero-name-btn slot-hero-name"
                          onClick={() => onInspectHero(rec.guid)}
                          disabled={!snap}
                          title={snap ? `查看 ${rec.name} 详情` : '英雄已不在当前存档中'}
                        >
                          {rec.name}
                        </button>
                        <span className="slot-hero-sub">
                          {rec.class_name_zh} · #{rec.guid}
                        </span>
                      </div>
                      <div className="hero-cell-sub">
                        {inRoster ? (
                          <span className="badge badge-safe">
                            <CheckIcon size={11} />
                            <span>已招募入队</span>
                          </span>
                        ) : !inCoach ? (
                          <span className="badge">已离开马车</span>
                        ) : null}
                        <span className={`badge ${verdictTone}`}>{rec.verdict}</span>
                        {snap && <span className="badge num">Lv.{snap.resolve_level}</span>}
                      </div>
                    </div>
                    <span className="recruit-score num">{rec.score.toFixed(1)}</span>
                  </div>

                  {snap && snap.quirks.length > 0 && (
                    <div className="quirk-wrap">
                      {snap.quirks.map((q) => (
                        <QuirkChip key={`${rec.guid}-${q.id}`} quirk={q} />
                      ))}
                    </div>
                  )}

                  {rec.reasons.length > 0 && (
                    <details className="fold-details">
                      <summary>评分依据（{rec.reasons.length}）</summary>
                      <ul className="recruit-reasons">
                        {rec.reasons.map((reason, idx) => (
                          <li key={`${rec.guid}-r-${idx}`}>{reason}</li>
                        ))}
                      </ul>
                    </details>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
