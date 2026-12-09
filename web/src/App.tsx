import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertBanners } from './components/AlertBanners';
import { ExpeditionTab } from './components/ExpeditionTab';
import { HamletTab } from './components/HamletTab';
import { AlertIcon, CheckIcon, RefreshIcon, ScanIcon, TorchIcon } from './components/Icons';
import { InspectDrawer, type InspectTarget } from './components/InspectDrawer';
import { LoadingSkeleton } from './components/LoadingSkeleton';
import { PlanningTab } from './components/PlanningTab';
import { TopBar } from './components/TopBar';
import { summarizeLockedConstraints, WhatIfBar } from './components/WhatIfBar';
import { normalizeProvisionTier, profileSlotLabel } from './format';
import { useAdvisorData } from './hooks/useAdvisorData';
import { useUserPrefs } from './hooks/useUserPrefs';
import { isConstraintsEmpty, useWhatIf } from './hooks/useWhatIf';
import { buildWhatIfLookups, computeRestoreDecision } from './hooks/whatIfHelpers';
import type {
  ActiveTab, PlanApiResponse, ProvisionTier, QuestRecommendation, RiskMode, RosterSortKey, StatusResponse,
} from './types';

const TAB_TITLES: Record<ActiveTab, string> = { expedition: '本周出征与行动', hamlet: '庄园体检与基建', planning: '复盘与终局规划' };
const DEFAULT_INIT_MESSAGE = '后端正在扫描本地游戏真值库、读取存档并计算本周策略，就绪后页面会自动刷新。';

function readTabFromLocation(): ActiveTab {
  const p = new URLSearchParams(window.location.search).get('tab');
  return p === 'hamlet' || p === 'planning' || p === 'expedition' ? p : 'expedition';
}
function syncTabToUrl(tab: ActiveTab) {
  const url = new URL(window.location.href);
  if (url.searchParams.get('tab') === tab) return;
  url.searchParams.set('tab', tab);
  window.history.replaceState(null, '', url.toString());
}

