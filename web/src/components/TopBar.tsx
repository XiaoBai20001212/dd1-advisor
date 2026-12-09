import { useEffect, useRef } from 'react';
import type { KeyboardEvent } from 'react';
import {
  CastleIcon, ChartIcon, CopyIcon, MapIcon, MoonIcon, RefreshIcon, ScanIcon, SunIcon, TorchIcon,
} from './Icons';
import {
  dlcLabel, formatClock, formatHeirloomsCompact, formatNumber, gameModeLabel, profileSlotLabel,
} from '../format';
import type { ThemeMode } from '../hooks/useUserPrefs';
import type {
  ActiveTab, CalcWorkerMode, ConnectionState, DisplayLabels, MutatingAction, PlanApiResponse, RiskMode, StatusResponse,
} from '../types';

interface TopBarProps {
  data: PlanApiResponse | null;
  status: StatusResponse | null;
  labels: DisplayLabels | null;
  activeTab: ActiveTab;
  onSelectTab: (tab: ActiveTab) => void;
  connectionState: ConnectionState;
  mutatingAction: MutatingAction;
  isCopyingBrief: boolean;
  activeRiskMode: RiskMode;
  isRiskPreviewing: boolean;
  skipTownSpending: boolean;
  theme: ThemeMode;
  onToggleTheme: () => void;
  onChangeRisk: (mode: RiskMode) => void;
  onEmbarkAsIs: () => void;
  onReplan: () => void;
  onRescan: () => void;
  onCopyBrief: () => void;
}

const TABS: { id: ActiveTab; label: string }[] = [
  { id: 'expedition', label: '本周出征与行动' },
  { id: 'hamlet', label: '庄园体检与基建' },
  { id: 'planning', label: '复盘与终局规划' },
];

const RISK_OPTIONS: { mode: RiskMode; label: '保守' | '标准' | '激进' }[] = [
  { mode: 'steady', label: '保守' },
  { mode: 'balanced', label: '标准' },
  { mode: 'bold', label: '激进' },
];

