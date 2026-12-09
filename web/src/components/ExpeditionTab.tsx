import { useMemo } from 'react';
import { ChecklistPanel } from './ChecklistPanel';
import { PartyFormation } from './PartyFormation';
import { ProvisionsPanel } from './ProvisionsPanel';
import { ScoreBreakdownPanel } from './ScoreBreakdownPanel';
import {
  difficultyLabel, dungeonLabel, formatCompactGold, formatGold, lengthLabel,
  questTypeLabel, riskLevelInfo, strategyRoleLabel,
} from '../format';
import type {
  DisplayLabels, HeroSnapshot, PlanApiResponse, ProvisionTier, QuestRecommendation,
  RiskMode, ScenarioConstraints, SimulationDelta, StyleDiffResponse, TorchStrategy,
} from '../types';

interface ExpeditionTabProps {
  data: PlanApiResponse;
  baseData: PlanApiResponse;
  anchorRoutes: QuestRecommendation[];
  labels: DisplayLabels | null;
  styleDiff: StyleDiffResponse | null;
  activeRiskMode: RiskMode;
  baseTorchStrategy?: TorchStrategy | null;
  constraints: ScenarioConstraints;
  isPreviewActive: boolean;
  isSimulating: boolean;
  isMutating?: boolean;
  inRaid?: boolean;
  lockedConstraintsSummary?: string | null;
  delta: SimulationDelta | null;
  selectedRank: number;
  onSelectRoute: (route: QuestRecommendation, rank: number) => void;
  onPreviewRiskMode: (mode: RiskMode) => void;
  onClearLockedConstraints?: () => void;
  provisionTier: ProvisionTier;
  onChangeProvisionTier: (tier: ProvisionTier) => void;
  onTogglePinHero: (guid: number) => void;
  onToggleBanHero: (guid: number) => void;
  onSetTorch: (strategy: TorchStrategy | null) => void;
  onSetReserveFloor: (gold: number | null) => void;
  onToggleBanAction: (actionId: string) => void;
  onInspectHero: (guid: number) => void;
  onInspectCurios: (dungeon: string, dungeonName: string) => void;
}

