import { ApiError, fetchHistory, fetchPlan, fetchStatus } from '../api';
import type { HistoryPoint, PlanApiResponse, StatusResponse } from '../types';

export interface ToastMessage {
  id: number;
  tone: 'info' | 'safe' | 'error';
  text: string;
}

export type SyncOutcome =
  | { kind: 'ready'; status: StatusResponse; plan: PlanApiResponse; history: HistoryPoint[] | null }
  | { kind: 'initializing'; status: StatusResponse | null; message: string | null }
  | { kind: 'init_error'; status: StatusResponse; error: string }
  | { kind: 'offline'; error: string };

export type SteadyPollOutcome =
  | { kind: 'ok'; plan: PlanApiResponse }
  | { kind: 'initializing'; status: StatusResponse | null; message: string | null }
  | { kind: 'init_error'; status: StatusResponse; error: string }
  | { kind: 'offline'; error: string };

export function isServiceUnavailableError(err: unknown): err is ApiError {
  return err instanceof ApiError && err.status === 503;
}

export function isStatusReady(status: StatusResponse): boolean {
  return status.ready !== false;
}

export function extractErrorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message.trim() ? err.message : fallback;
}

export function resolvePendingOutcome(
  status: StatusResponse,
  fallbackDetail?: string,
): Extract<SyncOutcome, { kind: 'initializing' | 'init_error' }> {
  const initErr = status.init_error?.trim() ?? '';
  if (initErr) return { kind: 'init_error', status, error: initErr };
  return { kind: 'initializing', status, message: fallbackDetail ?? null };
}

export async function inspectUnavailableStatus(
  fallbackDetail?: string,
): Promise<Extract<SyncOutcome, { kind: 'initializing' | 'init_error' }>> {
  try {
    const latestStatus = await fetchStatus();
    if (!isStatusReady(latestStatus)) return resolvePendingOutcome(latestStatus, fallbackDetail);
    return { kind: 'initializing', status: latestStatus, message: fallbackDetail ?? null };
  } catch {
    return { kind: 'initializing', status: null, message: fallbackDetail ?? '正在扫描本地游戏与存档…' };
  }
}

export async function fetchStatusAndPlan(): Promise<SyncOutcome> {
  let latestStatus: StatusResponse;
  try {
    latestStatus = await fetchStatus();
  } catch (err) {
    return { kind: 'offline', error: extractErrorMessage(err, '网络请求失败') };
  }
  if (!isStatusReady(latestStatus)) return resolvePendingOutcome(latestStatus);

  const historyPromise = fetchHistory().catch(() => null);
  try {
    const plan = await fetchPlan();
    return { kind: 'ready', status: latestStatus, plan, history: await historyPromise };
  } catch (err) {
    if (isServiceUnavailableError(err)) return inspectUnavailableStatus(err.message);
    return { kind: 'offline', error: extractErrorMessage(err, '网络请求失败') };
  }
}

export async function fetchSteadyPlan(): Promise<SteadyPollOutcome> {
  try {
    return { kind: 'ok', plan: await fetchPlan() };
  } catch (err) {
    if (isServiceUnavailableError(err)) return inspectUnavailableStatus(err.message);
    return { kind: 'offline', error: extractErrorMessage(err, '连接中断') };
  }
}

/** Deterministic fingerprint to skip redundant React renders during polling. */
export function buildPlanDigest(data: PlanApiResponse): string {
  const checks = data.plan.checklist.map((c) => `${c.id}:${c.completed ? 1 : 0}`).join(',');
  const w = data.snapshot.wallet;
  const dungeons = Object.entries(data.snapshot.dungeon_levels)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([k, v]) => `${k}:${v}`)
    .join(',');
  const warnings = (data.warnings ?? [])
    .map((item) =>
      item && typeof item === 'object'
        ? `${item.severity ?? ''}:${item.code ?? ''}:${item.message ?? ''}`
        : String(item ?? ''),
    )
    .join('\x1f');
  const constraints = data.active_constraints ? JSON.stringify(data.active_constraints) : '';
  const unknowns = data.snapshot.unknown_fields
    .map((u) => `${u.source_file}:${u.path}:${u.detail}`)
    .join('\x1f');

  return [
    data.schema_version, data.week, data.risk_mode, data.save_fingerprint,
    data.plan.plan_id, data.locked_at, data.snapshot.in_raid ? 1 : 0,
    data.snapshot.town_event?.id ?? '', data.plan_stale_reason ?? '',
    data.plan.budget_summary.fiscal_stage ?? '', constraints, dungeons,
    w.gold, w.bust, w.portrait, w.deed, w.crest,
    data.snapshot_summary.roster_count, data.snapshot_summary.avg_stress,
    warnings, unknowns, checks,
  ].join('|');
}
