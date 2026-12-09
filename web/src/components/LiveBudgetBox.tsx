import { AlertIcon } from './Icons';
import { fiscalStageInfo, formatGold, formatSignedGold, provisionTierLabel } from '../format';
import type { BudgetSummary, ProvisionPlanSet, ProvisionTier } from '../types';

export interface LiveBudgetCalc {
  remainingSpend: number;
  projectedBalance: number;
  skillsGear: number;
  sanitariumStress: number;
  nomadTrinkets: number;
  provisions: number;
  other: number;
  embarkCost: number | null;
}

interface LiveBudgetBoxProps {
  liveGold: number;
  budgetSummary: BudgetSummary;
  calc: LiveBudgetCalc;
  provisionTier: ProvisionTier;
  selectedProvisions?: ProvisionPlanSet;
}

export function LiveBudgetBox({
  liveGold,
  budgetSummary,
  calc,
  provisionTier,
  selectedProvisions,
}: LiveBudgetBoxProps) {
  const isDeficit = calc.projectedBalance < 0;
  const fiscal = fiscalStageInfo(budgetSummary.fiscal_stage, budgetSummary.fiscal_stage_zh);
  const bufferTarget = budgetSummary.cash_buffer_target ?? 0;
  const netCashflow = budgetSummary.projected_net_cashflow;
  const deferredList = budgetSummary.deferred_or_skipped ?? [];

  const previewCost = selectedProvisions
    ? (provisionTier === 'steady' ? selectedProvisions.steady_plan.total_cost : selectedProvisions.budget_plan.total_cost)
    : null;
  const tierDiff = previewCost !== null && calc.embarkCost !== null ? previewCost - calc.embarkCost : 0;
  const previewBalance = calc.projectedBalance - tierDiff;

  const baseTotal = Math.max(liveGold, 1);
  const spendPct = Math.min(100, Math.max(0, (calc.remainingSpend / baseTotal) * 100));
  const remPct = Math.max(0, 100 - spendPct);

  return (
    <div className={`budget-box num ${isDeficit ? 'is-deficit' : ''}`}>
      {(fiscal || bufferTarget > 0 || (netCashflow !== undefined && Number.isFinite(netCashflow))) && (
        <div className="budget-stage-head">
          <div className="check-meta">
            {fiscal && <span className={`badge badge-${fiscal.tone}`}>财政：{fiscal.label}</span>}
            {bufferTarget > 0 && (
              <span className="badge" title="出发前建议留存的安全垫底线">底线 {formatGold(bufferTarget)}</span>
            )}
          </div>
          {netCashflow !== undefined && Number.isFinite(netCashflow) && (
            <span className={`budget-net-hint ${netCashflow < 0 ? 'is-danger' : ''}`} title="首选路线预计出征净收益">
              净赚 {formatSignedGold(netCashflow)}
            </span>
          )}
        </div>
      )}

      <div className="budget-figures">
        <div className="budget-metric">
          <span className="budget-metric-label">现有金币</span>
          <span className="budget-metric-val">{formatGold(liveGold)}</span>
        </div>
        <div className="budget-metric">
          <span className="budget-metric-label">预计待花</span>
          <span className="budget-metric-val is-spend">{formatGold(calc.remainingSpend)}</span>
        </div>
        <div className="budget-metric">
          <span className="budget-metric-label">预计结余</span>
          <span className={`budget-metric-val ${isDeficit ? 'is-danger' : 'is-remain'}`}>
            {formatGold(calc.projectedBalance)}
          </span>
        </div>
      </div>

      <div className="gold-bar" role="presentation" aria-hidden="true">
        {isDeficit ? (
          <div className="gold-bar-deficit" />
        ) : (
          <>
            <div className="gold-bar-spend" style={{ inlineSize: `${spendPct}%` }} />
            <div className="gold-bar-rem" style={{ inlineSize: `${remPct}%` }} />
          </>
        )}
      </div>

      {isDeficit && (
        <div className="budget-deficit-alert" role="alert">
          <AlertIcon size={14} />
          <span>金币缺口 {formatGold(Math.abs(calc.projectedBalance))}，建议切换「省钱」补给或先不做非必需花销。</span>
        </div>
      )}

      {previewCost !== null && tierDiff !== 0 && (
        <div className="budget-tier-sync">
          当前查看「{provisionTierLabel(provisionTier)}」补给（{formatGold(previewCost)}），按此档结余{' '}
          <strong className={previewBalance < 0 ? 'stress-value is-danger' : 'stress-value is-safe'}>
            {formatGold(previewBalance)}
          </strong>
        </div>
      )}

      <details className="fold-details">
        <summary>
          查看预算分项{deferredList.length > 0 ? `与为何跳过/暂缓 (${deferredList.length})` : ''}
        </summary>
        <div className="budget-breakdown-line" style={{ marginBlockStart: '0.45rem' }}>
          <span>技能装备 {formatGold(calc.skillsGear)}</span>
          <span>减压疗养 {formatGold(calc.sanitariumStress)}</span>
          <span>货车饰品 {formatGold(calc.nomadTrinkets)}</span>
          <span>补给 {formatGold(calc.provisions)}</span>
          {calc.other > 0 && <span>其他 {formatGold(calc.other)}</span>}
        </div>
        {deferredList.length > 0 && (
          <ul className="budget-deferred-list">
            {deferredList.map((item) => (
              <li key={item.action_id}>
                <strong>{item.title_zh}</strong>：{item.plain_reason_zh}
              </li>
            ))}
          </ul>
        )}
      </details>
    </div>
  );
}
