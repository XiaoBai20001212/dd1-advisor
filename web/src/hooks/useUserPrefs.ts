import { useCallback, useEffect, useState } from 'react';
import type { ProvisionTier, RiskMode } from '../types';

export type ThemeMode = 'light' | 'dark';
export const THEME_STORAGE_KEY = 'dd1_advisor_theme';
const PREFS_STORAGE_KEY = 'dd1_advisor_prefs_v1';
const MAX_HISTORY_KEYS = 16;

interface StoredPrefs {
  preferredRiskMode?: RiskMode;
  routeRanks: Record<string, number>;
  routeQuestIndices: Record<string, number>;
  provisionTiers: Record<string, ProvisionTier>;
}
const EMPTY_PREFS: StoredPrefs = { routeRanks: {}, routeQuestIndices: {}, provisionTiers: {} };

const safeGet = (key: string): string | null => {
  if (typeof window === 'undefined') return null;
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
};

const safeSet = (key: string, value: string): void => {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Keep preferences working in-memory when storage is restricted.
  }
};

export const readStoredTheme = (): ThemeMode =>
  safeGet(THEME_STORAGE_KEY) === 'dark' ? 'dark' : 'light';

export function applyThemeToDom(theme: ThemeMode): void {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.theme = theme;
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) meta.setAttribute('content', theme);
}

function readStoredPrefs(): StoredPrefs {
  const raw = safeGet(PREFS_STORAGE_KEY);
  if (!raw) return EMPTY_PREFS;
  try {
    const p = JSON.parse(raw) as Partial<StoredPrefs>;
    const mode = p.preferredRiskMode;
    return {
      preferredRiskMode: mode === 'steady' || mode === 'balanced' || mode === 'bold' ? mode : undefined,
      routeRanks: p.routeRanks && typeof p.routeRanks === 'object' ? p.routeRanks : {},
      routeQuestIndices: p.routeQuestIndices && typeof p.routeQuestIndices === 'object' ? p.routeQuestIndices : {},
      provisionTiers: p.provisionTiers && typeof p.provisionTiers === 'object' ? p.provisionTiers : {},
    };
  } catch {
    return EMPTY_PREFS;
  }
}

const trimMap = <T,>(rec: Record<string, T>): Record<string, T> => {
  const entries = Object.entries(rec);
  return entries.length <= MAX_HISTORY_KEYS ? rec : Object.fromEntries(entries.slice(-MAX_HISTORY_KEYS));
};

export function useUserPrefs() {
  const [theme, setThemeState] = useState<ThemeMode>(readStoredTheme);
  const [prefs, setPrefs] = useState<StoredPrefs>(readStoredPrefs);

  useEffect(() => applyThemeToDom(theme), [theme]);

  useEffect(() => {
    if (typeof window === 'undefined') return undefined;
    const onStorage = (ev: StorageEvent) => {
      if (ev.key === THEME_STORAGE_KEY) setThemeState(ev.newValue === 'dark' ? 'dark' : 'light');
      else if (ev.key === PREFS_STORAGE_KEY) setPrefs(readStoredPrefs());
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  const setTheme = useCallback((next: ThemeMode) => {
    setThemeState(next);
    applyThemeToDom(next);
    safeSet(THEME_STORAGE_KEY, next);
  }, []);

  const toggleTheme = useCallback(() => setTheme(theme === 'dark' ? 'light' : 'dark'), [setTheme, theme]);

  const updatePrefs = useCallback((updater: (prev: StoredPrefs) => StoredPrefs | null) => {
    setPrefs((prev) => {
      const next = updater(prev);
      if (!next) return prev;
      safeSet(PREFS_STORAGE_KEY, JSON.stringify(next));
      return next;
    });
  }, []);

  const setPreferredRiskMode = useCallback(
    (mode: RiskMode) => updatePrefs((p) => (p.preferredRiskMode === mode ? null : { ...p, preferredRiskMode: mode })),
    [updatePrefs],
  );

  const getSelectedRouteRank = useCallback((profileKey: string, week: number): number | null => {
    const rank = prefs.routeRanks[`${profileKey || 'default'}::${week}`];
    return typeof rank === 'number' && rank >= 1 && rank <= 3 ? rank : null;
  }, [prefs.routeRanks]);

  const getSelectedRouteQuestIndex = useCallback((profileKey: string, week: number): number | null => {
    const qIdx = prefs.routeQuestIndices[`${profileKey || 'default'}::${week}`];
    return typeof qIdx === 'number' && Number.isInteger(qIdx) && qIdx >= 0 ? qIdx : null;
  }, [prefs.routeQuestIndices]);

  const setSelectedRouteRank = useCallback(
    (profileKey: string, week: number, rank: number, questIndex?: number | null) => {
      const key = `${profileKey || 'default'}::${week}`;
      const nextQuest = rank > 1 && typeof questIndex === 'number' && Number.isInteger(questIndex) ? questIndex : null;
      updatePrefs((p) => {
        const prevQuest = p.routeQuestIndices[key] ?? null;
        if (p.routeRanks[key] === rank && prevQuest === nextQuest) return null;
        const nextQuestMap = { ...p.routeQuestIndices };
        if (nextQuest === null) delete nextQuestMap[key];
        else nextQuestMap[key] = nextQuest;
        return {
          ...p,
          routeRanks: trimMap({ ...p.routeRanks, [key]: rank }),
          routeQuestIndices: trimMap(nextQuestMap),
        };
      });
    },
    [updatePrefs],
  );

  const getProvisionTierOverride = useCallback(
    (profileKey: string, week: number, routeKey: string | number): ProvisionTier | null => {
      const key = `${profileKey || 'default'}::${week}::${String(routeKey)}`;
      const tier = prefs.provisionTiers[key];
      return tier === 'steady' || tier === 'budget' ? tier : null;
    },
    [prefs.provisionTiers],
  );

  const setProvisionTierOverride = useCallback(
    (profileKey: string, week: number, routeKey: string | number, tier: ProvisionTier | null) => {
      const key = `${profileKey || 'default'}::${week}::${String(routeKey)}`;
      updatePrefs((p) => {
        const nextMap = { ...p.provisionTiers };
        if (tier === null) delete nextMap[key];
        else nextMap[key] = tier;
        return { ...p, provisionTiers: trimMap(nextMap) };
      });
    },
    [updatePrefs],
  );

  return {
    theme, setTheme, toggleTheme,
    preferredRiskMode: prefs.preferredRiskMode ?? null, setPreferredRiskMode,
    getSelectedRouteRank, getSelectedRouteQuestIndex, setSelectedRouteRank,
    getProvisionTierOverride, setProvisionTierOverride,
  };
}