export function ExpeditionTab(props: ExpeditionTabProps) {
  const {
    data, baseData, anchorRoutes, labels, styleDiff, activeRiskMode, baseTorchStrategy, constraints,
    isPreviewActive, isSimulating, isMutating = false, inRaid = false, lockedConstraintsSummary, delta,
    selectedRank, onSelectRoute, onPreviewRiskMode, onClearLockedConstraints, provisionTier,
    onChangeProvisionTier, onTogglePinHero, onToggleBanHero, onSetTorch, onSetReserveFloor,
    onToggleBanAction, onInspectHero, onInspectCurios,
  } = props;

  const baseRoutes = baseData.plan.quest_recommendations.slice(0, 3);
  const liveRoutes = data.plan.quest_recommendations.slice(0, 3);

  const { displayRoutes, selectedRoute } = useMemo(() => {
    const pinnedIdx = constraints.pin_quest_index;
    if (pinnedIdx == null) {
      return { displayRoutes: liveRoutes, selectedRoute: liveRoutes.find((r) => r.rank === selectedRank) ?? liveRoutes[0] ?? null };
    }
    const anchor = anchorRoutes.length > 0 ? anchorRoutes : activeRiskMode === baseData.risk_mode ? baseRoutes : [];
    const simPinned = liveRoutes.find((r) => r.quest_index === pinnedIdx) ?? liveRoutes[0] ?? null;
    if (anchor.length === 0 || !anchor.some((r) => r.quest_index === pinnedIdx)) {
      return { displayRoutes: liveRoutes, selectedRoute: simPinned };
    }
    const merged = anchor.map((r) => (r.quest_index === pinnedIdx && simPinned ? { ...simPinned, rank: r.rank } : r));
    return { displayRoutes: merged, selectedRoute: merged.find((r) => r.quest_index === pinnedIdx) ?? simPinned };
  }, [activeRiskMode, anchorRoutes, baseData.risk_mode, baseRoutes, constraints.pin_quest_index, liveRoutes, selectedRank]);

  const rosterLookup = useMemo(() => new Map<number, HeroSnapshot>(data.snapshot.roster.map((h) => [h.guid, h])), [data.snapshot.roster]);
  const coachLookup = useMemo(() => new Map<number, HeroSnapshot>(data.snapshot.stage_coach_recruits.map((h) => [h.guid, h])), [data.snapshot.stage_coach_recruits]);
  const embarkInfo = useMemo(() => {
    const item = data.plan.checklist.find((i) => !i.completed && (i.matcher?.kind === 'embark_quest' || i.category.toLowerCase() === 'quest'));
    return item ? { questId: item.matcher?.kind === 'embark_quest' ? item.matcher.quest_id : null, gold: item.cost_gold } : { questId: null, gold: null };
  }, [data.plan.checklist]);

  const isSyncedRoute = Boolean(
    selectedRoute && (constraints.pin_quest_index != null
      ? selectedRoute.quest_index === constraints.pin_quest_index
      : (embarkInfo.questId ? selectedRoute.quest_id === embarkInfo.questId : selectedRoute.rank === 1)),
  );
  const selectedDungeonName = selectedRoute ? (selectedRoute.dungeon_name_zh || dungeonLabel(selectedRoute.dungeon, labels)) : '';
  const activeRouteLabel = selectedRoute
    ? `#${selectedRoute.rank} ${selectedDungeonName}·${lengthLabel(selectedRoute.length)}${questTypeLabel(selectedRoute.quest_type, labels)}`
    : '暂无路线';

  return (
    <div className="expedition-layout">
      <ChecklistPanel
        checklist={data.plan.checklist}
        budgetSummary={data.plan.budget_summary}
        liveGold={data.snapshot.wallet.gold}
        lockedAt={data.locked_at}
        provisionTier={provisionTier}
        selectedProvisions={selectedRoute?.provisions ?? liveRoutes[0]?.provisions}
        labels={labels}
        activeRouteLabel={activeRouteLabel}
        activeRiskMode={activeRiskMode}
        isPreviewActive={isPreviewActive}
        isSimulating={isSimulating}
        skipTownSpending={Boolean(constraints.skip_town_spending)}
        delta={delta}
        bannedActions={constraints.ban_actions}
        inRaid={inRaid}
        isMutating={isMutating}
        lockedConstraintsSummary={lockedConstraintsSummary}
        onClearLockedConstraints={onClearLockedConstraints}
        onToggleBanAction={onToggleBanAction}
      />

      <div className="routes-column">
        {styleDiff?.has_divergence && (
          <StyleDivergenceBar styleDiff={styleDiff} activeRiskMode={activeRiskMode} inRaid={inRaid} onPreviewRiskMode={onPreviewRiskMode} />
        )}

        <RouteCardsRow
          routes={displayRoutes}
          labels={labels}
          selectedQuestIndex={selectedRoute?.quest_index ?? null}
          lockedQuestIndex={baseData.active_constraints?.pin_quest_index ?? null}
          onSelect={onSelectRoute}
        />

        {selectedRoute ? (
          <div className="detail-split-grid">
            <PartyFormation
              party={selectedRoute.party}
              rosterLookup={rosterLookup}
              coachLookup={coachLookup}
              heroMeta={data.hero_meta}
              labels={labels}
              torchStrategy={constraints.torch_strategy}
              baseTorchStrategy={baseTorchStrategy}
              effectiveTorch={selectedRoute.physics_metrics?.torch_strategy}
              reserveFloor={constraints.gold_reserve_floor}
              pinnedHeroes={constraints.pin_heroes}
              bannedHeroes={constraints.ban_heroes}
              inRaid={inRaid}
              onSetTorch={onSetTorch}
              onSetReserveFloor={onSetReserveFloor}
              onTogglePinHero={onTogglePinHero}
              onToggleBanHero={onToggleBanHero}
              onInspectHero={onInspectHero}
              footer={
                <details className="fold-panel fold-details">
                  <summary>展开物理指标明细、阵型思路与 Boss/怪癖校核</summary>
                  <div className="fold-panel-body">
                    {selectedRoute.summary && <p className="score-detail">{selectedRoute.summary}</p>}
                    <ScoreBreakdownPanel
                      embedded
                      strategyRole={selectedRoute.strategy_role}
                      strategyLabelZh={selectedRoute.strategy_label_zh}
                      riskLevel={selectedRoute.risk_level}
                      physicsMetrics={selectedRoute.physics_metrics}
                      bossChecks={selectedRoute.boss_checks}
                      unquantifiedNotes={selectedRoute.unquantified_notes}
                    />
                    {selectedRoute.party.some((m) => m.role_note.trim()) && (
                      <ul className="note-list">
                        {selectedRoute.party.filter((m) => m.role_note.trim()).map((m) => (
                          <li key={`rn-${m.hero_guid}`} className="note-item">
                            <strong>{m.position}号 {m.name}：</strong>
                            <span>{m.role_note}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </details>
              }
            />

            <ProvisionsPanel
              dungeon={selectedRoute.dungeon}
              dungeonName={selectedDungeonName}
              routeRank={selectedRoute.rank}
              isLockedEmbarkRoute={isSyncedRoute}
              provisions={selectedRoute.provisions}
              tier={provisionTier}
              recommendedTier={selectedRoute.recommended_provision_tier}
              onChangeTier={onChangeProvisionTier}
              checklistProvisionGold={embarkInfo.gold}
              onInspectCurios={onInspectCurios}
            />
          </div>
        ) : (
          <section className="panel">
            <div className="panel-body">
              <p className="score-detail">
                当前存档未生成可推荐副本（可能正在地牢中或本周无可用编队）。返回城镇后点击顶栏刷新即可重算路线。
              </p>
            </div>
          </section>
        )}
      </div>
    </div>
  );
}

function StyleDivergenceBar({ styleDiff, activeRiskMode, inRaid, onPreviewRiskMode }: {
  styleDiff: StyleDiffResponse; activeRiskMode: RiskMode; inRaid: boolean; onPreviewRiskMode: (mode: RiskMode) => void;
}) {
  return (
    <details className="style-diff-bar">
      <summary>
        <span>风格分叉提示：{styleDiff.summary_zh || '「保守 / 标准 / 激进」本周城镇操作存在差异'}</span>
        <span className="style-diff-toggle">查看对比</span>
      </summary>
      <div className="style-diff-grid">
        {styleDiff.styles.map((entry) => (
          <div key={entry.risk_mode} className={`style-diff-col ${entry.differs_from_current ? 'is-diff' : ''}`}>
            <div className="route-card-top">
              <strong>{entry.label_zh}</strong>
              <span className="num">{formatGold(entry.planned_spend)}</span>
            </div>
            <div className="route-subtitle">{entry.top_quest_title_zh || '无推荐副本'}</div>
            <div className="score-detail">
              {entry.town_action_titles_zh.length > 0 ? entry.town_action_titles_zh.join(' · ') : '无额外城镇花销'}
            </div>
            <div>
              {entry.risk_mode === activeRiskMode ? (
                <span className="badge badge-accent">当前风格</span>
              ) : (
                <button type="button" className="btn btn-micro" disabled={inRaid} onClick={() => onPreviewRiskMode(entry.risk_mode)}>
                  试算「{entry.label_zh}」
                </button>
              )}
            </div>
          </div>
        ))}
      </div>
    </details>
  );
}

function RouteCardsRow({ routes, labels, selectedQuestIndex, lockedQuestIndex, onSelect }: {
  routes: QuestRecommendation[]; labels: DisplayLabels | null;
  selectedQuestIndex: number | null; lockedQuestIndex: number | null;
  onSelect: (route: QuestRecommendation, rank: number) => void;
}) {
  if (routes.length === 0) return null;
  return (
    <section aria-label="本周推荐路线 Top 3">
      <div className="route-cards">
        {routes.map((route) => {
          const isSelected = route.quest_index === selectedQuestIndex;
          const m = route.physics_metrics;
          const risk = riskLevelInfo(route.risk_level);
          const roleText = strategyRoleLabel(route.strategy_role, route.strategy_label_zh);
          const dungeonZh = route.dungeon_name_zh || dungeonLabel(route.dungeon, labels);
          const rewardTag = extractCompactRewardTag(route.summary);
          const t1 = Math.round(Number.isFinite(m?.t1_suppression_pct) ? m.t1_suppression_pct : 0);
          const aff = Math.round(Number.isFinite(m?.affliction_risk_pct) ? m.affliction_risk_pct : 0);
          const dd = Math.round(Number.isFinite(m?.deaths_door_risk_pct) ? m.deaths_door_risk_pct : 0);
          const net = Number.isFinite(m?.expected_net_cashflow) ? m.expected_net_cashflow : 0;

          return (
            <button
              key={`${route.rank}-${route.quest_id}`}
              type="button"
              className={`route-card ${isSelected ? 'is-selected' : ''}`}
              aria-pressed={isSelected}
              title={route.summary || undefined}
              onClick={() => onSelect(route, route.rank)}
            >
              <div className="route-card-top">
                <span className="route-title">
                  #{route.rank} {dungeonZh} · {lengthLabel(route.length)}
                  {lockedQuestIndex === route.quest_index ? ' · 已锁' : ''}
                </span>
                <span className={`badge badge-${risk.tone}`}>{roleText}</span>
              </div>
              <div className="route-subtitle">
                {difficultyLabel(route.difficulty)} · {questTypeLabel(route.quest_type, labels)}
                {rewardTag ? ` · 奖 ${rewardTag}` : ''}
              </div>
              <div className="route-metrics-grid num">
                <div className="route-metric-cell">
                  <span className="route-metric-lbl">首轮压制</span>
                  <span className={`route-metric-val ${t1 >= 70 ? 'is-good' : t1 < 45 ? 'is-bad' : ''}`}>{t1}%</span>
                </div>
                <div className="route-metric-cell">
                  <span className="route-metric-lbl">折磨风险</span>
                  <span className={`route-metric-val ${aff <= 10 ? 'is-good' : aff >= 25 ? 'is-bad' : 'is-warn'}`}>{aff}%</span>
                </div>
                <div className="route-metric-cell">
                  <span className="route-metric-lbl">死门风险</span>
                  <span className={`route-metric-val ${dd <= 1 ? 'is-good' : dd >= 5 ? 'is-bad' : 'is-warn'}`}>{dd}%</span>
                </div>
                <div className="route-metric-cell">
                  <span className="route-metric-lbl">预计净赚</span>
                  <span className={`route-metric-val ${net >= 0 ? 'is-good' : 'is-bad'}`}>{formatCompactGold(net)}</span>
                </div>
              </div>
            </button>
          );
        })}
      </div>
    </section>
  );
}

function extractCompactRewardTag(summary?: string): string {
  if (!summary) return '';
  const m = /奖励\s*([^，。（(]+)/.exec(summary);
  if (!m) return '';
  const parts = m[1].split('+').map((s) => s.trim()).filter(Boolean);
  const nonGold = parts.filter((p) => !/^\d[\d,]*\s*金/.test(p));
  const picked = (nonGold.length > 0 ? nonGold : parts).slice(0, 2);
  return picked.join(' / ');
}
