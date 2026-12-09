import type { DisplayLabels } from './types';
import { heirloomLabel, heirloomShortLabel } from './formatLabels';

export * from './formatLabels';

export function formatGold(value: number): string {
  const safe = Number.isFinite(value) ? value : 0;
  return `${Math.round(safe).toLocaleString('zh-CN')} 金`;
}

export function formatSignedGold(value: number): string {
  const safe = Number.isFinite(value) ? Math.round(value) : 0;
  const prefix = safe > 0 ? '+' : '';
  return `${prefix}${safe.toLocaleString('zh-CN')} 金`;
}

export function formatCompactGold(value: number): string {
  const safe = Number.isFinite(value) ? Math.round(value) : 0;
  const sign = safe > 0 ? '+' : safe < 0 ? '-' : '';
  const abs = Math.abs(safe);
  if (abs >= 1000) {
    const k = (abs / 1000).toFixed(abs >= 10_000 ? 0 : 1).replace(/\.0$/, '');
    return `${sign}${k}k`;
  }
  return `${sign}${abs}`;
}

export function formatNumber(value: number): string {
  const safe = Number.isFinite(value) ? value : 0;
  return safe.toLocaleString('zh-CN');
}

export function formatPercent(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  return `${Math.max(0, Math.min(100, Math.round(value)))}%`;
}

export function formatSignedPercent(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '0%';
  const rounded = Math.round(value);
  return `${rounded > 0 ? '+' : ''}${rounded}%`;
}

export function formatClock(iso: string): string {
  if (!iso) return '—';
  const match = iso.match(/T(\d{2}:\d{2}:\d{2})/);
  return match ? match[1] : iso;
}

export function profileSlotLabel(slot: string | null | undefined): string {
  if (!slot) return '默认存档槽';
  const m = slot.match(/^profile_(\d+)$/i);
  return m ? `存档槽 ${Number(m[1]) + 1}` : slot;
}

export function difficultyLabel(difficulty: number): string {
  if (difficulty <= 1) return '学徒';
  if (difficulty === 3) return '老兵';
  if (difficulty === 5) return '冠军';
  if (difficulty === 6) return '极暗';
  return `难度 ${difficulty}`;
}

export function lengthLabel(length: number): string {
  if (length === 1) return '短本';
  if (length === 2) return '中本';
  if (length === 3) return '长本';
  return '特长本';
}

export function formatHeirlooms(
  costs: Record<string, number>,
  labels?: DisplayLabels | null,
): string {
  return Object.entries(costs)
    .filter(([, count]) => count > 0)
    .map(([key, count]) => `${count} ${heirloomLabel(key, labels)}`)
    .join(' + ');
}

export function formatHeirloomsCompact(
  costs: Record<string, number>,
  labels?: DisplayLabels | null,
): string {
  return Object.entries(costs)
    .filter(([, count]) => count > 0)
    .map(([key, count]) => `${count}${heirloomShortLabel(key, labels)}`)
    .join(' ');
}
