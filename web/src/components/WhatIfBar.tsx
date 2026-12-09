import { AlertIcon } from './Icons';
import {
  formatCompactGold, formatGold, formatPercent, formatSignedGold, formatSignedPercent, riskModeLabel, torchShortLabel,
} from '../format';
import type { RiskMode, ScenarioConstraints, SimulationDelta } from '../types';

interface WhatIfBarProps {
  isPreviewActive: boolean;
  isSimulating: boolean;
  isCommitting: boolean;
  inRaid: boolean;
  simError: string | null;
  delta: SimulationDelta | null;
  baseRiskMode: RiskMode;
  activeRiskMode: RiskMode;
  baseConstraints?: ScenarioConstraints;
  constraints: ScenarioConstraints;
  heroNames: Map<number, string>;
  actionTitles: Map<string, string>;
  questTitles: Map<number, string>;
  onCommit: () => void;
  onReset: () => void;
  onClearRisk: () => void;
  onClearRoute: () => void;
  onRestoreRoute?: () => void;
  onClearSkipTown: () => void;
  onRestoreSkipTown?: () => void;
  onClearTorch: () => void;
  onRestoreTorch?: () => void;
  onClearReserve: () => void;
  onRestoreReserve?: () => void;
  onTogglePinHero: (guid: number) => void;
  onToggleBanHero: (guid: number) => void;
  onToggleKeepHero: (guid: number) => void;
  onTogglePinAction: (id: string) => void;
  onToggleBanAction: (id: string) => void;
}

interface ActiveChip {
  key: string;
  label: string;
  onRemove: () => void;
}

function deltaTone(val: number | null | undefined, higherIsBetter: boolean): string {
  if (typeof val !== 'number' || !Number.isFinite(val) || Math.abs(val) < 0.5) return 'is-neutral';
  return (higherIsBetter ? val > 0 : val < 0) ? 'is-good' : 'is-bad';
}

export function summarizeLockedConstraints(
  c: ScenarioConstraints,
  questTitles?: Map<number, string>,
): string {
  const parts: string[] = [];
  if (c.pin_quest_index != null) {
    const q = questTitles?.get(c.pin_quest_index);
    parts.push(q ? `单路线（${q}）` : '单路线');
  }
  if (c.skip_town_spending) parts.push('按现状出发');
  if (c.torch_strategy) parts.push(`火把：${torchShortLabel(c.torch_strategy)}`);
  if (c.gold_reserve_floor != null) {
    parts.push(c.gold_reserve_floor === 0 ? '备用金：不留底' : `备用金：${formatGold(c.gold_reserve_floor)}`);
  }
  if (c.pin_heroes.length > 0) parts.push(`锁出征 ${c.pin_heroes.length} 人`);
  if (c.ban_heroes.length > 0) parts.push(`排出征 ${c.ban_heroes.length} 人`);
  if (c.keep_heroes.length > 0) parts.push(`保留 ${c.keep_heroes.length} 人`);
  if (c.pin_actions.length > 0) parts.push(`必做 ${c.pin_actions.length} 项`);
  if (c.ban_actions.length > 0) parts.push(`跳过 ${c.ban_actions.length} 项`);
  if (c.hypothetical_exchanges.length > 0) parts.push(`兑换 ${c.hypothetical_exchanges.length} 项`);
  return parts.join(' · ');
}

