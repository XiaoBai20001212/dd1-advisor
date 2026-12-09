import { dungeonLabel, lengthLabel, questTypeLabel } from '../format';
import type {
  ChecklistItem,
  ChecklistStatus,
  DisplayLabels,
  HypotheticalExchange,
  PlanApiResponse,
  RiskMode,
  ScenarioConstraints,
  SimulationDelta,
  WarningItem,
} from '../types';

export function createEmptyConstraints(): ScenarioConstraints {
  return {
    pin_quest_index: null,
    pin_heroes: [],
    ban_heroes: [],
    keep_heroes: [],
    torch_strategy: null,
    gold_reserve_floor: null,
    pin_actions: [],
    ban_actions: [],
    hypothetical_exchanges: [],
    amortization_weeks: null,
    skip_town_spending: false,
  };
}

function sortUniqueNums(list?: number[] | null): number[] {
  return [...new Set(list ?? [])].sort((a, b) => a - b);
}

function sortUniqueStrs(list?: string[] | null): string[] {
  return [...new Set((list ?? []).map((s) => s.trim()).filter(Boolean))].sort();
}

function normalizeExchanges(list?: HypotheticalExchange[] | null): HypotheticalExchange[] {
  return [...(list ?? [])]
    .map((ex) => ({
      from_type: ex.from_type.trim(),
      to_type: ex.to_type.trim(),
      count: Number(ex.count) || 0,
    }))
    .sort((a, b) => a.from_type.localeCompare(b.from_type) || a.to_type.localeCompare(b.to_type) || a.count - b.count);
}

export function normalizeConstraints(c?: ScenarioConstraints | null): ScenarioConstraints {
  if (!c) return createEmptyConstraints();
  return {
    pin_quest_index: c.pin_quest_index ?? null,
    pin_heroes: sortUniqueNums(c.pin_heroes),
    ban_heroes: sortUniqueNums(c.ban_heroes),
    keep_heroes: sortUniqueNums(c.keep_heroes),
    torch_strategy: c.torch_strategy ?? null,
    gold_reserve_floor: c.gold_reserve_floor ?? null,
    pin_actions: sortUniqueStrs(c.pin_actions),
    ban_actions: sortUniqueStrs(c.ban_actions),
    hypothetical_exchanges: normalizeExchanges(c.hypothetical_exchanges),
    amortization_weeks: c.amortization_weeks ?? null,
    skip_town_spending: Boolean(c.skip_town_spending),
  };
}

export function isConstraintsEmpty(c: ScenarioConstraints): boolean {
  return (
    c.pin_quest_index == null &&
    c.pin_heroes.length === 0 &&
    c.ban_heroes.length === 0 &&
    c.keep_heroes.length === 0 &&
    !c.torch_strategy &&
    c.gold_reserve_floor == null &&
    c.pin_actions.length === 0 &&
    c.ban_actions.length === 0 &&
    c.hypothetical_exchanges.length === 0 &&
    c.amortization_weeks == null &&
    !c.skip_town_spending
  );
}

function arraysEqual<T>(a: T[], b: T[]): boolean {
  return a.length === b.length && a.every((item, idx) => item === b[idx]);
}

export function areConstraintsEqual(a: ScenarioConstraints, b: ScenarioConstraints): boolean {
  const na = normalizeConstraints(a);
  const nb = normalizeConstraints(b);
  return (
    na.pin_quest_index === nb.pin_quest_index &&
    na.torch_strategy === nb.torch_strategy &&
    na.gold_reserve_floor === nb.gold_reserve_floor &&
    na.amortization_weeks === nb.amortization_weeks &&
    Boolean(na.skip_town_spending) === Boolean(nb.skip_town_spending) &&
    arraysEqual(na.pin_heroes, nb.pin_heroes) &&
    arraysEqual(na.ban_heroes, nb.ban_heroes) &&
    arraysEqual(na.keep_heroes, nb.keep_heroes) &&
    arraysEqual(na.pin_actions, nb.pin_actions) &&
    arraysEqual(na.ban_actions, nb.ban_actions) &&
    na.hypothetical_exchanges.length === nb.hypothetical_exchanges.length &&
    na.hypothetical_exchanges.every(
      (ex, i) =>
        ex.from_type === nb.hypothetical_exchanges[i].from_type &&
        ex.to_type === nb.hypothetical_exchanges[i].to_type &&
        ex.count === nb.hypothetical_exchanges[i].count,
    )
  );
}

export function mergeChecklistStatus(items: ChecklistItem[], statuses?: ChecklistStatus[]): ChecklistItem[] {
  if (!statuses?.length) return items;
  const map = new Map(statuses.map((s) => [s.id, s.completed]));
  return items.map((item) => (map.has(item.id) ? { ...item, completed: Boolean(map.get(item.id)) } : item));
}

