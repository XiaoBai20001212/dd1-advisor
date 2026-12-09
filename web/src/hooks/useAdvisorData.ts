import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, copyTextToClipboard, fetchBrief, fetchLabels, fetchPlan, fetchStyleDiff, postReplan, postRescan } from '../api';
import { riskModeLabel } from '../format';
import type { BriefApiResponse, DisplayLabels, MutatingAction, PlanApiResponse, RiskMode, StyleDiffResponse } from '../types';
import { extractErrorMessage, isServiceUnavailableError } from './advisorDigest';
import { useAdvisorPolling } from './useAdvisorPolling';
import { useToast } from './useToast';

export type { ToastMessage } from './advisorDigest';
const MAX_LABELS_AUTO_RETRIES = 3;
const LABELS_RETRY_BASE_MS = 2_000;

export interface LabelsFetchState {
  cachedFp: string;
  lastFp: string;
  bypassCache: boolean;
  autoRetryCount: number;
}
export interface LabelsEffectParams {
  canFetch: boolean;
  gameFingerprint: string;
  state: LabelsFetchState;
  fetchFn?: typeof fetchLabels;
  onSuccess: (resp: DisplayLabels) => void;
  onScheduleRetry: () => void;
  retryBaseMs?: number;
}

/** StrictMode-safe lifecycle runner for `GET /api/labels` with exponential retry. */
export function runLabelsFetchEffect({
  canFetch, gameFingerprint, state, fetchFn = fetchLabels,
  onSuccess, onScheduleRetry, retryBaseMs = LABELS_RETRY_BASE_MS,
}: LabelsEffectParams): (() => void) | undefined {
  if (!canFetch || !gameFingerprint) {
    state.autoRetryCount = 0;
    return undefined;
  }
  if (state.lastFp !== gameFingerprint) {
    state.lastFp = gameFingerprint;
    state.autoRetryCount = 0;
  }
  if (state.cachedFp === gameFingerprint) return undefined;

  const controller = new AbortController();
  let retryTimer: ReturnType<typeof globalThis.setTimeout> | null = null;
  fetchFn({ gameFingerprint, bypassCache: state.bypassCache, signal: controller.signal })
    .then((resp) => {
      if (controller.signal.aborted) return;
      state.cachedFp = resp.game_fingerprint || gameFingerprint;
      state.bypassCache = false;
      state.autoRetryCount = 0;
      onSuccess(resp);
    })
    .catch((err) => {
      if (controller.signal.aborted || (err instanceof ApiError && err.status === 404)) return;
      if (state.autoRetryCount >= MAX_LABELS_AUTO_RETRIES) return;
      retryTimer = globalThis.setTimeout(() => {
        if (controller.signal.aborted) return;
        state.autoRetryCount += 1;
        onScheduleRetry();
      }, retryBaseMs * 2 ** state.autoRetryCount);
    });
  return () => {
    controller.abort();
    if (retryTimer !== null) globalThis.clearTimeout(retryTimer);
  };
}