function buildActiveChips(props: WhatIfBarProps): ActiveChip[] {
  const {
    baseRiskMode, activeRiskMode, baseConstraints, constraints, heroNames, actionTitles, questTitles,
    onClearRisk, onClearRoute, onRestoreRoute, onClearSkipTown, onRestoreSkipTown,
    onClearTorch, onRestoreTorch, onClearReserve, onRestoreReserve,
    onTogglePinHero, onToggleBanHero, onToggleKeepHero, onTogglePinAction, onToggleBanAction,
  } = props;

  const heroTag = (g: number) => heroNames.get(g) ?? `#${g}`;
  const actionTag = (id: string) => actionTitles.get(id) ?? id;
  const chips: ActiveChip[] = [];

  if (activeRiskMode !== baseRiskMode) {
    chips.push({ key: 'risk', label: `风格：${riskModeLabel(activeRiskMode)}`, onRemove: onClearRisk });
  }
  if (constraints.pin_quest_index != null) {
    const qName = questTitles.get(constraints.pin_quest_index) ?? '指定路线';
    chips.push({ key: 'quest', label: `路线：${qName}`, onRemove: onClearRoute });
  } else if (baseConstraints?.pin_quest_index != null && onRestoreRoute) {
    chips.push({ key: 'quest-clear', label: '路线：恢复全部推荐', onRemove: onRestoreRoute });
  }

  if (constraints.skip_town_spending) {
    chips.push({ key: 'skip', label: '跳过额外城镇花销', onRemove: onClearSkipTown });
  } else if (baseConstraints?.skip_town_spending && onRestoreSkipTown) {
    chips.push({ key: 'skip-clear', label: '恢复城镇花销规划', onRemove: onRestoreSkipTown });
  }

  if (constraints.torch_strategy) {
    chips.push({ key: 'torch', label: `火把：${torchShortLabel(constraints.torch_strategy)}`, onRemove: onClearTorch });
  } else if (baseConstraints?.torch_strategy && onRestoreTorch) {
    chips.push({ key: 'torch-clear', label: '火把：恢复满亮', onRemove: onRestoreTorch });
  }

  if (constraints.gold_reserve_floor != null) {
    const lbl = constraints.gold_reserve_floor === 0 ? '备用金：不留底(0金)' : `备用金：${formatGold(constraints.gold_reserve_floor)}`;
    chips.push({ key: 'reserve', label: lbl, onRemove: onClearReserve });
  } else if (baseConstraints?.gold_reserve_floor != null && onRestoreReserve) {
    chips.push({ key: 'reserve-clear', label: '备用金：恢复默认', onRemove: onRestoreReserve });
  }

  const pushNumDiff = (
    prefix: string, addLbl: string, rmLbl: string, cur: number[], base: number[] | undefined, toggle: (g: number) => void,
  ) => {
    for (const g of cur) chips.push({ key: `${prefix}-${g}`, label: `${addLbl}：${heroTag(g)}`, onRemove: () => toggle(g) });
    for (const g of base ?? []) {
      if (!cur.includes(g)) chips.push({ key: `un-${prefix}-${g}`, label: `${rmLbl}：${heroTag(g)}`, onRemove: () => toggle(g) });
    }
  };
  const pushStrDiff = (
    prefix: string, addLbl: string, rmLbl: string, cur: string[], base: string[] | undefined, toggle: (id: string) => void,
  ) => {
    for (const id of cur) chips.push({ key: `${prefix}-${id}`, label: `${addLbl}：${actionTag(id)}`, onRemove: () => toggle(id) });
    for (const id of base ?? []) {
      if (!cur.includes(id)) chips.push({ key: `un-${prefix}-${id}`, label: `${rmLbl}：${actionTag(id)}`, onRemove: () => toggle(id) });
    }
  };

  pushNumDiff('pin', '锁出征', '取消锁出征', constraints.pin_heroes, baseConstraints?.pin_heroes, onTogglePinHero);
  pushNumDiff('ban', '排出征', '取消排出征', constraints.ban_heroes, baseConstraints?.ban_heroes, onToggleBanHero);
  pushNumDiff('keep', '保留', '取消保留', constraints.keep_heroes, baseConstraints?.keep_heroes, onToggleKeepHero);
  pushStrDiff('pa', '必做', '取消必做', constraints.pin_actions, baseConstraints?.pin_actions, onTogglePinAction);
  pushStrDiff('ba', '先不做', '恢复操作', constraints.ban_actions, baseConstraints?.ban_actions, onToggleBanAction);
  return chips;
}

