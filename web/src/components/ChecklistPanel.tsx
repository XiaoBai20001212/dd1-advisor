import { useMemo } from 'react';
import { CheckIcon, LockIcon } from './Icons';
import { LiveBudgetBox, type LiveBudgetCalc } from './LiveBudgetBox';
import {
  formatClock, formatGold, formatHeirloomsCompact, formatSignedGold, riskModeLabel,
} from '../format';
import type {
  BudgetSummary, ChecklistItem, DisplayLabels, ProvisionPlanSet, ProvisionTier, RiskMode, SimulationDelta,
} from '../types';

interface ChecklistPanelProps {
  checklist: ChecklistItem[];
  budgetSummary: BudgetSummary;
  liveGold: number;
  lockedAt: string;
  provisionTier: ProvisionTier;
  selectedProvisions?: ProvisionPlanSet;
  labels?: DisplayLabels | null;
  activeRouteLabel: string;
  activeRiskMode: RiskMode;
  isPreviewActive: boolean;
  isSimulating: boolean;
  skipTownSpending: boolean;
  delta: SimulationDelta | null;
  bannedActions: string[];
  inRaid?: boolean;
  isMutating?: boolean;
  lockedConstraintsSummary?: string | null;
  onClearLockedConstraints?: () => void;
  onToggleBanAction?: (actionId: string) => void;
}

const STAGE_DEFS = [
  { id: 'hamlet_prep', label: '① 建筑升级与招新' },
  { id: 'loadout', label: '② 锻造、技能与配装' },
  { id: 'recovery', label: '③ 休整疗养与减压' },
  { id: 'embark', label: '④ 购补给出发' },
];

const PREP_KINDS = new Set(['dismiss_hero', 'exchange_heirloom', 'building_upgrade', 'recruit_hero']);
const LOADOUT_KINDS = new Set(['upgrade_weapon', 'upgrade_armour', 'unlock_skill', 'upgrade_skill', 'buy_nomad_trinket', 'equip_trinket']);
const RECOVERY_KINDS = new Set(['sanitarium_treatment', 'lock_quirk', 'stress_relief']);
const ITEM_ORDER: Record<string, number> = {
  dismiss_hero: 1, exchange_heirloom: 2, building_upgrade: 3, recruit_hero: 4,
  upgrade_weapon: 1, upgrade_armour: 2, unlock_skill: 3, upgrade_skill: 4, buy_nomad_trinket: 5, equip_trinket: 6,
  sanitarium_treatment: 1, lock_quirk: 2, stress_relief: 3, embark_quest: 1,
};

function resolveStageId(item: ChecklistItem): string {
  const kind = item.matcher?.kind ?? '';
  const cat = item.category.toLowerCase();
  if (PREP_KINDS.has(kind) || /^(dismiss|roster|exchange|building|recruit)/.test(cat)) return 'hamlet_prep';
  if (LOADOUT_KINDS.has(kind) || /^(weapon|armou?r|skill|unlock_skill|upgrade_|nomad|buy_nomad|trinket|equip_trinket)/.test(cat)) return 'loadout';
  if (RECOVERY_KINDS.has(kind) || /^(sanitarium|lock_quirk|stress)/.test(cat)) return 'recovery';
  return 'embark';
}

function computeLiveBudget(checklist: ChecklistItem[], liveGold: number): LiveBudgetCalc {
  let remainingSpend = 0, skillsGear = 0, sanitariumStress = 0, nomadTrinkets = 0, provisions = 0, other = 0;
  let embarkCost: number | null = null;
  for (const item of checklist) {
    if (item.completed) continue;
    const cost = Math.max(0, item.cost_gold);
    remainingSpend += cost;
    const kind = item.matcher?.kind ?? '';
    const stage = resolveStageId(item);
    if (kind === 'buy_nomad_trinket' || item.category.toLowerCase().includes('nomad')) nomadTrinkets += cost;
    else if (stage === 'loadout') skillsGear += cost;
    else if (stage === 'recovery') sanitariumStress += cost;
    else if (stage === 'embark') {
      provisions += cost;
      embarkCost = (embarkCost ?? 0) + cost;
    } else other += cost;
  }
  return { remainingSpend, projectedBalance: liveGold - remainingSpend, skillsGear, sanitariumStress, nomadTrinkets, provisions, other, embarkCost };
}