export function useAdvisorData() {
  const [brief, setBrief] = useState<BriefApiResponse | null>(null);
  const [labels, setLabels] = useState<DisplayLabels | null>(null);
  const [labelsRetryTick, setLabelsRetryTick] = useState(0);
  const [styleDiff, setStyleDiff] = useState<StyleDiffResponse | null>(null);
  const [styleDiffLoading, setStyleDiffLoading] = useState(false);
  const [mutatingAction, setMutatingAction] = useState<MutatingAction>(null);
  const [isCopyingBrief, setIsCopyingBrief] = useState(false);
  const mutationInFlightRef = useRef(false);
  const copyBriefInFlightRef = useRef(false);
  const styleDiffKeyRef = useRef('');
  const labelsStateRef = useRef<LabelsFetchState>({ cachedFp: '', lastFp: '', bypassCache: false, autoRetryCount: 0 });
  const { toast, showToast } = useToast();

  const clearDerived = useCallback(() => {
    setBrief(null);
    styleDiffKeyRef.current = '';
    setStyleDiff(null);
  }, []);

  const poll = useAdvisorPolling({ mutationInFlightRef, onWeekChanged: clearDerived, showToast });
  const gameFingerprint = poll.status?.game_fingerprint?.trim() ?? '';
  const canFetchStatic = poll.status?.ready === true && poll.connectionState !== 'offline' && poll.connectionState !== 'init_error';

  useEffect(() => runLabelsFetchEffect({
    canFetch: canFetchStatic && Boolean(gameFingerprint), gameFingerprint,
    state: labelsStateRef.current, onSuccess: setLabels, onScheduleRetry: () => setLabelsRetryTick((t) => t + 1),
  }), [canFetchStatic, gameFingerprint, labelsRetryTick]);
  const styleDiffKey = poll.data && !poll.data.snapshot.in_raid ? `${poll.data.save_fingerprint}::${poll.data.plan.plan_id}` : '';
  useEffect(() => {
    if (!canFetchStatic || !styleDiffKey) {
      if (!styleDiffKey) setStyleDiff(null);
      return undefined;
    }
    if (styleDiffKeyRef.current === styleDiffKey) return undefined;
    const controller = new AbortController();
    setStyleDiffLoading(true);
    fetchStyleDiff(controller.signal)
      .then((resp) => {
        if (controller.signal.aborted) return;
        styleDiffKeyRef.current = styleDiffKey;
        setStyleDiff(resp);
      })
      .catch(() => undefined)
      .finally(() => {
        if (!controller.signal.aborted) setStyleDiffLoading(false);
      });
    return () => controller.abort();
  }, [canFetchStatic, styleDiffKey]);
  const handleMutationError = useCallback((err: unknown, fallbackMsg: string, prefix = '') => {
    const msg = extractErrorMessage(err, fallbackMsg);
    showToast('error', `${prefix}${msg}`);
    if (isServiceUnavailableError(err)) void poll.handleServiceUnavailable(msg);
    else if (err instanceof ApiError) {
      if (poll.data) poll.markOnline();
      else poll.markInitError(msg);
    } else poll.markOffline(msg);
  }, [poll, showToast]);
  const acceptNewPlan = useCallback((next: PlanApiResponse, toastText: string) => {
    poll.applyPlanResponse(next, false, true);
    clearDerived();
    poll.markOnline();
    void poll.refreshStatus();
    showToast('safe', toastText);
  }, [clearDerived, poll, showToast]);
  const applyCommittedPlan = useCallback((committed: PlanApiResponse) => {
    poll.nextPlanSeq();
    acceptNewPlan(committed, `已锁定第 ${committed.week} 周新方案（风格：${riskModeLabel(committed.risk_mode)}）`);
  }, [acceptNewPlan, poll]);
  const runMutation = useCallback(async (action: Exclude<MutatingAction, null>, task: (seq: number) => Promise<void>) => {
    if (mutationInFlightRef.current) return;
    mutationInFlightRef.current = true;
    const seq = poll.nextPlanSeq();
    setMutatingAction(action);
    poll.updateConnection('syncing');
    try {
      await task(seq);
    } finally {
      mutationInFlightRef.current = false;
      setMutatingAction(null);
    }
  }, [poll]);
  const handleReplan = useCallback((riskMode?: RiskMode) => runMutation('replan', async (seq) => {
    try {
      const next = await postReplan(riskMode);
      if (poll.isLatestPlanSeq(seq)) acceptNewPlan(next, `已完成第 ${next.week} 周重新规划（风格：${riskModeLabel(next.risk_mode)}）`);
    } catch (err) {
      handleMutationError(err, '重新规划失败');
    }
  }), [acceptNewPlan, handleMutationError, poll, runMutation]);
  const handleRescan = useCallback(() => runMutation('rescan', async (seq) => {
    let rescanned = false;
    try {
      const res = await postRescan();
      rescanned = true;
      labelsStateRef.current = { ...labelsStateRef.current, cachedFp: '', bypassCache: true, autoRetryCount: 0 };
      setLabelsRetryTick((t) => t + 1);
      poll.setStatus(res.status);
      clearDerived();
      const refreshed = await fetchPlan();
      if (poll.isLatestPlanSeq(seq)) poll.applyPlanResponse(refreshed, false, true);
      poll.markOnline();
      void poll.refreshHistory(false);
      showToast('safe', `已重建游戏真值库：${res.heroes_count} 英雄 / ${res.monsters_count} 怪物 / ${res.trinkets_count} 饰品`);
    } catch (err) {
      handleMutationError(err, rescanned ? '拉取最新计划失败' : '重新扫描游戏目录失败', rescanned ? '游戏真值库已重建，但刷新本周计划失败：' : '');
    }
  }), [clearDerived, handleMutationError, poll, runMutation, showToast]);
  const loadBrief = useCallback(async () => {
    try {
      const resp = await fetchBrief();
      setBrief(resp);
      return resp;
    } catch (err) {
      showToast('error', extractErrorMessage(err, '获取简报失败'));
      return null;
    }
  }, [showToast]);
  const handleCopyBrief = useCallback(async () => {
    if (copyBriefInFlightRef.current) return;
    copyBriefInFlightRef.current = true;
    setIsCopyingBrief(true);
    try {
      const resp = await loadBrief();
      if (!resp) return;
      const ok = await copyTextToClipboard(resp.markdown);
      showToast(ok ? 'safe' : 'error', ok ? `已复制极简简报（${resp.char_count} 字符），可直接粘贴给 AI` : '浏览器拒绝写入剪贴板，请切到「复盘与终局规划」手动复制');
    } finally {
      copyBriefInFlightRef.current = false;
      setIsCopyingBrief(false);
    }
  }, [loadBrief, showToast]);
  const handleRetryConnection = useCallback(() => {
    if (!gameFingerprint || labelsStateRef.current.cachedFp !== gameFingerprint) {
      labelsStateRef.current.autoRetryCount = 0;
      setLabelsRetryTick((t) => t + 1);
    }
    poll.retryConnection();
  }, [gameFingerprint, poll]);

  return {
    data: poll.data, status: poll.status, history: poll.history, brief, labels, styleDiff, styleDiffLoading,
    loading: poll.loading, connectionState: poll.connectionState, connectionError: poll.connectionError,
    initError: poll.initError, initMessage: poll.initMessage, mutatingAction, isMutating: mutatingAction !== null,
    isCopyingBrief, toast, showToast, retryConnection: handleRetryConnection, applyCommittedPlan,
    handleReplan, handleRescan, loadBrief, handleCopyBrief,
  };
}
