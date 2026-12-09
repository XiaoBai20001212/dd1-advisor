import { profileSlotLabel } from '../format';
import { TorchIcon } from './Icons';

interface LoadingSkeletonProps {
  initializingMessage?: string | null;
  profileSlot?: string | null;
}

export function LoadingSkeleton({ initializingMessage, profileSlot }: LoadingSkeletonProps) {
  return (
    <div className="loading-shell" aria-label="正在加载庄园军师数据" aria-busy="true">
      {initializingMessage && (
        <section className="panel init-status-panel">
          <div className="init-status-head">
            <span className="estate-emblem" aria-hidden="true">
              <TorchIcon size={16} />
            </span>
            <div className="init-status-copy">
              <div className="init-status-title-row">
                <h2>正在扫描本地游戏与存档…</h2>
                {profileSlot && (
                  <span className="badge badge-accent">{profileSlotLabel(profileSlot)}</span>
                )}
              </div>
              <p>{initializingMessage}</p>
            </div>
          </div>
          <progress className="init-progress" aria-label="本地军师初始化进度" />
        </section>
      )}

      <div className="skeleton-grid">
        <div className="panel rail-panel">
          <div className="panel-body detail-stack">
            <div className="skeleton" style={{ blockSize: 34, inlineSize: '100%' }} />
            <div className="skeleton" style={{ blockSize: 78, inlineSize: '100%' }} />
            <div className="skeleton" style={{ blockSize: 44, inlineSize: '100%' }} />
            <div className="skeleton" style={{ blockSize: 44, inlineSize: '100%' }} />
            <div className="skeleton" style={{ blockSize: 44, inlineSize: '100%' }} />
            <div className="skeleton" style={{ blockSize: 44, inlineSize: '100%' }} />
          </div>
        </div>

        <div className="routes-column">
          <div className="route-cards">
            <div className="skeleton" style={{ blockSize: 112 }} />
            <div className="skeleton" style={{ blockSize: 112 }} />
            <div className="skeleton" style={{ blockSize: 112 }} />
          </div>
          <div className="detail-split-grid">
            <div className="panel">
              <div className="panel-body detail-stack">
                <div className="skeleton" style={{ blockSize: 22, inlineSize: '45%' }} />
                <div className="formation-grid">
                  <div className="skeleton" style={{ blockSize: 196 }} />
                  <div className="skeleton" style={{ blockSize: 196 }} />
                  <div className="skeleton" style={{ blockSize: 196 }} />
                  <div className="skeleton" style={{ blockSize: 196 }} />
                </div>
              </div>
            </div>
            <div className="panel">
              <div className="panel-body detail-stack">
                <div className="skeleton" style={{ blockSize: 22, inlineSize: '52%' }} />
                <div className="skeleton" style={{ blockSize: 148, inlineSize: '100%' }} />
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
