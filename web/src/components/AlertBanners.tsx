import { useMemo, useState } from 'react';
import { townEventDisplay } from '../format';
import { AlertIcon, BellIcon, RefreshIcon } from './Icons';
import type { TownEventRef, UnknownFieldNote, WarningItem } from '../types';

interface AlertBannersProps {
  connectionError: string | null;
  initError?: string | null;
  onRetry: () => void;
  townEvent: TownEventRef | null;
  unknownFields: UnknownFieldNote[];
  warnings: WarningItem[];
  planStaleReason?: string | null;
  onReplan?: () => void;
  isMutating?: boolean;
}

export function AlertBanners({
  connectionError, initError, onRetry, townEvent, unknownFields, warnings, planStaleReason, onReplan, isMutating = false,
}: AlertBannersProps) {
  const [expanded, setExpanded] = useState(false);
  const [showTech, setShowTech] = useState(false);

  const { highList, normalList } = useMemo(() => {
    const high: WarningItem[] = [];
    const normal: WarningItem[] = [];
    for (const item of warnings ?? []) {
      if (!item || typeof item !== 'object') continue;
      if (item.code === 'UNKNOWN_SAVE_FIELD' && unknownFields.length > 0) continue;
      (item.severity === 'danger' ? high : normal).push(item);
    }
    return { highList: high, normalList: normal };
  }, [warnings, unknownFields.length]);

  const safeEvent = useMemo(() => townEventDisplay(townEvent), [townEvent]);
  const staleNotice = planStaleReason?.trim() ?? '';
  const hasUnknown = unknownFields.length > 0;
  const highCount = highList.length;
  const normalCount = normalList.length + (hasUnknown ? 1 : 0);
  const totalTips = highCount + normalCount;

  if (!connectionError && !initError && !safeEvent && !staleNotice && totalTips === 0) return null;
  const leadDanger = highList[0]?.message ?? '';

  const renderUnknownBlock = () => (
    <div className="alert-unknown-block">
      <div>• 检测到 {unknownFields.length} 项未识别存档字段（已安全保留，不影响推荐）。</div>
      <button type="button" className="btn-link" aria-expanded={showTech} onClick={() => setShowTech((v) => !v)}>
        {showTech ? '隐藏字段路径' : '查看字段路径'}
      </button>
      {showTech && (
        <div className="alert-tech-list mono">
          {unknownFields.map((f, i) => <div key={`${f.source_file}-${f.path}-${i}`}>[{f.source_file}] {f.path} — {f.detail}</div>)}
        </div>
      )}
    </div>
  );

  return (
    <div className="banner-stack">
      {(connectionError || initError) && (
        <div className="alert-strip is-danger" role="alert">
          <div className="alert-lead">
            <AlertIcon size={15} />
            <span><strong>{connectionError ? '后端断连：' : '初始化异常：'}</strong>{connectionError || initError}</span>
          </div>
          <button type="button" className="btn btn-compact" onClick={onRetry}>
            <RefreshIcon size={13} />
            <span>{connectionError ? '立即重连' : '重新检测'}</span>
          </button>
        </div>
      )}

      {staleNotice && (
        <div className="alert-strip" role="status">
          <div className="alert-lead">
            <AlertIcon size={15} />
            <span><strong>计划与存档有变动：</strong>{staleNotice}</span>
          </div>
          {onReplan && (
            <button type="button" className="btn btn-compact" disabled={isMutating} onClick={onReplan}>
              <RefreshIcon size={13} />
              <span>按现状刷新</span>
            </button>
          )}
        </div>
      )}

      {safeEvent && (
        <div className="town-event-banner" role="status">
          <div className="alert-lead">
            <BellIcon size={15} />
            <span><strong>本周事件：{safeEvent.label}</strong><span className="town-event-note">{safeEvent.note}</span></span>
          </div>
        </div>
      )}

      {highCount > 0 && (
        <div className="alert-strip is-danger" role="alert">
          <div className="alert-lead">
            <AlertIcon size={15} />
            <span>
              <span className="visually-hidden">高危风险与异常提醒（{highCount} 项）</span>
              <strong>高危：</strong>{leadDanger}
            </span>
          </div>
          {totalTips > 1 && (
            <button type="button" className="btn btn-ghost btn-micro" aria-expanded={expanded} onClick={() => setExpanded((v) => !v)}>
              {expanded ? '收起提醒' : `展开全部提醒 (${totalTips})`}
            </button>
          )}
          {expanded && (
            <div className="alert-details">
              {highList.slice(1).map((w, i) => <div key={`h-${w.code}-${i}`} className="alert-detail-row is-high">• {w.message}</div>)}
              {hasUnknown && renderUnknownBlock()}
              {normalList.map((w, i) => <div key={`n-${w.code}-${i}`}>• {w.message}</div>)}
            </div>
          )}
        </div>
      )}

      {highCount === 0 && normalCount > 0 && (
        <div>
          <button type="button" className="btn btn-ghost btn-micro" aria-expanded={expanded} onClick={() => setExpanded((v) => !v)}>
            <BellIcon size={13} />
            <span>{expanded ? '收起提醒' : `本周提醒 (${normalCount})`}</span>
          </button>
          {expanded && (
            <div className="alert-banner" role="status" style={{ marginBlockStart: '0.35rem' }}>
              <div className="alert-details" style={{ paddingInlineStart: 0 }}>
                {hasUnknown && renderUnknownBlock()}
                {normalList.map((w, i) => <div key={`n-${w.code}-${i}`}>• {w.message}</div>)}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
