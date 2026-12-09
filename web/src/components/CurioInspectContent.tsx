import { useEffect, useMemo, useState } from 'react';
import { fetchInspect } from '../api';
import type { CurioDef, CurioInspectData, InspectResult } from '../types';
import { AlertIcon, RefreshIcon, SearchIcon } from './Icons';

interface GeneralState {
  status: 'idle' | 'loading' | 'ready' | 'error';
  items: CurioDef[];
  error: string | null;
}

const IDLE_GENERAL: GeneralState = { status: 'idle', items: [], error: null };

function barehandRiskBadge(risk: string): { label: string; cls: string } {
  const k = risk.toLowerCase();
  if (k === 'safe') return { label: '徒手安全', cls: 'badge-safe' };
  if (k === 'danger' || k === 'high') return { label: '徒手高危', cls: 'badge-danger' };
  if (k === 'mixed' || k === 'warn') return { label: '徒手赌运', cls: 'badge-warn' };
  return { label: '按需互动', cls: '' };
}

function filterCurios(items: CurioDef[], query: string): CurioDef[] {
  const q = query.trim().toLowerCase();
  if (!q) return items;
  return items.filter((c) =>
    [
      c.name_zh, c.display_name, c.barehand_summary, ...c.warnings,
      ...c.recommended_interactions.map((i) => `${i.item_name_zh} ${i.effect_summary}`),
    ].join(' ').toLowerCase().includes(q),
  );
}

function CurioErrorAlert({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="alert-banner is-danger" role="alert">
      <div className="alert-lead"><AlertIcon size={16} /><span>{message}</span></div>
      <button type="button" className="btn btn-compact" onClick={onRetry}>
        <RefreshIcon size={14} /><span>重试加载</span>
      </button>
    </div>
  );
}

function CurioCard({ curio }: { curio: CurioDef }) {
  const risk = barehandRiskBadge(curio.barehand_risk);
  const extraWarns = curio.warnings.filter((w) => w !== curio.barehand_summary);

  return (
    <li className="drawer-curio-card">
      <div className="building-row-top">
        <strong>{curio.name_zh || curio.display_name}</strong>
        <span className={`badge ${risk.cls}`}>{risk.label}</span>
      </div>
      <p className="score-detail">徒手：{curio.barehand_summary}</p>
      {curio.recommended_interactions.length > 0 && (
        <div className="drawer-curio-items">
          {curio.recommended_interactions.map((rec, idx) => (
            <div key={`${curio.id}-${rec.item_id}-${idx}`} className="curio-row">
              <span className="badge badge-accent">{rec.item_name_zh}</span>
              <span className="curio-desc">{rec.effect_summary}</span>
            </div>
          ))}
        </div>
      )}
      {extraWarns.length > 0 && (
        <div className="drawer-curio-warns">
          {extraWarns.map((warn, idx) => (
            <div key={idx} className="curio-row is-avoid">
              <AlertIcon size={13} /><span className="curio-desc">{warn}</span>
            </div>
          ))}
        </div>
      )}
    </li>
  );
}

export function CurioInspectContent({ dungeon }: { dungeon: string }) {
  const [scope, setScope] = useState<'regional' | 'general'>('regional');
  const [query, setQuery] = useState('');
  const [regional, setRegional] = useState<{
    loading: boolean; res: InspectResult<CurioInspectData> | null; error: string | null;
  }>({ loading: true, res: null, error: null });
  const [general, setGeneral] = useState<GeneralState>(IDLE_GENERAL);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    setScope('regional');
    setQuery('');
    setGeneral(IDLE_GENERAL);
  }, [dungeon]);

  useEffect(() => {
    const ctrl = new AbortController();
    setRegional({ loading: true, res: null, error: null });
    fetchInspect<CurioInspectData>('curio', dungeon, ctrl.signal)
      .then((res) => {
        if (ctrl.signal.aborted) return;
        setRegional({ loading: false, res, error: null });
        if (res.data.general_curios.length > 0) {
          setGeneral({ status: 'ready', items: res.data.general_curios, error: null });
        }
      })
      .catch((err) => {
        if (ctrl.signal.aborted) return;
        const msg = err instanceof Error ? err.message : '加载区域奇物速查失败，请检查后端连接';
        setRegional({ loading: false, res: null, error: msg });
      });
    return () => ctrl.abort();
  }, [dungeon, reloadKey]);

  useEffect(() => {
    if (scope !== 'general' || general.status !== 'idle') return;
    const ctrl = new AbortController();
    setGeneral({ status: 'loading', items: [], error: null });
    fetchInspect<CurioInspectData>('curio', 'all', ctrl.signal)
      .then((res) => {
        if (ctrl.signal.aborted) return;
        setGeneral({ status: 'ready', items: res.data.general_curios, error: null });
      })
      .catch((err) => {
        if (ctrl.signal.aborted) return;
        const msg = err instanceof Error ? err.message : '加载全区通用奇物失败，请检查后端连接';
        setGeneral({ status: 'error', items: [], error: msg });
      });
    return () => ctrl.abort();
  }, [scope, general.status]);

  const activeItems = useMemo(() => {
    const raw = scope === 'regional' ? (regional.res?.data.regional_curios ?? []) : general.items;
    return filterCurios(raw, query);
  }, [scope, regional.res, general.items, query]);

  if (regional.loading) {
    return (
      <div className="drawer-skeleton" aria-busy="true" aria-label="正在加载奇物速查">
        <div className="skeleton" style={{ blockSize: 40 }} />
        <div className="skeleton" style={{ blockSize: 96 }} />
        <div className="skeleton" style={{ blockSize: 96 }} />
      </div>
    );
  }
  if (regional.error || !regional.res) {
    return <CurioErrorAlert message={regional.error || '未能获取该区域的奇物表，请重试。'} onRetry={() => setReloadKey((k) => k + 1)} />;
  }

  return (
    <div className="drawer-stack">
      <div className="drawer-filter-bar">
        <div className="seg-group" role="group" aria-label="奇物范围切换">
          <button type="button" className="seg-btn num" aria-pressed={scope === 'regional'} onClick={() => setScope('regional')}>
            本图专属（{regional.res.data.regional_curios.length}）
          </button>
          <button type="button" className="seg-btn num" aria-pressed={scope === 'general'} onClick={() => setScope('general')}>
            全区通用{general.status === 'ready' ? `（${general.items.length}）` : ''}
          </button>
        </div>
        <label className="drawer-search-box">
          <SearchIcon size={14} />
          <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜奇物名或道具（如 圣水 / 钥匙）" aria-label="筛选奇物或道具" />
        </label>
      </div>

      {scope === 'general' && general.status === 'loading' ? (
        <div className="drawer-skeleton" aria-busy="true" aria-label="正在加载全区通用奇物">
          <div className="skeleton" style={{ blockSize: 84 }} />
          <div className="skeleton" style={{ blockSize: 84 }} />
        </div>
      ) : scope === 'general' && general.status === 'error' ? (
        <CurioErrorAlert message={`加载全区通用奇物失败：${general.error}`} onRetry={() => setGeneral(IDLE_GENERAL)} />
      ) : activeItems.length === 0 ? (
        <p className="score-detail">{query.trim() ? '未找到匹配的奇物条目，请换个关键词试试。' : '当前分组暂无奇物数据。'}</p>
      ) : (
        <ul className="drawer-curio-list">
          {activeItems.map((curio) => <CurioCard key={curio.id} curio={curio} />)}
        </ul>
      )}
    </div>
  );
}