export function mergePreviewWarnings(
  baseWarnings: WarningItem[] | undefined,
  simWarnings: WarningItem[] | undefined,
): WarningItem[] {
  const sim = Array.isArray(simWarnings) ? simWarnings : [];
  const unknownBase = (baseWarnings ?? []).filter(
    (w) => w && typeof w === 'object' && w.code === 'UNKNOWN_SAVE_FIELD',
  );
  if (unknownBase.length === 0) return sim;
  const seen = new Set(sim.map((w) => `${w.code}::${w.message}`));
  return [...unknownBase.filter((w) => !seen.has(`${w.code}::${w.message}`)), ...sim];
}

export interface WhatIfLookups {
  heroNames: Map<number, string>;
  currentActionTitles: Map<string, string>;
  questTitles: Map<number, string>;
}

export function buildWhatIfLookups(
  baseData: PlanApiResponse | null,
  effectiveData: PlanApiResponse | null,
  delta: SimulationDelta | null,
  labels: DisplayLabels | null,
): WhatIfLookups {
  const heroNames = new Map<number, string>();
  const currentActionTitles = new Map<string, string>();
  const questTitles = new Map<number, string>();
  if (!baseData) return { heroNames, currentActionTitles, questTitles };

  for (const h of [...baseData.snapshot.roster, ...baseData.snapshot.stage_coach_recruits]) {
    heroNames.set(h.guid, h.name);
  }
  const nomadNames = new Map<string, string>();
  for (const t of baseData.snapshot.nomad_wagon_trinkets) {
    const label = `购入 ${t.name_zh}`;
    nomadNames.set(t.id, label);
    currentActionTitles.set(`nomad_trinket:${t.id}`, label);
    currentActionTitles.set(`buy_nomad:${t.id}`, label);
  }
  const nomadAdvices = [
    ...(baseData.plan.hamlet_advice.nomad_trinket_advice ?? []),
    ...(effectiveData?.plan.hamlet_advice.nomad_trinket_advice ?? []),
  ];
  for (const adv of nomadAdvices) {
    const lbl = nomadNames.get(adv.trinket_id);
    if (adv.action_id && lbl) currentActionTitles.set(adv.action_id, lbl);
  }
  for (const item of [...baseData.plan.checklist, ...(effectiveData?.plan.checklist ?? [])]) {
    if (item.action_id) currentActionTitles.set(item.action_id, item.title);
  }
  const deferredList = [
    ...(baseData.plan.budget_summary.deferred_or_skipped ?? []),
    ...(effectiveData?.plan.budget_summary.deferred_or_skipped ?? []),
  ];
  for (const d of deferredList) {
    if (d.action_id) currentActionTitles.set(d.action_id, d.title_zh);
  }
  for (const c of delta?.crowded_out_actions ?? []) currentActionTitles.set(c.action_id, c.title_zh);
  for (const a of delta?.added_actions ?? []) currentActionTitles.set(a.action_id, a.title_zh);
  for (const q of baseData.snapshot.quests) {
    const dZh = q.dungeon_name_zh || dungeonLabel(q.dungeon, labels);
    const qt = q.quest_type ? questTypeLabel(q.quest_type, labels) : '';
    questTitles.set(q.index, `${dZh}·${lengthLabel(q.length)}${qt}`);
  }
  return { heroNames, currentActionTitles, questTitles };
}

export interface RestoreDecisionInput {
  baseData: PlanApiResponse;
  baseConstraints: ScenarioConstraints;
  preferredRiskMode: RiskMode | null;
  savedRank: number | null;
  savedQuestIndex: number | null;
}

export interface RestoreDecision {
  resetRankToOne: boolean;
  draftConstraints: ScenarioConstraints | null;
  draftRiskMode: RiskMode | null;
}

export function computeRestoreDecision({
  baseData, baseConstraints, preferredRiskMode, savedRank, savedQuestIndex,
}: RestoreDecisionInput): RestoreDecision {
  const targetRisk = preferredRiskMode && preferredRiskMode !== baseData.risk_mode ? preferredRiskMode : null;
  const lockedQuest = baseConstraints.pin_quest_index ?? null;
  if (lockedQuest != null) {
    return {
      resetRankToOne: Boolean(savedRank && savedRank > 1),
      draftConstraints: targetRisk ? { ...baseConstraints, pin_quest_index: null } : null,
      draftRiskMode: targetRisk,
    };
  }
  let targetPin: number | null = null;
  if (savedRank && savedRank > 1) {
    if (savedQuestIndex != null && baseData.snapshot.quests.some((q) => q.index === savedQuestIndex)) {
      targetPin = savedQuestIndex;
    } else if (!targetRisk) {
      targetPin = baseData.plan.quest_recommendations.find((r) => r.rank === savedRank)?.quest_index ?? null;
    }
  }
  const resetRankToOne = targetPin == null && Boolean(savedRank && savedRank > 1);
  if (!targetRisk && targetPin == null) {
    return { resetRankToOne, draftConstraints: null, draftRiskMode: null };
  }
  return {
    resetRankToOne,
    draftConstraints: { ...baseConstraints, pin_quest_index: targetPin },
    draftRiskMode: targetRisk,
  };
}
