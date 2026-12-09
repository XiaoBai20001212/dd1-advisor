import { AlertIcon, CheckIcon, SwordIcon } from './Icons';
import {
  formatGold, formatSignedGold, riskLevelInfo, strategyRoleLabel, torchStrategyLabel,
} from '../format';
import type { BossCheckItem, RoutePhysicsMetrics } from '../types';

interface ScoreBreakdownPanelProps {
  strategyRole?: string | null;
  strategyLabelZh?: string | null;
  riskLevel?: string | null;
  physicsMetrics?: RoutePhysicsMetrics | null;
  bossChecks?: BossCheckItem[] | null;
  unquantifiedNotes?: string[] | null;
  embedded?: boolean;
}

const clampPct = (v: number | null | undefined) =>
  typeof v === 'number' && Number.isFinite(v) ? Math.max(0, Math.min(100, v)) : 0;

const safeNum = (v: number | null | undefined) =>
  typeof v === 'number' && Number.isFinite(v) ? v : 0;

const fmtPct = (v: number) => {
  const s = clampPct(v);
  return s > 0 && s < 1 ? `${s.toFixed(1)}%` : `${Math.round(s)}%`;
};

export function ScoreBreakdownPanel({
  strategyRole, strategyLabelZh, riskLevel, physicsMetrics, bossChecks, unquantifiedNotes, embedded = false,
}: ScoreBreakdownPanelProps) {
  const risk = riskLevelInfo(riskLevel);
  const roleLabel = strategyRoleLabel(strategyRole, strategyLabelZh);
  const torchLabel = torchStrategyLabel(physicsMetrics?.torch_strategy);
  const safeBoss = Array.isArray(bossChecks) ? bossChecks : [];
  const safeNotes = Array.isArray(unquantifiedNotes) ? unquantifiedNotes : [];
  const failedBoss = safeBoss.filter((c) => !c.passed).length;

  const content = (
    <div className="detail-stack">
      {embedded && (
        <div className="check-meta">
          <span className="badge badge-accent">{roleLabel}</span>
          {torchLabel && <span className="badge">{torchLabel}</span>}
          <span className={`badge badge-${risk.tone}`}>{risk.label}</span>
        </div>
      )}

      <PhysicsMetricsGrid metrics={physicsMetrics} />

      {(safeBoss.length > 0 || safeNotes.length > 0) && (
        <details className="fold-details">
          <summary>
            <span>Boss 机制与未量化提醒 ({safeBoss.length + safeNotes.length})</span>
            {failedBoss > 0 && <span className="badge badge-danger">未满足 {failedBoss}</span>}
          </summary>
          <div className="fold-panel-body">
            {safeBoss.length > 0 && (
              <ul className="note-list">
                {safeBoss.map((chk) => (
                  <li key={chk.name} className={`note-item ${chk.passed ? 'is-pass' : 'is-fail'}`}>
                    {chk.passed ? <CheckIcon size={14} /> : <AlertIcon size={14} />}
                    <div>
                      <strong>{chk.name}（{chk.passed ? '通过' : '未满足'}）</strong>
                      <div>{chk.detail}</div>
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {safeNotes.length > 0 && (
              <ul className="note-list">
                {safeNotes.map((note, idx) => (
                  <li key={`${idx}-${note}`} className="note-item">
                    <span>•</span>
                    <span>{note}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </details>
      )}
    </div>
  );

  if (embedded) return content;

  return (
    <section className="panel">
      <div className="panel-header">
        <h3 className="panel-title">
          <SwordIcon size={16} />
          <span>物理预期与机制校核</span>
        </h3>
        <div className="check-meta">
          <span className="badge badge-accent">{roleLabel}</span>
          {torchLabel && <span className="badge">{torchLabel}</span>}
          <span className={`badge badge-${risk.tone}`}>{risk.label}</span>
        </div>
      </div>
      <div className="panel-body">{content}</div>
    </section>
  );
}

function PhysicsMetricsGrid({ metrics }: { metrics?: RoutePhysicsMetrics | null }) {
  if (!metrics) {
    return (
      <div className="physics-card" role="status">
        <div className="score-item-head"><strong>暂无 v2 路线物理指标</strong></div>
        <p className="score-detail">当前后端缺少物理预期数据，请确认服务已升级并刷新页面。</p>
      </div>
    );
  }

  const t1 = clampPct(metrics.t1_suppression_pct);
  const aff = clampPct(metrics.affliction_risk_pct);
  const dd = clampPct(metrics.deaths_door_risk_pct);
  const netGold = safeNum(metrics.expected_net_cashflow);
  const grossLoot = safeNum(metrics.expected_gross_loot);
  const provCost = safeNum(metrics.expected_provision_cost);
  const repairCost = safeNum(metrics.expected_repair_cost);
  const expDeaths = safeNum(metrics.expected_deaths);

  const t1Tone = t1 >= 70 ? 'is-safe' : t1 < 45 ? 'is-danger' : '';
  const affTone = aff <= 10 ? 'is-safe' : aff >= 25 ? 'is-danger' : 'is-warn';
  const ddTone = dd <= 1 ? 'is-safe' : dd >= 5 ? 'is-danger' : 'is-warn';

  return (
    <div className="physics-grid">
      <MetricCard label="首轮压制" valueText={fmtPct(t1)} pct={t1} tone={t1Tone} hint="首回合秒杀或晕住后排高危压力怪的概率" />
      <MetricCard label="折磨风险" valueText={fmtPct(aff)} pct={aff} tone={affTone} hint="整局出现英雄压力破百触发折磨的概率" />
      <MetricCard
        label="死门风险"
        valueText={fmtPct(dd)}
        pct={dd}
        tone={ddTone}
        hint={expDeaths >= 0.05 ? `进入濒死门概率（预计阵亡 ${expDeaths.toFixed(2)} 人）` : '进入濒死门概率（当前预计零减员）'}
      />
      <div
        className="physics-card"
        title={`战利品 ${formatGold(grossLoot)} - 补给 ${formatGold(provCost)} - 预计修整 ${formatGold(repairCost)}`}
      >
        <div className="score-item-head">
          <strong>预计净赚</strong>
          <span className={`num stress-value ${netGold >= 0 ? 'is-safe' : 'is-danger'}`}>
            {formatSignedGold(netGold)}
          </span>
        </div>
        <div className="physics-cashflow-split num">
          <span>战利品 {formatGold(grossLoot)}</span>
          <span>补给 -{formatGold(provCost)}</span>
          <span>修整 -{formatGold(repairCost)}</span>
        </div>
      </div>
    </div>
  );
}

function MetricCard({ label, valueText, pct, tone, hint }: {
  label: string; valueText: string; pct: number; tone: '' | 'is-safe' | 'is-warn' | 'is-danger'; hint: string;
}) {
  const barTone = tone === 'is-safe' || tone === 'is-danger' ? tone : '';
  return (
    <div className="physics-card" title={hint}>
      <div className="score-item-head">
        <strong>{label}</strong>
        <span className={`num stress-value ${tone}`}>{valueText}</span>
      </div>
      <div className="bar-track" role="progressbar" aria-label={label} aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
        <div className={`bar-fill ${barTone}`} style={{ inlineSize: `${pct}%` }} />
      </div>
    </div>
  );
}
