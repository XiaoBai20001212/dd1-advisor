import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { commitPlan, isAbortError, isConflictError, simulatePlan } from '../api';
import type {
  CalcResponse,
  ChecklistItem,
  HeroViewMeta,
  PlanApiResponse,
  RiskMode,
  ScenarioConstraints,
  SimulateResponse,
  TorchStrategy,
} from '../types';
import { extractErrorMessage } from './advisorDigest';
import {
  areConstraintsEqual,
  createEmptyConstraints,
  isConstraintsEmpty,
  mergeChecklistStatus,
  mergePreviewWarnings,
  normalizeConstraints,
} from './whatIfHelpers';

export {
  areConstraintsEqual,
  createEmptyConstraints,
  isConstraintsEmpty,
  mergeChecklistStatus,
  mergePreviewWarnings,
  normalizeConstraints,
};

function buildBaseSyncKey(plan: PlanApiResponse | null, normBase: ScenarioConstraints): string {
  if (!plan) return '';
  return `${plan.week}::${plan.plan.plan_id}::${plan.risk_mode}::${JSON.stringify(normBase)}`;
}

const toggleNum = (list: number[], id: number): number[] =>
  list.includes(id) ? list.filter((x) => x !== id) : [...list, id].sort((a, b) => a - b);
const toggleStr = (list: string[], id: string): string[] =>
  list.includes(id) ? list.filter((x) => x !== id) : [...list, id].sort();

export interface UseWhatIfOptions {
  basePlan: PlanApiResponse | null;
  onCommitted?: (committed: PlanApiResponse) => void;
  onNotify?: (tone: 'info' | 'safe' | 'error', text: string) => void;
}

