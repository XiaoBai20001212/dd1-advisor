import { useEffect, useId, useRef } from 'react';
import { dungeonLabel } from '../format';
import { CurioInspectContent } from './CurioInspectContent';
import { HeroInspectContent } from './HeroInspectContent';
import { BookIcon, CloseIcon, ShieldIcon } from './Icons';
import type { DisplayLabels, HeroViewMeta } from '../types';

export type InspectTarget =
  | { kind: 'hero'; guid: number }
  | { kind: 'curio'; dungeon: string; dungeonName: string };

interface InspectDrawerProps {
  target: InspectTarget | null;
  labels: DisplayLabels | null;
  heroMeta?: Record<string, HeroViewMeta>;
  onClose: () => void;
}

function isOutsideDialog(event: PointerEvent, dialog: HTMLDialogElement): boolean {
  const r = dialog.getBoundingClientRect();
  return (
    event.clientX < r.left ||
    event.clientX > r.right ||
    event.clientY < r.top ||
    event.clientY > r.bottom
  );
}

export function InspectDrawer({ target, labels, heroMeta, onClose }: InspectDrawerProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const titleId = useId();

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (target) {
      if (!dialog.open) dialog.showModal();
    } else if (dialog.open) {
      dialog.close();
    }
  }, [target]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    const handleClose = () => {
      dialog.returnValue = '';
      onClose();
    };
    dialog.addEventListener('close', handleClose);

    // Fallback light-dismiss when native `closedby="any"` is unavailable.
    let cleanupFallback: (() => void) | undefined;
    if (!('closedBy' in HTMLDialogElement.prototype)) {
      let pressedOutside = false;
      const onPointerDown = (e: PointerEvent) => {
        pressedOutside = isOutsideDialog(e, dialog);
      };
      const onPointerUp = (e: PointerEvent) => {
        if (pressedOutside && isOutsideDialog(e, dialog)) dialog.close();
        pressedOutside = false;
      };
      dialog.addEventListener('pointerdown', onPointerDown);
      dialog.addEventListener('pointerup', onPointerUp);
      cleanupFallback = () => {
        dialog.removeEventListener('pointerdown', onPointerDown);
        dialog.removeEventListener('pointerup', onPointerUp);
      };
    }

    return () => {
      dialog.removeEventListener('close', handleClose);
      cleanupFallback?.();
    };
  }, [onClose]);

  const titleText =
    target?.kind === 'hero'
      ? `英雄详情 #${target.guid}`
      : target?.kind === 'curio'
        ? `${target.dungeonName || dungeonLabel(target.dungeon, labels)} · 完整奇物速查`
        : '详情查看';

  return (
    <dialog
      ref={dialogRef}
      className="inspect-drawer"
      aria-labelledby={titleId}
      {...({ closedby: 'any' } as Record<string, string>)}
    >
      {target && (
        <div className="drawer-shell">
          <header className="drawer-header">
            <h2 id={titleId} className="drawer-title">
              {target.kind === 'hero' ? <ShieldIcon size={17} /> : <BookIcon size={17} />}
              <span>{titleText}</span>
            </h2>
            <button
              type="button"
              className="btn btn-ghost btn-compact"
              autoFocus
              aria-label="关闭详情抽屉"
              onClick={() => dialogRef.current?.close()}
            >
              <CloseIcon size={15} />
              <span>关闭</span>
            </button>
          </header>

          <div className="drawer-body">
            {target.kind === 'hero' ? (
              <HeroInspectContent
                guid={target.guid}
                labels={labels}
                meta={heroMeta?.[String(target.guid)]}
              />
            ) : (
              <CurioInspectContent dungeon={target.dungeon} />
            )}
          </div>
        </div>
      )}
    </dialog>
  );
}