export function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>(readTabFromLocation);
  const [rosterSortBy, setRosterSortBy] = useState<RosterSortKey>('default');
  const [inspectTarget, setInspectTarget] = useState<InspectTarget | null>(null);
  const [anchorState, setAnchorState] = useState<{ key: string; routes: QuestRecommendation[] }>({ key: '', routes: [] });
  const [seenActions, setSeenActions] = useState<{ weekKey: string; map: Record<string, string> }>({ weekKey: '', map: {} });
  const restoredKeyRef = useRef('');

  const advisor = useAdvisorData();
  const prefs = useUserPrefs();
  const { data: baseData, loadBrief, applyCommittedPlan, showToast } = advisor;
  const {
    preferredRiskMode, setPreferredRiskMode, getSelectedRouteRank, getSelectedRouteQuestIndex,
    setSelectedRouteRank, getProvisionTierOverride, setProvisionTierOverride,
  } = prefs;
  const profileKey = advisor.status?.profile_key || advisor.status?.profile_slot || 'default';
  const week = baseData?.week ?? 0;
  const weekKey = week > 0 ? `${profileKey}::${week}` : '';

  const handleCommitted = useCallback((committed: PlanApiResponse) => {
    applyCommittedPlan(committed);
    setPreferredRiskMode(committed.risk_mode);
    setSelectedRouteRank(profileKey, committed.week, 1);
    setAnchorState({ key: '', routes: [] });
  }, [applyCommittedPlan, profileKey, setPreferredRiskMode, setSelectedRouteRank]);

  const whatIf = useWhatIf({ basePlan: baseData, onCommitted: handleCommitted, onNotify: showToast });
  const { baseConstraints, previewRiskMode, previewRoute, restoreDraft } = whatIf;
  const effectiveData = whatIf.effectiveApiData ?? baseData;
  const inRaid = Boolean(baseData?.snapshot.in_raid);
  const selectedRouteRank = week > 0 ? (getSelectedRouteRank(profileKey, week) ?? 1) : 1;
  const anchorKey = baseData ? `${baseData.week}::${baseData.plan.plan_id}::${whatIf.activeRiskMode}` : '';

  useEffect(() => {
    if (!baseData || !effectiveData || !anchorKey || whatIf.isSimulating) return;
    if (effectiveData.risk_mode !== whatIf.activeRiskMode) return;
    const live = effectiveData.plan.quest_recommendations.slice(0, 3);
    if (live.length === 0) return;
    if (whatIf.constraints.pin_quest_index != null && (whatIf.isPreviewActive || live.length < 2)) return;
    setAnchorState((prev) => (
      prev.key === anchorKey &&
      prev.routes.length === live.length &&
      prev.routes.every((r, i) => r.quest_index === live[i].quest_index && r.rank === live[i].rank)
        ? prev
        : { key: anchorKey, routes: live }
    ));
  }, [
    anchorKey, baseData, effectiveData, whatIf.activeRiskMode,
    whatIf.constraints.pin_quest_index, whatIf.isPreviewActive, whatIf.isSimulating,
  ]);

  const anchorRoutes = anchorState.key === anchorKey ? anchorState.routes : [];
  const activeRoute = useMemo(() => {
    const recs = effectiveData?.plan.quest_recommendations ?? [];
    if (whatIf.constraints.pin_quest_index != null) {
      return recs.find((r) => r.quest_index === whatIf.constraints.pin_quest_index) ?? recs[0] ?? null;
    }
    return recs.find((r) => r.rank === selectedRouteRank) ?? recs[0] ?? null;
  }, [effectiveData, selectedRouteRank, whatIf.constraints.pin_quest_index]);

  const activeQuestId = activeRoute?.quest_id ?? '';
  const recommendedTier = normalizeProvisionTier(activeRoute?.recommended_provision_tier);
  const provisionTier: ProvisionTier =
    (week > 0 && activeQuestId ? getProvisionTierOverride(profileKey, week, activeQuestId) : null) ?? recommendedTier;

  const restoreKey = baseData ? `${profileKey}::${baseData.week}::${baseData.plan.plan_id}` : '';
  useEffect(() => {
    if (!baseData || !restoreKey || restoredKeyRef.current === restoreKey) return undefined;
    if (baseData.snapshot.in_raid) {
      restoredKeyRef.current = restoreKey;
      return undefined;
    }
    const decision = computeRestoreDecision({
      baseData, baseConstraints, preferredRiskMode,
      savedRank: getSelectedRouteRank(profileKey, baseData.week),
      savedQuestIndex: getSelectedRouteQuestIndex(profileKey, baseData.week),
    });
    const timer = window.setTimeout(() => {
      restoredKeyRef.current = restoreKey;
      if (decision.resetRankToOne) setSelectedRouteRank(profileKey, baseData.week, 1);
      if (decision.draftConstraints) restoreDraft(decision.draftConstraints, decision.draftRiskMode);
    }, 0);
    return () => window.clearTimeout(timer);
  }, [
    baseConstraints, baseData, getSelectedRouteQuestIndex, getSelectedRouteRank,
    preferredRiskMode, profileKey, restoreDraft, restoreKey, setSelectedRouteRank,
  ]);

  const handleSelectTab = useCallback((tab: ActiveTab) => {
    setActiveTab(tab);
    syncTabToUrl(tab);
  }, []);

  useEffect(() => {
    syncTabToUrl(activeTab);
    const onPop = () => setActiveTab(readTabFromLocation());
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, [activeTab]);

  useEffect(() => {
    const label = baseData && baseData.week > 0
      ? `${TAB_TITLES[activeTab]} | ${baseData.snapshot.estate_name.trim() || '暗黑地牢军师'} · 第 ${baseData.week} 周`
      : advisor.connectionState === 'initializing'
        ? '正在扫描本地游戏与存档 | 暗黑地牢军师'
        : advisor.connectionState === 'init_error'
          ? '初始化失败 | 暗黑地牢军师'
          : `${TAB_TITLES[activeTab]} | 暗黑地牢军师`;
    document.title = label;
  }, [activeTab, advisor.connectionState, baseData]);

  useEffect(() => {
    if (activeTab === 'planning' && baseData && !advisor.brief) void loadBrief();
  }, [activeTab, baseData, advisor.brief, loadBrief]);

  const handleSelectRoute = useCallback((route: QuestRecommendation, rank: number) => {
    if (inRaid) return;
    if (week > 0) setSelectedRouteRank(profileKey, week, rank, rank > 1 ? route.quest_index : null);
    const basePin = baseConstraints.pin_quest_index;
    if (rank === 1) {
      if (whatIf.constraints.pin_quest_index !== basePin) previewRoute(basePin ?? null);
    } else if (whatIf.constraints.pin_quest_index !== route.quest_index) {
      previewRoute(route.quest_index);
    }
  }, [baseConstraints.pin_quest_index, inRaid, previewRoute, profileKey, setSelectedRouteRank, week, whatIf.constraints.pin_quest_index]);

  const handlePreviewRiskMode = useCallback((mode: RiskMode) => {
    setPreferredRiskMode(mode);
    if (week > 0) setSelectedRouteRank(profileKey, week, 1);
    previewRiskMode(mode);
  }, [previewRiskMode, profileKey, setPreferredRiskMode, setSelectedRouteRank, week]);

  const handleClearRoute = useCallback(() => {
    if (week > 0) setSelectedRouteRank(profileKey, week, 1);
    previewRoute(null);
  }, [previewRoute, profileKey, setSelectedRouteRank, week]);

  const handleEmbarkAsIs = useCallback(() => {
    whatIf.embarkAsIs(!whatIf.constraints.skip_town_spending);
    if (activeTab !== 'expedition') handleSelectTab('expedition');
  }, [activeTab, handleSelectTab, whatIf]);

  const handleResetWhatIf = useCallback(() => {
    whatIf.reset();
    if (baseData) {
      setPreferredRiskMode(baseData.risk_mode);
      setSelectedRouteRank(profileKey, baseData.week, 1);
    }
  }, [baseData, profileKey, setPreferredRiskMode, setSelectedRouteRank, whatIf]);

  const handleReplan = useCallback(() => {
    const mode = whatIf.activeRiskMode;
    if (week > 0) setSelectedRouteRank(profileKey, week, 1);
    whatIf.reset();
    setAnchorState({ key: '', routes: [] });
    setPreferredRiskMode(mode);
    void advisor.handleReplan(mode);
  }, [advisor, profileKey, setPreferredRiskMode, setSelectedRouteRank, week, whatIf]);

  const handleClearLockedConstraints = useCallback(() => {
    if (week > 0) setSelectedRouteRank(profileKey, week, 1);
    setAnchorState({ key: '', routes: [] });
    void advisor.handleReplan(baseData?.risk_mode);
  }, [advisor, baseData?.risk_mode, profileKey, setSelectedRouteRank, week]);

  const handleChangeProvisionTier = useCallback((tier: ProvisionTier) => {
    if (week > 0 && activeQuestId) setProvisionTierOverride(profileKey, week, activeQuestId, tier);
  }, [activeQuestId, profileKey, setProvisionTierOverride, week]);

  const { heroNames, currentActionTitles, questTitles } = useMemo(
    () => buildWhatIfLookups(baseData, effectiveData, whatIf.delta, advisor.labels),
    [advisor.labels, baseData, effectiveData, whatIf.delta],
  );

  useEffect(() => {
    if (!weekKey || currentActionTitles.size === 0) return;
    setSeenActions((prev) => {
      const base = prev.weekKey === weekKey ? prev.map : {};
      let changed = prev.weekKey !== weekKey;
      const next = { ...base };
      for (const [k, v] of currentActionTitles) {
        if (next[k] !== v) {
          next[k] = v;
          changed = true;
        }
      }
      return changed ? { weekKey, map: next } : prev;
    });
  }, [currentActionTitles, weekKey]);

  const actionTitles = useMemo(() => {
    const merged = new Map<string, string>(seenActions.weekKey === weekKey ? Object.entries(seenActions.map) : []);
    for (const [k, v] of currentActionTitles) merged.set(k, v);
    return merged;
  }, [currentActionTitles, seenActions, weekKey]);

  const lockedConstraintsSummary = useMemo(
    () => (baseData && !isConstraintsEmpty(baseConstraints) ? summarizeLockedConstraints(baseConstraints, questTitles) : null),
    [baseConstraints, baseData, questTitles],
  );

  const handleInspectHero = useCallback((guid: number) => setInspectTarget({ kind: 'hero', guid }), []);
  const handleInspectCurios = useCallback((dungeon: string, dungeonName: string) => setInspectTarget({ kind: 'curio', dungeon, dungeonName }), []);
  const handleCloseInspect = useCallback(() => setInspectTarget(null), []);
  const showColdStartSkeleton = !baseData && (advisor.loading || advisor.connectionState === 'initializing');

  return (
    <div className="app-shell">
      <a href="#main-content" className="skip-link visually-hidden">跳至主内容</a>

      <TopBar
        data={effectiveData} status={advisor.status} labels={advisor.labels} activeTab={activeTab} onSelectTab={handleSelectTab}
        connectionState={advisor.connectionState} mutatingAction={advisor.mutatingAction} isCopyingBrief={advisor.isCopyingBrief}
        activeRiskMode={whatIf.activeRiskMode} isRiskPreviewing={whatIf.draftRiskMode !== null}
        skipTownSpending={Boolean(whatIf.constraints.skip_town_spending)} theme={prefs.theme} onToggleTheme={prefs.toggleTheme}
        onChangeRisk={handlePreviewRiskMode} onEmbarkAsIs={handleEmbarkAsIs} onReplan={handleReplan}
        onRescan={() => void advisor.handleRescan()} onCopyBrief={() => void advisor.handleCopyBrief()}
      />

      {effectiveData && (
        <AlertBanners
          connectionError={advisor.connectionError} initError={advisor.initError} onRetry={advisor.retryConnection}
          townEvent={effectiveData.snapshot.town_event} unknownFields={effectiveData.snapshot.unknown_fields}
          warnings={effectiveData.warnings} planStaleReason={effectiveData.plan_stale_reason}
          onReplan={handleReplan} isMutating={advisor.isMutating}
        />
      )}

      {baseData && (
        <WhatIfBar
          isPreviewActive={whatIf.isPreviewActive} isSimulating={whatIf.isSimulating} isCommitting={whatIf.isCommitting}
          inRaid={inRaid} simError={whatIf.simError} delta={whatIf.delta}
          baseRiskMode={baseData.risk_mode} activeRiskMode={whatIf.activeRiskMode}
          baseConstraints={baseConstraints} constraints={whatIf.constraints}
          heroNames={heroNames} actionTitles={actionTitles} questTitles={questTitles}
          onCommit={() => void whatIf.commit(baseData.save_fingerprint)} onReset={handleResetWhatIf}
          onClearRisk={() => handlePreviewRiskMode(baseData.risk_mode)} onClearRoute={handleClearRoute}
          onRestoreRoute={() => previewRoute(baseConstraints.pin_quest_index ?? null)}
          onClearSkipTown={() => whatIf.embarkAsIs(false)}
          onRestoreSkipTown={() => whatIf.embarkAsIs(Boolean(baseConstraints.skip_town_spending))}
          onClearTorch={() => whatIf.setTorch(null)}
          onRestoreTorch={() => whatIf.setTorch(baseConstraints.torch_strategy ?? null)}
          onClearReserve={() => whatIf.setReserveFloor(null)}
          onRestoreReserve={() => whatIf.setReserveFloor(baseConstraints.gold_reserve_floor ?? null)}
          onTogglePinHero={whatIf.togglePinHero} onToggleBanHero={whatIf.toggleBanHero}
          onToggleKeepHero={whatIf.toggleKeepHero} onTogglePinAction={whatIf.togglePinAction}
          onToggleBanAction={whatIf.toggleBanAction}
        />
      )}

      <main id="main-content" className="main-content" tabIndex={-1}>
        {showColdStartSkeleton ? (
          <LoadingSkeleton
            initializingMessage={advisor.connectionState === 'initializing' ? advisor.initMessage || DEFAULT_INIT_MESSAGE : undefined}
            profileSlot={advisor.status?.profile_slot}
          />
        ) : !baseData && advisor.connectionState === 'init_error' ? (
          <FallbackState kind="init" error={advisor.initError} status={advisor.status} isMutating={advisor.isMutating} onRetry={advisor.retryConnection} onRescan={() => void advisor.handleRescan()} />
        ) : !baseData || !effectiveData ? (
          <FallbackState kind="offline" error={advisor.connectionError} status={null} isMutating={false} onRetry={advisor.retryConnection} />
        ) : (
          <>
            <div role="tabpanel" aria-labelledby="tab-expedition" hidden={activeTab !== 'expedition'}>
              {activeTab === 'expedition' && (
                <ExpeditionTab
                  data={effectiveData} baseData={baseData} anchorRoutes={anchorRoutes} labels={advisor.labels}
                  styleDiff={advisor.styleDiff} activeRiskMode={whatIf.activeRiskMode}
                  baseTorchStrategy={baseConstraints.torch_strategy} constraints={whatIf.constraints}
                  isPreviewActive={whatIf.isPreviewActive} isSimulating={whatIf.isSimulating}
                  isMutating={advisor.isMutating} inRaid={inRaid} lockedConstraintsSummary={lockedConstraintsSummary}
                  delta={whatIf.delta} selectedRank={selectedRouteRank} onSelectRoute={handleSelectRoute}
                  onPreviewRiskMode={handlePreviewRiskMode} onClearLockedConstraints={handleClearLockedConstraints}
                  provisionTier={provisionTier} onChangeProvisionTier={handleChangeProvisionTier}
                  onTogglePinHero={whatIf.togglePinHero} onToggleBanHero={whatIf.toggleBanHero}
                  onSetTorch={whatIf.setTorch} onSetReserveFloor={whatIf.setReserveFloor}
                  onToggleBanAction={whatIf.toggleBanAction} onInspectHero={handleInspectHero}
                  onInspectCurios={handleInspectCurios}
                />
              )}
            </div>

            <div role="tabpanel" aria-labelledby="tab-hamlet" hidden={activeTab !== 'hamlet'}>
              {activeTab === 'hamlet' && (
                <HamletTab
                  data={effectiveData} labels={advisor.labels} rosterSortBy={rosterSortBy}
                  onChangeRosterSortBy={setRosterSortBy} onInspectHero={handleInspectHero}
                  constraints={whatIf.constraints} inRaid={inRaid} onToggleKeepHero={whatIf.toggleKeepHero}
                  onTogglePinAction={whatIf.togglePinAction} onToggleBanAction={whatIf.toggleBanAction}
                />
              )}
            </div>

            <div role="tabpanel" aria-labelledby="tab-planning" hidden={activeTab !== 'planning'}>
              {activeTab === 'planning' && (
                <PlanningTab
                  data={effectiveData} history={advisor.history} brief={advisor.brief}
                  isCopyingBrief={advisor.isCopyingBrief} onRefreshBrief={() => void advisor.loadBrief()}
                  onCopyBrief={() => void advisor.handleCopyBrief()}
                />
              )}
            </div>
          </>
        )}
      </main>

      <InspectDrawer target={inspectTarget} labels={advisor.labels} heroMeta={effectiveData?.hero_meta} onClose={handleCloseInspect} />

      {advisor.toast && (
        <div
          className={`toast-shelf ${advisor.toast.tone === 'error' ? 'is-error' : advisor.toast.tone === 'safe' ? 'is-safe' : ''}`}
          role={advisor.toast.tone === 'error' ? 'alert' : 'status'}
          aria-live={advisor.toast.tone === 'error' ? 'assertive' : 'polite'}
        >
          {advisor.toast.tone === 'error' ? <AlertIcon size={16} /> : <CheckIcon size={16} />}
          <span>{advisor.toast.text}</span>
        </div>
      )}
    </div>
  );
}

