import { useCallback, useEffect, useRef, useState } from 'react';
import type { MutableRefObject } from 'react';
import { fetchHistory, fetchStatus } from '../api';
import type {
  ConnectionState,
  HistoryPoint,
  PlanApiResponse,
  StatusResponse,
} from '../types';
import {
  buildPlanDigest,
  fetchStatusAndPlan,
  fetchSteadyPlan,
  inspectUnavailableStatus,
  isServiceUnavailableError,
  type ToastMessage,
} from './advisorDigest';

const POLL_INTERVAL_MS = 3000;
const COLD_START_POLL_MS = 1500;

interface UseAdvisorPollingOptions {
  mutationInFlightRef: MutableRefObject<boolean>;
  onWeekChanged: () => void;
  showToast: (tone: ToastMessage['tone'], text: string) => void;
}

export function useAdvisorPolling({
  mutationInFlightRef,
  onWeekChanged,
  showToast,
}: UseAdvisorPollingOptions) {
  const [data, setData] = useState<PlanApiResponse | null>(null);
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [history, setHistory] = useState<HistoryPoint[]>([]);
  const [loading, setLoading] = useState(true);
  const [connectionState, setConnectionState] = useState<ConnectionState>('initializing');
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [initError, setInitError] = useState<string | null>(null);
  const [initMessage, setInitMessage] = useState<string | null>(null);

  const dataRef = useRef<PlanApiResponse | null>(null);
  const connectionStateRef = useRef<ConnectionState>('initializing');
  const lastDigestRef = useRef<string>('');
  const lastPlanIdRef = useRef<string>('');
  const lastDoneCountRef = useRef<number>(0);
  const lastWeekRef = useRef<number | null>(null);
  const wasOfflineRef = useRef<boolean>(false);

  const planSeqRef = useRef<number>(0);
  const historySeqRef = useRef<number>(0);
  const statusSeqRef = useRef<number>(0);
  const pollingInFlightRef = useRef<boolean>(false);

  const updateConnection = useCallback((next: ConnectionState) => {
    connectionStateRef.current = next;
    setConnectionState(next);
  }, []);

  const markOnline = useCallback(() => {
    updateConnection('online');
    setConnectionError(null);
    setInitError(null);
    setInitMessage(null);
    wasOfflineRef.current = false;
  }, [updateConnection]);

  const markOffline = useCallback(
    (msg: string) => {
      updateConnection('offline');
      setConnectionError(msg);
      setInitError(null);
      setInitMessage(null);
      wasOfflineRef.current = true;
    },
    [updateConnection],
  );

  const markInitError = useCallback(
    (msg: string) => {
      updateConnection('init_error');
      setConnectionError(null);
      setInitError(msg);
      setInitMessage(null);
      wasOfflineRef.current = false;
    },
    [updateConnection],
  );

  const applyPendingOutcome = useCallback(
    (outcome: {
      kind: 'initializing' | 'init_error';
      status: StatusResponse | null;
      message?: string | null;
      error?: string;
    }) => {
      if (outcome.status) {
        statusSeqRef.current += 1;
        setStatus(outcome.status);
      }
      updateConnection(outcome.kind);
      setConnectionError(null);
      setInitError(outcome.kind === 'init_error' ? (outcome.error ?? null) : null);
      setInitMessage(outcome.kind === 'initializing' ? (outcome.message ?? null) : null);
      wasOfflineRef.current = false;
    },
    [updateConnection],
  );

  const applyPlanResponse = useCallback(
    (next: PlanApiResponse, announceChecklistChange: boolean, forceApply = false) => {
      const digest = buildPlanDigest(next);
      if (!forceApply && digest === lastDigestRef.current) return false;

      const doneCount = next.plan.checklist.filter((c) => c.completed).length;
      const samePlan = lastPlanIdRef.current === next.plan.plan_id;
      if (announceChecklistChange && samePlan && doneCount > lastDoneCountRef.current) {
        showToast(
          'safe',
          `存档已同步：本周待办已完成 ${doneCount} / ${next.plan.checklist.length}`,
        );
      }

      lastDigestRef.current = digest;
      lastPlanIdRef.current = next.plan.plan_id;
      lastDoneCountRef.current = doneCount;
      lastWeekRef.current = next.week;
      dataRef.current = next;
      setData(next);
      return true;
    },
    [showToast],
  );

  const refreshHistory = useCallback(
    async (notifyOnError: boolean) => {
      const seq = ++historySeqRef.current;
      try {
        const hist = await fetchHistory();
        if (seq !== historySeqRef.current) return false;
        setHistory(hist);
        return true;
      } catch (err) {
        if (seq !== historySeqRef.current) return false;
        if (!isServiceUnavailableError(err)) {
          console.error('[dd1-advisor] 刷新历史趋势失败:', err);
          if (notifyOnError) {
            showToast('error', '刷新历周历史趋势失败，请稍后重试');
          }
        }
        return false;
      }
    },
    [showToast],
  );

  const refreshStatus = useCallback(async () => {
    const seq = ++statusSeqRef.current;
    try {
      const nextStatus = await fetchStatus();
      if (seq !== statusSeqRef.current) return null;
      setStatus(nextStatus);
      return nextStatus;
    } catch (err) {
      if (seq !== statusSeqRef.current) return null;
      console.error('[dd1-advisor] 刷新运行状态失败:', err);
      return null;
    }
  }, []);

  const handleServiceUnavailable = useCallback(
    async (fallbackDetail?: string) => {
      const outcome = await inspectUnavailableStatus(fallbackDetail);
      applyPendingOutcome(outcome);
    },
    [applyPendingOutcome],
  );

  const syncAll = useCallback(
    async (silent: boolean) => {
      const seq = ++planSeqRef.current;
      if (!silent) {
        updateConnection(dataRef.current ? 'syncing' : 'initializing');
      }

      const outcome = await fetchStatusAndPlan();
      if (seq !== planSeqRef.current) return false;

      if (outcome.kind === 'ready') {
        statusSeqRef.current += 1;
        setStatus(outcome.status);
        if (outcome.history) {
          historySeqRef.current += 1;
          setHistory(outcome.history);
        }
        const recovered = wasOfflineRef.current;
        applyPlanResponse(outcome.plan, silent);
        markOnline();
        if (recovered) showToast('safe', '已重新连接本地军师后端');
        setLoading(false);
        return true;
      }

      if (outcome.kind === 'offline') {
        markOffline(outcome.error);
      } else {
        applyPendingOutcome(outcome);
      }
      setLoading(false);
      return false;
    },
    [applyPendingOutcome, applyPlanResponse, markOffline, markOnline, showToast, updateConnection],
  );

  const pollPlan = useCallback(async () => {
    if (document.hidden || pollingInFlightRef.current || mutationInFlightRef.current) return;
    pollingInFlightRef.current = true;
    try {
      const needsStatusGate =
        !dataRef.current ||
        connectionStateRef.current === 'initializing' ||
        connectionStateRef.current === 'init_error';
      if (needsStatusGate) {
        await syncAll(true);
        return;
      }

      const seq = ++planSeqRef.current;
      const outcome = await fetchSteadyPlan();
      if (seq !== planSeqRef.current || mutationInFlightRef.current) return;

      if (outcome.kind !== 'ok') {
        if (outcome.kind === 'offline') markOffline(outcome.error);
        else applyPendingOutcome(outcome);
        return;
      }

      const prevWeek = lastWeekRef.current;
      const recovered = wasOfflineRef.current;
      const changed = applyPlanResponse(outcome.plan, true);
      const weekChanged = prevWeek !== null && prevWeek !== outcome.plan.week;

      markOnline();
      if (recovered) showToast('safe', '本地军师服务已恢复连接');
      if (weekChanged) {
        onWeekChanged();
        void refreshHistory(true);
        void refreshStatus();
      } else if (recovered) {
        void refreshHistory(false);
        void refreshStatus();
      } else if (changed) {
        void refreshStatus();
      }
    } finally {
      pollingInFlightRef.current = false;
    }
  }, [
    applyPendingOutcome,
    applyPlanResponse,
    markOffline,
    markOnline,
    mutationInFlightRef,
    onWeekChanged,
    refreshHistory,
    refreshStatus,
    showToast,
    syncAll,
  ]);

  useEffect(() => {
    void syncAll(false);
  }, [syncAll]);

  const pollIntervalMs =
    connectionState === 'initializing' ? COLD_START_POLL_MS : POLL_INTERVAL_MS;

  useEffect(() => {
    const id = window.setInterval(() => {
      void pollPlan();
    }, pollIntervalMs);
    const onVisible = () => {
      if (!document.hidden) void pollPlan();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      window.clearInterval(id);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [pollIntervalMs, pollPlan]);

  const nextPlanSeq = useCallback(() => ++planSeqRef.current, []);
  const isLatestPlanSeq = useCallback((seq: number) => seq === planSeqRef.current, []);
  const retryConnection = useCallback(() => {
    void syncAll(false);
  }, [syncAll]);

  return {
    data,
    status,
    history,
    loading,
    connectionState,
    connectionError,
    initError,
    initMessage,
    setStatus,
    updateConnection,
    markOnline,
    markOffline,
    markInitError,
    handleServiceUnavailable,
    applyPlanResponse,
    refreshHistory,
    refreshStatus,
    nextPlanSeq,
    isLatestPlanSeq,
    retryConnection,
  };
}