export function useWhatIf({ basePlan, onCommitted, onNotify }: UseWhatIfOptions) {
  const baseConstraints = useMemo(
    () => normalizeConstraints(basePlan?.active_constraints),
    [basePlan?.active_constraints],
  );
  const baseSyncKey = useMemo(() => buildBaseSyncKey(basePlan, baseConstraints), [baseConstraints, basePlan]);

  const [constraints, setConstraints] = useState<ScenarioConstraints>(() => baseConstraints);
  const [draftRiskMode, setDraftRiskMode] = useState<RiskMode | null>(null);
  const [isSimulating, setIsSimulating] = useState(false);
  const [isCommitting, setIsCommitting] = useState(false);
  const [simError, setSimError] = useState<string | null>(null);
  const [simResult, setSimResult] = useState<SimulateResponse | null>(null);

  const draftRef = useRef({ constraints: baseConstraints, draftRiskMode: null as RiskMode | null });
  const abortRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);
  const committingRef = useRef(false);
  const lastBaseKeyRef = useRef(baseSyncKey);

  const abortInFlight = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  const syncToConstraints = useCallback((target: ScenarioConstraints) => {
    abortInFlight();
    seqRef.current += 1;
    const norm = normalizeConstraints(target);
    draftRef.current = { constraints: norm, draftRiskMode: null };
    setConstraints(norm);
    setDraftRiskMode(null);
    setSimResult(null);
    setSimError(null);
    setIsSimulating(false);
  }, [abortInFlight]);

  const reset = useCallback(() => {
    syncToConstraints(baseConstraints);
  }, [baseConstraints, syncToConstraints]);

  useEffect(() => {
    if (!baseSyncKey || lastBaseKeyRef.current === baseSyncKey) return;
    lastBaseKeyRef.current = baseSyncKey;
    syncToConstraints(baseConstraints);
  }, [baseConstraints, baseSyncKey, syncToConstraints]);

  useEffect(() => () => abortInFlight(), [abortInFlight]);

  const applyDraft = useCallback((nextConstraints: ScenarioConstraints, nextRisk: RiskMode | null) => {
    const normNext = normalizeConstraints(nextConstraints);
    const normalizedRisk = basePlan && nextRisk === basePlan.risk_mode ? null : nextRisk;
    draftRef.current = { constraints: normNext, draftRiskMode: normalizedRisk };
    setConstraints(normNext);
    setDraftRiskMode(normalizedRisk);

    abortInFlight();
    const seq = ++seqRef.current;
    if (!basePlan || (areConstraintsEqual(normNext, baseConstraints) && normalizedRisk === null)) {
      setSimResult(null);
      setSimError(null);
      setIsSimulating(false);
      return;
    }

    const controller = new AbortController();
    abortRef.current = controller;
    setIsSimulating(true);
    setSimError(null);

    simulatePlan({ risk_mode: normalizedRisk ?? basePlan.risk_mode, constraints: normNext }, controller.signal)
      .then((resp) => {
        if (seq !== seqRef.current || controller.signal.aborted) return;
        setSimResult(resp);
        setSimError(null);
        setIsSimulating(false);
      })
      .catch((err) => {
        if (controller.signal.aborted || isAbortError(err)) {
          if (seq === seqRef.current) setIsSimulating(false);
          return;
        }
        if (seq !== seqRef.current) return;
        if (isConflictError(err)) {
          setSimResult(null);
          setSimError('本次试算被更新的请求取代，请重试当前条件');
          setIsSimulating(false);
          return;
        }
        setSimError(extractErrorMessage(err, '试算失败，请调整条件后重试'));
        setIsSimulating(false);
      });
  }, [abortInFlight, baseConstraints, basePlan]);

  const patch = useCallback((fn: (c: ScenarioConstraints) => ScenarioConstraints) => {
    const cur = draftRef.current;
    applyDraft(fn(cur.constraints), cur.draftRiskMode);
  }, [applyDraft]);

  const previewRoute = useCallback((questIndex: number | null) => {
    const cur = draftRef.current;
    const basePrimary = basePlan?.plan.quest_recommendations[0]?.quest_index ?? null;
    const sameOther =
      areConstraintsEqual({ ...cur.constraints, pin_quest_index: baseConstraints.pin_quest_index }, baseConstraints) &&
      cur.draftRiskMode === null;
    const nextPin =
      questIndex === null
        ? null
        : baseConstraints.pin_quest_index == null && questIndex === basePrimary && sameOther
          ? null
          : questIndex;
    applyDraft({ ...cur.constraints, pin_quest_index: nextPin }, cur.draftRiskMode);
  }, [applyDraft, baseConstraints, basePlan]);

  const previewRiskMode = useCallback((mode: RiskMode) => {
    const nextPin = basePlan && mode === basePlan.risk_mode ? (baseConstraints.pin_quest_index ?? null) : null;
    applyDraft({ ...draftRef.current.constraints, pin_quest_index: nextPin }, mode);
  }, [applyDraft, baseConstraints.pin_quest_index, basePlan]);

  const embarkAsIs = useCallback((enabled = true) => patch((c) => ({ ...c, skip_town_spending: enabled })), [patch]);

  const togglePinHero = useCallback((guid: number) => {
    const c = draftRef.current.constraints;
    if (!c.pin_heroes.includes(guid) && c.pin_heroes.length >= 4) {
      onNotify?.('error', '最多只能锁定 4 名出征英雄');
      return;
    }
    patch((prev) => ({
      ...prev,
      pin_heroes: toggleNum(prev.pin_heroes, guid),
      ban_heroes: prev.ban_heroes.filter((x) => x !== guid),
    }));
  }, [onNotify, patch]);

  const toggleBanHero = useCallback((guid: number) => {
    patch((c) => ({
      ...c,
      ban_heroes: toggleNum(c.ban_heroes, guid),
      pin_heroes: c.pin_heroes.filter((x) => x !== guid),
    }));
  }, [patch]);

  const toggleKeepHero = useCallback((guid: number) => {
    patch((c) => ({ ...c, keep_heroes: toggleNum(c.keep_heroes, guid) }));
  }, [patch]);

  const setTorch = useCallback((strategy: TorchStrategy | null) => {
    patch((c) => ({ ...c, torch_strategy: strategy }));
  }, [patch]);

  const setReserveFloor = useCallback((gold: number | null) => {
    patch((c) => ({ ...c, gold_reserve_floor: gold }));
  }, [patch]);

  const togglePinAction = useCallback((id: string) => {
    patch((c) => ({
      ...c,
      pin_actions: toggleStr(c.pin_actions, id),
      ban_actions: c.ban_actions.filter((x) => x !== id),
    }));
  }, [patch]);

  const toggleBanAction = useCallback((id: string) => {
    patch((c) => ({
      ...c,
      ban_actions: toggleStr(c.ban_actions, id),
      pin_actions: c.pin_actions.filter((x) => x !== id),
    }));
  }, [patch]);

  const commit = useCallback(async (expectedFingerprint?: string): Promise<PlanApiResponse | null> => {
    if (!basePlan || committingRef.current) return null;
    committingRef.current = true;
    setIsCommitting(true);
    setSimError(null);
    try {
      const committed = await commitPlan({
        expected_save_fingerprint: expectedFingerprint ?? basePlan.save_fingerprint,
        risk_mode: draftRef.current.draftRiskMode ?? basePlan.risk_mode,
        constraints: draftRef.current.constraints,
      });
      const committedConstraints = normalizeConstraints(committed.active_constraints);
      lastBaseKeyRef.current = buildBaseSyncKey(committed, committedConstraints);
      syncToConstraints(committedConstraints);
      onCommitted?.(committed);
      return committed;
    } catch (err) {
      const msg = extractErrorMessage(err, '锁定为本周计划失败');
      setSimError(msg);
      onNotify?.('error', msg);
      return null;
    } finally {
      committingRef.current = false;
      setIsCommitting(false);
    }
  }, [basePlan, onCommitted, onNotify, syncToConstraints]);

  const isPreviewActive =
    !areConstraintsEqual(constraints, baseConstraints) ||
    (draftRiskMode !== null && basePlan !== null && draftRiskMode !== basePlan.risk_mode);
  const activeRiskMode: RiskMode = draftRiskMode ?? basePlan?.risk_mode ?? 'balanced';

  const effectiveChecklist = useMemo<ChecklistItem[]>(
    () =>
      isPreviewActive && simResult
        ? mergeChecklistStatus(simResult.simulated_plan.checklist, simResult.checklist_status)
        : (basePlan?.plan.checklist ?? []),
    [basePlan, isPreviewActive, simResult],
  );

  const effectivePlan = useMemo<CalcResponse | null>(
    () =>
      isPreviewActive && simResult
        ? { ...simResult.simulated_plan, checklist: effectiveChecklist }
        : (basePlan?.plan ?? null),
    [basePlan, effectiveChecklist, isPreviewActive, simResult],
  );

  const effectiveHeroMeta = useMemo<Record<string, HeroViewMeta>>(
    () => (isPreviewActive && simResult ? simResult.hero_meta : (basePlan?.hero_meta ?? {})),
    [basePlan, isPreviewActive, simResult],
  );

  const effectiveApiData = useMemo<PlanApiResponse | null>(() => {
    if (!basePlan || !effectivePlan || !isPreviewActive || !simResult) return basePlan;
    return {
      ...basePlan,
      risk_mode: simResult.risk_mode,
      plan: effectivePlan,
      hero_meta: effectiveHeroMeta,
      active_constraints: constraints,
      warnings: mergePreviewWarnings(basePlan.warnings, simResult.simulated_plan.warnings),
    };
  }, [basePlan, constraints, effectiveHeroMeta, effectivePlan, isPreviewActive, simResult]);

  return {
    baseConstraints, constraints, draftRiskMode, activeRiskMode, isPreviewActive, isSimulating, isCommitting,
    simError, simResult, delta: isPreviewActive ? (simResult?.delta ?? null) : null,
    effectivePlan, effectiveChecklist, effectiveHeroMeta, effectiveApiData,
    restoreDraft: applyDraft, previewRoute, previewRiskMode, embarkAsIs, togglePinHero, toggleBanHero,
    toggleKeepHero, setTorch, setReserveFloor, togglePinAction, toggleBanAction, commit, reset,
  };
}
