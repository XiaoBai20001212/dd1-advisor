import type {
  BriefApiResponse,
  CommitPlanRequest,
  DisplayLabels,
  HistoryPoint,
  InspectResult,
  PlanApiResponse,
  RescanApiResponse,
  RiskMode,
  SimulateRequest,
  SimulateResponse,
  StatusResponse,
  StyleDiffResponse,
} from './types';

const GET_TIMEOUT_MS = 10_000;
const MUTATION_TIMEOUT_MS = 45_000;
const SIMULATE_TIMEOUT_MS = 30_000;

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

export function isAbortError(err: unknown): boolean {
  return err instanceof DOMException
    ? err.name === 'AbortError'
    : err instanceof Error && err.name === 'AbortError';
}

export function isConflictError(err: unknown): err is ApiError {
  return err instanceof ApiError && err.status === 409;
}

interface RequestOptions {
  init?: RequestInit;
  timeoutMs?: number;
}

async function requestJson<T>(url: string, options: RequestOptions = {}): Promise<T> {
  const { init, timeoutMs = GET_TIMEOUT_MS } = options;
  const controller = new AbortController();
  let timedOut = false;

  const externalSignal = init?.signal;
  const onExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) controller.abort();
    else externalSignal.addEventListener('abort', onExternalAbort, { once: true });
  }

  const timer = globalThis.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  try {
    const resp = await fetch(url, {
      ...init,
      signal: controller.signal,
      headers: { Accept: 'application/json', ...(init?.headers ?? {}) },
    });

    if (!resp.ok) {
      let msg = `请求失败 (${resp.status})`;
      try {
        const errBody = (await resp.json()) as { error?: string };
        if (errBody.error) msg = errBody.error;
      } catch {
        // Fall back to HTTP status text when response body is not JSON.
      }
      throw new ApiError(resp.status, msg);
    }

    return (await resp.json()) as T;
  } catch (err) {
    if (timedOut) {
      throw new Error(`请求超时（超过 ${Math.round(timeoutMs / 1000)} 秒），请检查本地军师服务状态`);
    }
    throw err;
  } finally {
    globalThis.clearTimeout(timer);
    if (externalSignal) externalSignal.removeEventListener('abort', onExternalAbort);
  }
}

function getJson<T>(url: string, signal?: AbortSignal, timeoutMs = GET_TIMEOUT_MS): Promise<T> {
  return requestJson<T>(url, { init: signal ? { signal } : undefined, timeoutMs });
}

function postJson<T>(url: string, payload: unknown, timeoutMs: number, signal?: AbortSignal): Promise<T> {
  return requestJson<T>(url, {
    init: {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      ...(signal ? { signal } : {}),
    },
    timeoutMs,
  });
}

export const fetchStatus = (signal?: AbortSignal) => getJson<StatusResponse>('/api/status', signal);
export const fetchPlan = (signal?: AbortSignal) => getJson<PlanApiResponse>('/api/plan', signal);
export const fetchHistory = (signal?: AbortSignal) => getJson<HistoryPoint[]>('/api/history', signal);
export const fetchBrief = (signal?: AbortSignal) => getJson<BriefApiResponse>('/api/brief', signal);
export const fetchStyleDiff = (signal?: AbortSignal) =>
  getJson<StyleDiffResponse>('/api/plan/style-diff', signal, SIMULATE_TIMEOUT_MS);

export interface FetchLabelsOptions {
  gameFingerprint?: string;
  bypassCache?: boolean;
  signal?: AbortSignal;
}

export function fetchLabels(options: FetchLabelsOptions = {}): Promise<DisplayLabels> {
  const fp = options.gameFingerprint?.trim() ?? '';
  const url = fp ? `/api/labels?fp=${encodeURIComponent(fp)}` : '/api/labels';
  const init: RequestInit = {};
  if (options.signal) init.signal = options.signal;
  if (options.bypassCache) init.cache = 'no-cache';
  return requestJson<DisplayLabels>(url, {
    init: Object.keys(init).length > 0 ? init : undefined,
    timeoutMs: GET_TIMEOUT_MS,
  });
}

export function fetchInspect<T = unknown>(
  kind: string,
  id?: string | number,
  signal?: AbortSignal,
): Promise<InspectResult<T>> {
  const encodedKind = encodeURIComponent(kind);
  const hasId = id !== undefined && String(id).trim() !== '';
  const url = hasId
    ? `/api/inspect/${encodedKind}/${encodeURIComponent(String(id))}`
    : `/api/inspect/${encodedKind}`;
  return getJson<InspectResult<T>>(url, signal);
}

export function postReplan(riskMode?: RiskMode): Promise<PlanApiResponse> {
  return postJson<PlanApiResponse>('/api/replan', riskMode ? { risk_mode: riskMode } : {}, MUTATION_TIMEOUT_MS);
}

export function postRescan(): Promise<RescanApiResponse> {
  return requestJson<RescanApiResponse>('/api/rescan', {
    init: { method: 'POST' },
    timeoutMs: MUTATION_TIMEOUT_MS,
  });
}

export function simulatePlan(req: SimulateRequest, signal?: AbortSignal): Promise<SimulateResponse> {
  return postJson<SimulateResponse>('/api/simulate', req, SIMULATE_TIMEOUT_MS, signal);
}

export function commitPlan(req: CommitPlanRequest): Promise<PlanApiResponse> {
  return postJson<PlanApiResponse>('/api/plan/commit', req, MUTATION_TIMEOUT_MS);
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Continue to textarea fallback below.
    }
  }
  const el = document.createElement('textarea');
  el.value = text;
  el.setAttribute('readonly', '');
  el.style.position = 'fixed';
  el.style.opacity = '0';
  document.body.appendChild(el);
  el.select();
  const ok = document.execCommand('copy');
  document.body.removeChild(el);
  return ok;
}