export function TopBar(props: TopBarProps) {
  const {
    data, status, labels, activeTab, onSelectTab, connectionState, mutatingAction, isCopyingBrief,
    activeRiskMode, isRiskPreviewing, skipTownSpending, theme, onToggleTheme, onChangeRisk,
    onEmbarkAsIs, onReplan, onRescan, onCopyBrief,
  } = props;
  const headerRef = useRef<HTMLElement | null>(null);
  const tabRefs = useRef<Record<ActiveTab, HTMLButtonElement | null>>({ expedition: null, hamlet: null, planning: null });

  useEffect(() => {
    const el = headerRef.current;
    if (!el) return undefined;
    const sync = () => {
      const h = Math.ceil(el.getBoundingClientRect().height);
      if (h > 0) document.documentElement.style.setProperty('--top-bar-height', `${h}px`);
    };
    sync();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const obs = new ResizeObserver(sync);
    obs.observe(el);
    return () => obs.disconnect();
  }, []);

  const handleTabKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const idx = TABS.findIndex((t) => t.id === activeTab);
    let next = idx;
    if (event.key === 'ArrowRight') next = (idx + 1) % TABS.length;
    else if (event.key === 'ArrowLeft') next = (idx - 1 + TABS.length) % TABS.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = TABS.length - 1;
    else return;
    event.preventDefault();
    const id = TABS[next].id;
    onSelectTab(id);
    tabRefs.current[id]?.focus();
  };

  const hasMeta = Boolean(data || status?.ready);
  const week = data?.week ?? (status?.ready ? status.week : 0);
  const estateName = data?.snapshot.estate_name.trim() || (status?.ready ? status.estate_name.trim() : '') || '暗黑地牢军师';
  const wallet = data?.snapshot.wallet;
  const inRaid = Boolean(hasMeta && (data?.snapshot.in_raid ?? status?.in_raid));
  const isMutating = mutatingAction !== null;
  const dlcs = status?.enabled_dlcs ?? data?.snapshot.enabled_dlcs ?? [];

  const heirloomText = wallet
    ? formatHeirloomsCompact({ bust: wallet.bust, portrait: wallet.portrait, deed: wallet.deed, crest: wallet.crest }, labels)
    : '';
  const metaText = [hasMeta && week > 0 ? `第 ${week} 周` : '', wallet ? `${formatNumber(wallet.gold)} 金` : '', heirloomText]
    .filter(Boolean)
    .join(' · ');
  const metaTip = [
    hasMeta ? `模式：${gameModeLabel(data?.snapshot.game_mode ?? status?.game_mode ?? 'base')}` : '',
    status?.profile_slot ? `槽位：${profileSlotLabel(status.profile_slot)}` : '',
    dlcs.length > 0 ? `DLC：${dlcs.map(dlcLabel).join('、')}` : '',
  ].filter(Boolean).join('\n') || undefined;

  return (
    <header ref={headerRef} className="top-bar">
      <div className="top-bar-inner">
        <div className="top-row">
          <div className="brand-cluster">
            <span className="estate-emblem" aria-hidden="true"><TorchIcon size={15} /></span>
            <h1 className="estate-title">{estateName}</h1>
            {metaText && <span className="topbar-meta num" title={metaTip}>{metaText}</span>}
            {inRaid && <span className="badge badge-warn">地牢中</span>}
            <SyncStatusPill state={connectionState} lastSyncedAt={status?.last_synced_at || data?.last_synced_at || ''} workerMode={status?.calc_worker_mode} />
          </div>

          <nav aria-label="主视图切换">
            <div className="tablist" role="tablist" aria-label="军师看板视图" onKeyDown={handleTabKeyDown}>
              {TABS.map((tab) => {
                const selected = activeTab === tab.id;
                return (
                  <button
                    key={tab.id}
                    ref={(el) => { tabRefs.current[tab.id] = el; }}
                    type="button"
                    role="tab"
                    id={`tab-${tab.id}`}
                    className="tab-btn"
                    aria-selected={selected}
                    tabIndex={selected ? 0 : -1}
                    onClick={() => onSelectTab(tab.id)}
                  >
                    <TabIcon id={tab.id} />
                    <span>{tab.label}</span>
                  </button>
                );
              })}
            </div>
          </nav>

          <div className="header-controls">
            <div className="risk-switch" role="group" aria-label="风险风格">
              {RISK_OPTIONS.map((opt) => {
                const pressed = activeRiskMode === opt.mode;
                return (
                  <button
                    key={opt.mode}
                    type="button"
                    className={`risk-btn ${isRiskPreviewing && pressed ? 'is-previewing' : ''}`}
                    aria-pressed={pressed}
                    disabled={!data || isMutating || inRaid}
                    onClick={() => onChangeRisk(opt.mode)}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>

            <button
              type="button"
              className="btn btn-compact btn-embark-now"
              aria-pressed={skipTownSpending}
              disabled={!data || isMutating || inRaid}
              onClick={onEmbarkAsIs}
              title="跳过本周其余城镇花销，直接按当前实时状态算出征风险与补给"
            >
              镇上已打点完 · 按现状出发
            </button>

            <button
              type="button"
              className="btn btn-compact theme-toggle-btn"
              onClick={onToggleTheme}
              aria-label={theme === 'dark' ? '切换为护眼浅色主题' : '切换为柔和暗夜主题'}
            >
              {theme === 'dark' ? <SunIcon size={14} /> : <MoonIcon size={14} />}
              <span>{theme === 'dark' ? '浅色' : '暗夜'}</span>
            </button>

            <button
              type="button"
              className="btn btn-ghost btn-compact topbar-util-btn"
              disabled={!data || isMutating}
              onClick={onReplan}
              aria-label="重算本周计划"
              title={mutatingAction === 'replan' ? '规划中…' : '按当前存档重新规划'}
            >
              <RefreshIcon size={14} />
              <span>{mutatingAction === 'replan' ? '重算中…' : '重算'}</span>
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-compact topbar-util-btn"
              disabled={isMutating || connectionState === 'initializing'}
              onClick={onRescan}
              aria-label="重扫游戏目录"
              title={mutatingAction === 'rescan' ? '扫描中…' : '重新扫描本地游戏真值库'}
            >
              <ScanIcon size={14} />
              <span>{mutatingAction === 'rescan' ? '重扫中…' : '重扫'}</span>
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-compact topbar-util-btn"
              disabled={!data || isCopyingBrief}
              onClick={onCopyBrief}
              aria-label="复制简报给 AI"
              title={isCopyingBrief ? '复制中…' : '复制极简简报给 AI'}
            >
              <CopyIcon size={14} />
              <span>{isCopyingBrief ? '复制中…' : '简报'}</span>
            </button>
          </div>
        </div>
      </div>
    </header>
  );
}

function SyncStatusPill({ state, lastSyncedAt, workerMode }: { state: ConnectionState; lastSyncedAt: string; workerMode?: CalcWorkerMode | null }) {
  const dotClass = state === 'offline' || state === 'init_error' ? 'is-offline' : state === 'syncing' || state === 'initializing' ? 'is-busy' : '';
  const text = state === 'offline' ? '断连' : state === 'init_error' ? '异常' : state === 'initializing' ? '初始化…' : state === 'syncing' ? '同步中…' : '已同步';
  const detail = [
    lastSyncedAt ? `最近同步：${formatClock(lastSyncedAt)}` : '',
    workerMode === 'oneshot_fallback' ? '单次降级计算' : workerMode === 'daemon' ? '常驻计算进程' : '',
  ].filter(Boolean).join(' · ') || undefined;

  return (
    <span className="sync-pill num" title={detail} aria-live={state === 'offline' || state === 'init_error' ? 'polite' : 'off'}>
      <span className={`sync-dot ${dotClass}`} aria-hidden="true" />
      <span>{text}</span>
    </span>
  );
}

function TabIcon({ id }: { id: ActiveTab }) {
  if (id === 'expedition') return <MapIcon size={14} />;
  if (id === 'hamlet') return <CastleIcon size={14} />;
  return <ChartIcon size={14} />;
}