function FallbackState({ kind, error, status, isMutating, onRetry, onRescan }: {
  kind: 'init' | 'offline'; error: string | null; status: StatusResponse | null;
  isMutating: boolean; onRetry: () => void; onRescan?: () => void;
}) {
  const isInit = kind === 'init';
  return (
    <section className="panel empty-panel" role="alert">
      <span className={`estate-emblem ${isInit ? 'is-danger' : ''}`} aria-hidden="true">
        {isInit ? <AlertIcon size={18} /> : <TorchIcon size={18} />}
      </span>
      <h2>{isInit ? '本地军师初始化失败' : '尚未连接到本地军师服务'}</h2>
      <p>
        {isInit
          ? (error || '后端服务已启动，但初始化本地游戏真值库或读取存档时发生错误。')
          : <>看板需要连接运行在本机的只读后端（默认端口 <span className="mono">18420</span>）。{error ? ` 当前错误：${error}。` : ''}</>}
      </p>
      {isInit && status && (status.game_dir || status.save_dir || status.profile_slot) && (
        <div className="empty-diag-list mono">
          {status.profile_slot && <div>目标存档槽：{profileSlotLabel(status.profile_slot)}（{status.profile_slot}）</div>}
          {status.game_dir && <div>游戏目录：{status.game_dir}</div>}
          {status.save_dir && <div>存档目录：{status.save_dir}</div>}
        </div>
      )}
      {!isInit && <p>请在项目根目录运行 <span className="code-chip">.\start-advisor.ps1</span> 启动服务，然后点击下方重试。</p>}
      <div className="empty-actions">
        {isInit && onRescan && (
          <button type="button" className="btn btn-primary" disabled={isMutating} onClick={onRescan}>
            <ScanIcon size={15} /><span>{isMutating ? '扫描中…' : '重新扫描游戏与存档'}</span>
          </button>
        )}
        <button type="button" className={`btn ${isInit ? '' : 'btn-primary'}`} disabled={isMutating} onClick={onRetry}>
          <RefreshIcon size={15} /><span>{isInit ? '重新检测状态' : '重新连接后端'}</span>
        </button>
      </div>
    </section>
  );
}
