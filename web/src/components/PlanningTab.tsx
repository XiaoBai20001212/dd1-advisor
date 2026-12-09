import { AlertIcon, CopyIcon, RefreshIcon, ShieldIcon } from './Icons';
import { HistoryTrendPanel } from './HistoryTrendPanel';
import { gameModeLabel, horizonLabel, riskModeLabel } from '../format';
import type {
  BriefApiResponse,
  EndgameRosterTracker,
  HistoryPoint,
  HorizonWarning,
  PlanApiResponse,
  RiskMode,
} from '../types';

interface PlanningTabProps {
  data: PlanApiResponse;
  history: HistoryPoint[];
  brief: BriefApiResponse | null;
  isCopyingBrief: boolean;
  onRefreshBrief: () => void;
  onCopyBrief: () => void;
}

export function PlanningTab({
  data,
  history,
  brief,
  isCopyingBrief,
  onRefreshBrief,
  onCopyBrief,
}: PlanningTabProps) {
  const advice = data.plan.hamlet_advice;

  return (
    <div className="tabpanel-inner">
      <HistoryTrendPanel summary={advice.past_trend_summary} history={history} />

      <div className="hamlet-two-col">
        <HorizonWarningsPanel warnings={advice.horizon_warnings} />
        <EndgamePuzzlePanel
          tracker={advice.endgame_roster_tracker}
          gameMode={data.snapshot.game_mode}
        />
      </div>

      <BriefPreviewPanel
        brief={brief}
        riskMode={data.risk_mode}
        isCopyingBrief={isCopyingBrief}
        onRefresh={onRefreshBrief}
        onCopy={onCopyBrief}
      />
    </div>
  );
}