export function WhatIfBar(props: WhatIfBarProps) {
  const {
    isPreviewActive, isSimulating, isCommitting, inRaid, simError, delta, constraints, onCommit, onReset,
  } = props;

  if (!isPreviewActive && !simError) return null;

  const chips = buildActiveChips(props);
  const crowdedList = delta?.crowded_out_actions ?? [];
  const crowdedNote = crowdedList.length > 0 ? `挤出：${crowdedList.map((a) => a.title_zh).join('、')}` : '';
  const summaryText = delta?.summary_zh?.trim() || (delta?.town_actions_unchanged ? '城镇操作与主推一致，仅路线或补给有变化。' : '');

  return (
    <div className="whatif-wrap">
      <section className={`whatif-bar ${simError ? 'is-error' : ''}`} aria-label="试算预览条" aria-live="polite">
        <div className="whatif-bar-row">
          <div className="whatif-lead">
            <span className="whatif-tag-label">
              {constraints.skip_town_spending ? '按现状出发预览' : '试算预览'}
            </span>

            {isSimulating ? (
              <span className="whatif-loading">正在实时推演风险与城镇联动…</span>
            ) : simError ? (
              <span className="whatif-warn" role="alert"><AlertIcon size={14} /><span>{simError}</span></span>
            ) : delta ? (
              <div className="whatif-metrics num">
                <DeltaMetric name="首轮压制" value={formatPercent(delta.t1_suppression_sim)} deltaText={formatSignedPercent(delta.t1_suppression_delta)} tone={deltaTone(delta.t1_suppression_delta, true)} />
                <DeltaMetric name="折磨风险" value={formatPercent(delta.affliction_risk_sim)} deltaText={formatSignedPercent(delta.affliction_risk_delta)} tone={deltaTone(delta.affliction_risk_delta, false)} />
                <DeltaMetric name="死门风险" value={formatPercent(delta.deaths_door_risk_sim)} deltaText={formatSignedPercent(delta.deaths_door_risk_delta)} tone={deltaTone(delta.deaths_door_risk_delta, false)} />
                <DeltaMetric
                  name="预计净赚"
                  value={delta.expected_net_cashflow_sim != null ? formatCompactGold(delta.expected_net_cashflow_sim) : '—'}
                  deltaText={delta.expected_net_cashflow_delta != null ? formatSignedGold(delta.expected_net_cashflow_delta) : '0 金'}
                  tone={deltaTone(delta.expected_net_cashflow_delta, true)}
                />
                <DeltaMetric
                  name="预计支出"
                  value={formatGold(delta.planned_spend_sim)}
                  deltaText={formatSignedGold(delta.planned_spend_delta)}
                  tone={deltaTone(delta.planned_spend_delta, false)}
                />
                <DeltaMetric
                  name="预计结余"
                  value={formatGold(delta.remaining_gold_sim)}
                  deltaText={formatSignedGold(delta.remaining_gold_delta)}
                  tone={deltaTone(delta.remaining_gold_delta, true)}
                />
              </div>
            ) : null}

            {delta?.zero_reserve_warning_zh && (
              <span className="whatif-warn"><AlertIcon size={13} /><span>{delta.zero_reserve_warning_zh}</span></span>
            )}
          </div>

          <div className="whatif-actions">
            <button
              type="button"
              className="btn btn-primary btn-compact"
              disabled={isSimulating || isCommitting || inRaid || Boolean(simError) || !delta}
              onClick={onCommit}
              title={inRaid ? '地牢探索中无法锁定城镇计划' : '确认应用当前试算方案并覆盖本周锁定清单'}
            >
              {isCommitting ? '锁定中…' : inRaid ? '地牢中暂不可锁定' : '锁定为本周计划'}
            </button>
            <button type="button" className="btn btn-compact" disabled={isCommitting} onClick={onReset}>
              放弃试算
            </button>
          </div>
        </div>

        {(chips.length > 0 || summaryText || crowdedNote) && (
          <div className="whatif-sub-row">
            <div className="whatif-tags">
              {chips.map((c) => (
                <span key={c.key} className="whatif-chip">
                  <span>{c.label}</span>
                  <button
                    type="button"
                    className="whatif-chip-remove"
                    disabled={isCommitting}
                    aria-label={`移除条件 ${c.label}`}
                    onClick={c.onRemove}
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
            {(summaryText || crowdedNote) && (
              <span className="whatif-crowded" title={crowdedList.map((a) => `${a.title_zh}：${a.reason_zh}`).join('\n') || undefined}>
                {[summaryText, crowdedNote && !summaryText.includes(crowdedList[0]?.title_zh ?? '') ? crowdedNote : ''].filter(Boolean).join(' · ')}
              </span>
            )}
          </div>
        )}
      </section>
    </div>
  );
}

function DeltaMetric({ name, value, deltaText, tone }: { name: string; value: string; deltaText: string; tone: string }) {
  return (
    <span className="whatif-metric">
      <span className="whatif-metric-name">{name}</span>
      <strong>{value}</strong>
      <span className={`whatif-delta ${tone}`}>({deltaText})</span>
    </span>
  );
}