export function ChecklistPanel(props: ChecklistPanelProps) {
  const {
    checklist, budgetSummary, liveGold, lockedAt, provisionTier, selectedProvisions, labels,
    activeRouteLabel, activeRiskMode, isPreviewActive, isSimulating, skipTownSpending, delta, bannedActions,
    inRaid = false, isMutating = false, lockedConstraintsSummary, onClearLockedConstraints, onToggleBanAction,
  } = props;

  const stageGroups = useMemo(() => {
    const buckets = new Map<string, ChecklistItem[]>(STAGE_DEFS.map((d) => [d.id, []]));
    for (const item of checklist) buckets.get(resolveStageId(item))?.push(item);
    return STAGE_DEFS.map((d) => ({
      id: d.id,
      label: d.label,
      items: [...(buckets.get(d.id) ?? [])].sort(
        (a, b) => (ITEM_ORDER[a.matcher?.kind ?? ''] ?? 10) - (ITEM_ORDER[b.matcher?.kind ?? ''] ?? 10) || a.priority - b.priority,
      ),
    })).filter((g) => g.items.length > 0);
  }, [checklist]);

  const doneCount = checklist.filter((item) => item.completed).length;
  const townActionCount = checklist.filter((item) => resolveStageId(item) !== 'embark').length;
  const liveBudget = useMemo(() => computeLiveBudget(checklist, liveGold), [checklist, liveGold]);
  const bannedSet = useMemo(() => new Set(bannedActions), [bannedActions]);
  const reasonsList = useMemo(() => checklist.filter((i) => i.reason.trim().length > 0), [checklist]);

  const syncClass = !isPreviewActive
    ? 'is-unchanged'
    : isSimulating
      ? 'is-preview'
      : skipTownSpending || delta?.town_actions_unchanged === false
        ? 'is-changed'
        : 'is-unchanged';

  const syncTitle = isSimulating
    ? '正在联动试算左栏待办…'
    : skipTownSpending
      ? '按现状出发 · 跳过额外城镇花销'
      : `已联动：${activeRouteLabel} · ${riskModeLabel(activeRiskMode)}`;

  let syncSub = '';
  if (isPreviewActive && !isSimulating) {
    if (skipTownSpending) {
      syncSub = '仅按当前英雄、状态与现金核算补给与出征风险';
    } else if (delta?.town_actions_unchanged) {
      syncSub = '城镇操作与主推一致，仅路线/补给不同';
    } else if (delta) {
      const extras = [
        delta.crowded_out_actions.length > 0 ? `挤出 ${delta.crowded_out_actions.length} 项` : '',
        delta.added_actions.length > 0 ? `新增 ${delta.added_actions.length} 项` : '',
      ].filter(Boolean).join(' · ');
      syncSub = `城镇花销变化 ${formatSignedGold(delta.planned_spend_delta)}${extras ? ` · ${extras}` : ''}`;
    }
  }

  return (
    <aside className="panel checklist-panel rail-panel" aria-label="本周行动清单">
      <div className="panel-body">
        <div
          className={`rail-sync-banner ${syncClass}`}
          title={`同周锁定于 ${formatClock(lockedAt)}，游戏内完成操作后自动打勾`}
        >
          <span>{syncTitle}</span>
          <span className="num" style={{ fontSize: '0.76rem' }}>
            <LockIcon size={12} style={{ display: 'inline', verticalAlign: '-1px', marginInlineEnd: 3 }} />
            待办 {doneCount}/{checklist.length}
          </span>
          {syncSub && <span className="rail-sync-sub">{syncSub}</span>}
        </div>

        {!isPreviewActive && lockedConstraintsSummary && (
          <div className="lock-notice" role="status">
            <span className="lock-notice-lead">
              <LockIcon size={13} />
              <span>已锁定自定义条件：{lockedConstraintsSummary}</span>
            </span>
            {onClearLockedConstraints && (
              <button
                type="button"
                className="btn btn-micro"
                disabled={inRaid || isMutating}
                onClick={onClearLockedConstraints}
                title={inRaid ? '地牢探索中无法恢复默认城镇规划' : '清除已锁定的自定义条件并恢复默认推荐'}
              >
                恢复默认
              </button>
            )}
          </div>
        )}

        <LiveBudgetBox
          liveGold={liveGold}
          budgetSummary={budgetSummary}
          calc={liveBudget}
          provisionTier={provisionTier}
          selectedProvisions={selectedProvisions}
        />

        {townActionCount === 0 && (
          <div className="check-empty-note" role="status">
            按当前现状，镇上无需再额外花钱或折腾，直接按推荐阵型与补给出发即可。
          </div>
        )}

        {stageGroups.length > 0 && (
          <div className="checklist-stages">
            {stageGroups.map((group) => {
              const gDone = group.items.filter((i) => i.completed).length;
              return (
                <section key={group.id} className="checklist-stage" aria-label={group.label}>
                  <header className="checklist-stage-head">
                    <span className="checklist-stage-title">{group.label}</span>
                    <span className={`badge num ${gDone === group.items.length ? 'badge-safe' : ''}`}>
                      {gDone}/{group.items.length}
                    </span>
                  </header>
                  <ol className="checklist-list">
                    {group.items.map((item) => (
                      <ChecklistRow
                        key={item.id}
                        item={item}
                        labels={labels}
                        inRaid={inRaid}
                        isBanned={Boolean(item.action_id && bannedSet.has(item.action_id))}
                        onToggleBanAction={onToggleBanAction}
                      />
                    ))}
                  </ol>
                </section>
              );
            })}
          </div>
        )}

        {reasonsList.length > 0 && (
          <details className="fold-details">
            <summary>查看各步骤原因说明 ({reasonsList.length})</summary>
            <ul className="budget-deferred-list">
              {reasonsList.map((item) => (
                <li key={`r-${item.id}`}>
                  <strong>{item.title}</strong>：{item.reason}
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </aside>
  );
}

function renderChecklistTitle(title: string) {
  const parts = title.split(/(\(Lv\s*\d+\s*->\s*\d+\))/g);
  if (parts.length <= 1) return title;
  return parts.map((part, idx) =>
    idx % 2 === 1 ? <span key={idx} className="check-nowrap">{part}</span> : part,
  );
}

function ChecklistRow({
  item, labels, inRaid, isBanned, onToggleBanAction,
}: {
  item: ChecklistItem;
  labels?: DisplayLabels | null;
  inRaid: boolean;
  isBanned: boolean;
  onToggleBanAction?: (actionId: string) => void;
}) {
  const heirloomText = formatHeirloomsCompact(item.cost_heirlooms, labels);
  const costText = item.cost_gold > 0
    ? (heirloomText ? `${formatGold(item.cost_gold)} · ${heirloomText}` : formatGold(item.cost_gold))
    : (heirloomText || '免费');
  const canBan = !item.completed && Boolean(item.action_id) && Boolean(onToggleBanAction) && item.matcher?.kind !== 'embark_quest';

  return (
    <li className={`checklist-item ${item.completed ? 'is-done' : ''} ${isBanned ? 'is-banned' : ''}`} title={item.reason || undefined}>
      <span className="check-mark" role="img" aria-label={item.completed ? '已完成' : '待完成'}>
        {item.completed ? <CheckIcon size={12} /> : null}
      </span>
      <div className="check-content">
        <div className="check-top-line">
          <span className="check-title">{renderChecklistTitle(item.title)}</span>
          <span className="check-actions">
            <span className="check-cost num">{costText}</span>
            {canBan && item.action_id && onToggleBanAction && (
              <button
                type="button"
                className="check-ban-btn"
                aria-pressed={isBanned}
                disabled={inRaid}
                onClick={() => onToggleBanAction(item.action_id!)}
                title={inRaid ? '地牢探索中暂不可调整城镇试算' : '试算跳过此项城镇操作'}
              >
                {isBanned ? '恢复' : '先不做'}
              </button>
            )}
          </span>
        </div>
      </div>
    </li>
  );
}