function HorizonWarningsPanel({ warnings }: { warnings: HorizonWarning[] }) {
  return (
    <section className="panel">
      <div className="panel-header">
        <h2 className="panel-title">
          <AlertIcon size={16} />
          <span>望未来 · 近期 / 中期 / 远期预警</span>
        </h2>
        <span className="badge num">{warnings.length} 条</span>
      </div>

      <div className="panel-body">
        {warnings.length === 0 ? (
          <p className="score-detail">当前暂无迫近的建筑解锁、涨价门槛或特殊入侵预警。</p>
        ) : (
          <ul className="warning-list">
            {warnings.map((w, idx) => {
              const sevClass = w.severity === 'danger' ? 'is-danger' : w.severity === 'warn' ? 'is-warn' : '';
              const badgeClass =
                w.severity === 'danger' ? 'badge-danger' : w.severity === 'warn' ? 'badge-warn' : 'badge-accent';
              return (
                <li key={`${w.horizon}-${idx}`} className={`warning-card ${sevClass}`}>
                  <div className="warning-head">
                    <span className={`badge ${badgeClass}`}>{horizonLabel(w.horizon)}</span>
                    <strong>{w.title}</strong>
                  </div>
                  {w.detail.length <= 42 ? (
                    <p className="score-detail">{w.detail}</p>
                  ) : (
                    <details className="fold-details">
                      <summary>展开说明</summary>
                      <p className="score-detail">{w.detail}</p>
                    </details>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </section>
  );
}

function EndgamePuzzlePanel({
  tracker,
  gameMode,
}: {
  tracker: EndgameRosterTracker;
  gameMode: string;
}) {
  const neverAgainEnforced = tracker.never_again_enforced ?? gameMode.toLowerCase() !== 'radiant';
  const coreCount = tracker.recommended_core_count ?? (neverAgainEnforced ? tracker.target_lv6_count : 12);
  const progressTarget = neverAgainEnforced ? tracker.target_lv6_count : coreCount;
  const overallPct =
    progressTarget > 0 ? Math.min(100, (tracker.current_lv5_plus / progressTarget) * 100) : 0;

  return (
    <section className="panel">
      <div className="panel-header">
        <h2 className="panel-title">
          <ShieldIcon size={16} />
          <span>{neverAgainEnforced ? '终局 4 梯队拼图进度' : '终局核心梯队进度（可复用）'}</span>
        </h2>
        <div className="check-meta">
          <span className="badge">{gameModeLabel(gameMode)}</span>
          <span className="badge badge-accent num">
            Lv.5+ {tracker.current_lv5_plus} / {progressTarget}
          </span>
        </div>
      </div>

      <div className="panel-body">
        <div className="endgame-overall">
          <div className="score-item-head">
            <strong>
              {neverAgainEnforced
                ? `极暗地牢 4 支独立梯队（目标 ${tracker.target_lv6_count} 名满级）`
                : `极暗可复用梯队（推荐核心 ${coreCount} 人 / 满配参考 ${tracker.target_lv6_count} 人）`}
            </strong>
            <span className="num">
              {tracker.current_lv5_plus} / {progressTarget}（{overallPct.toFixed(0)}%）
            </span>
          </div>
          <div
            className="bar-track"
            role="progressbar"
            aria-label="终局梯队总进度"
            aria-valuenow={tracker.current_lv5_plus}
            aria-valuemin={0}
            aria-valuemax={progressTarget}
          >
            <div className={`bar-fill ${overallPct >= 100 ? 'is-safe' : ''}`} style={{ inlineSize: `${overallPct}%` }} />
          </div>
          <details className="fold-details">
            <summary>极暗规则说明</summary>
            <p className="score-detail">
              {neverAgainEnforced
                ? '每位英雄通关一次极暗地牢后即不再重返，因此需提前备齐 4 套独立满级梯队。'
                : '当前模式下通关极暗地牢的英雄仍可重复进本（仅承受额外进本压力惩罚），按推荐核心梯队即可灵活轮换。'}
            </p>
          </details>
        </div>

        <div className="role-gap-list">
          {tracker.role_gaps.map((gap) => {
            const pct = gap.target > 0 ? Math.min(100, (gap.current / gap.target) * 100) : 0;
            const fillTone = gap.current >= gap.target ? 'is-safe' : gap.current === 0 ? 'is-danger' : '';
            return (
              <div key={gap.role} className="role-gap-card">
                <div className="score-item-head">
                  <strong>{gap.role}</strong>
                  <span className="num">{gap.current} / {gap.target}</span>
                </div>
                <div className="bar-track" role="progressbar" aria-label={gap.role} aria-valuenow={gap.current} aria-valuemin={0} aria-valuemax={gap.target}>
                  <div className={`bar-fill ${fillTone}`} style={{ inlineSize: `${pct}%` }} />
                </div>
                <p className="score-detail">{gap.note}</p>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}

function BriefPreviewPanel({
  brief,
  riskMode,
  isCopyingBrief,
  onRefresh,
  onCopy,
}: {
  brief: BriefApiResponse | null;
  riskMode: RiskMode;
  isCopyingBrief: boolean;
  onRefresh: () => void;
  onCopy: () => void;
}) {
  return (
    <section className="panel">
      <div className="panel-header">
        <h2 className="panel-title">
          <CopyIcon size={16} />
          <span>极简 AI 简报预览（与 dd1-cli brief 同源）</span>
        </h2>
        <div className="header-controls">
          <span className="badge badge-accent">风险风格：{riskModeLabel(riskMode)}</span>
          {brief && <span className="badge num">共 {brief.char_count} 字</span>}
          <button type="button" className="btn btn-ghost btn-compact" onClick={onRefresh}>
            <RefreshIcon size={14} />
            <span>刷新简报</span>
          </button>
          <button type="button" className="btn btn-primary btn-compact" disabled={isCopyingBrief} onClick={onCopy}>
            <CopyIcon size={14} />
            <span>{isCopyingBrief ? '复制中…' : '一键复制'}</span>
          </button>
        </div>
      </div>

      <div className="panel-body">
        {brief ? (
          <pre className="brief-preview">{brief.markdown}</pre>
        ) : (
          <p className="score-detail">点击「刷新简报」或右上角「简报」即可拉取最新简报文本。</p>
        )}
      </div>
    </section>
  );
}
