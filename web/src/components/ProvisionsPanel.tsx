import { AlertIcon, BagIcon, BookIcon, CheckIcon, ShieldIcon, SkullIcon } from './Icons';
import { formatGold, formatNumber, normalizeProvisionTier, provisionTierLabel } from '../format';
import type { CurioCheatsheet, ProvisionPlanSet, ProvisionTier, RecommendedProvisionTier } from '../types';

interface ProvisionsPanelProps {
  dungeon: string;
  dungeonName: string;
  routeRank: number;
  isLockedEmbarkRoute: boolean;
  provisions: ProvisionPlanSet;
  tier: ProvisionTier;
  recommendedTier?: RecommendedProvisionTier;
  onChangeTier: (tier: ProvisionTier) => void;
  checklistProvisionGold: number | null;
  onInspectCurios: (dungeon: string, dungeonName: string) => void;
}

export function ProvisionsPanel({
  dungeon, dungeonName, routeRank, isLockedEmbarkRoute, provisions, tier, recommendedTier,
  onChangeTier, checklistProvisionGold, onInspectCurios,
}: ProvisionsPanelProps) {
  const activePlan = tier === 'steady' ? provisions.steady_plan : provisions.budget_plan;
  const recNorm = normalizeProvisionTier(recommendedTier);
  const saving = provisions.steady_plan.total_cost - provisions.budget_plan.total_cost;
  const budgetDiff = isLockedEmbarkRoute && checklistProvisionGold !== null
    ? activePlan.total_cost - checklistProvisionGold
    : null;
  const curioCount =
    provisions.curio_cheatsheet.must_use_item.length +
    provisions.curio_cheatsheet.safe_barehand.length +
    provisions.curio_cheatsheet.avoid.length;

  return (
    <section className="panel">
      <div className="panel-header">
        <h3 className="panel-title">
          <BagIcon size={16} />
          <span>商店补给</span>
        </h3>

        <div className="seg-group" role="group" aria-label="补给档位">
          <button
            type="button"
            className="seg-btn num"
            aria-pressed={tier === 'steady'}
            onClick={() => onChangeTier('steady')}
            title={recNorm === 'steady' ? '求解器默认推荐「带足」档' : '带足补给，容错更高'}
          >
            带足 · {formatNumber(provisions.steady_plan.total_cost)}
          </button>
          <button
            type="button"
            className="seg-btn num"
            aria-pressed={tier === 'budget'}
            onClick={() => onChangeTier('budget')}
            title={recNorm === 'budget' ? '求解器默认推荐「省钱」档' : '精打细算省钱档'}
          >
            省钱 · {formatNumber(provisions.budget_plan.total_cost)}
          </button>
        </div>
      </div>

      <div className="panel-body">
        {provisions.free_from_heroes.length > 0 && (
          <div className="free-strip">
            <CheckIcon size={14} />
            <strong>自带免买：</strong>
            {provisions.free_from_heroes.map((free, idx) => (
              <span key={`${free.item_id}-${idx}`} className="badge badge-safe num">
                {free.name_zh} ×{free.qty}
              </span>
            ))}
          </div>
        )}

        {activePlan.items.length === 0 ? (
          <p className="score-detail">当前档位无额外补给采购项。</p>
        ) : (
          <div className="provision-chip-grid">
            {activePlan.items.map((item, idx) => (
              <div
                key={`${item.item_id}-${idx}`}
                className="provision-chip"
                title={`${item.name_zh}（${formatGold(item.qty * item.unit_price)}）：${item.reason}`}
              >
                <span>{item.name_zh}</span>
                <strong className="num">×{item.qty}</strong>
              </div>
            ))}
          </div>
        )}

        <div className="supply-total num">
          <span>
            「{provisionTierLabel(tier)}」总花销
            {recNorm === tier && <span className="badge badge-safe" style={{ marginInlineStart: '0.4rem' }}>推荐</span>}
            {tier === 'budget' && saving > 0 && (
              <span className="score-detail" style={{ marginInlineStart: '0.35rem' }}>省 {formatGold(saving)}</span>
            )}
          </span>
          <span className="asset-gold">{formatGold(activePlan.total_cost)}</span>
        </div>

        {budgetDiff !== null && budgetDiff !== 0 ? (
          <p className="supply-sync-hint num">
            {budgetDiff < 0
              ? `比左栏待办预算省 ${formatGold(Math.abs(budgetDiff))}（左栏已同步估算结余）。`
              : `比左栏待办预算多 ${formatGold(budgetDiff)}（左栏已同步估算结余）。`}
          </p>
        ) : !isLockedEmbarkRoute ? (
          <p className="supply-sync-hint">当前查看备选路线 #{routeRank} 的补给方案。</p>
        ) : null}

        <details className="fold-panel fold-details">
          <summary>
            展开 {dungeonName} 奇物红黑榜 ({curioCount}) 与补给理由
          </summary>

          <div className="fold-panel-body">
            <div>
              <button
                type="button"
                className="btn btn-ghost btn-compact"
                onClick={() => onInspectCurios(dungeon, dungeonName)}
              >
                <BookIcon size={14} />
                <span>查看本图完整奇物速查</span>
              </button>
            </div>

            <CurioCompactGroups cheatsheet={provisions.curio_cheatsheet} />

            {activePlan.items.length > 0 && (
              <table className="supply-table">
                <thead>
                  <tr>
                    <th scope="col">补给品</th>
                    <th scope="col" className="col-num">数量</th>
                    <th scope="col" className="col-num">小计</th>
                    <th scope="col">配置理由</th>
                  </tr>
                </thead>
                <tbody>
                  {activePlan.items.map((item, idx) => (
                    <tr key={`t-${item.item_id}-${idx}`}>
                      <td><strong>{item.name_zh}</strong></td>
                      <td className="col-num num">×{item.qty}</td>
                      <td className="col-num num">{formatGold(item.qty * item.unit_price)}</td>
                      <td className="score-detail">{item.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </details>
      </div>
    </section>
  );
}

function CurioCompactGroups({ cheatsheet }: { cheatsheet: CurioCheatsheet }) {
  return (
    <div className="curio-groups">
      {cheatsheet.must_use_item.length > 0 && (
        <div>
          <h4 className="curio-group-title is-accent"><CheckIcon size={13} /><span>必用道具</span></h4>
          <ul className="curio-rows">
            {cheatsheet.must_use_item.map((tip, idx) => (
              <li key={`i-${tip.curio_zh}-${idx}`} className="curio-row">
                <span className="curio-name">{tip.curio_zh}</span>
                <span className="badge badge-accent">{tip.item_zh}</span>
                <span className="curio-desc">{tip.effect}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {cheatsheet.safe_barehand.length > 0 && (
        <div>
          <h4 className="curio-group-title is-safe"><ShieldIcon size={13} /><span>徒手安全</span></h4>
          <ul className="curio-rows">
            {cheatsheet.safe_barehand.map((tip, idx) => (
              <li key={`s-${tip.curio_zh}-${idx}`} className="curio-row is-safe">
                <span className="curio-name">{tip.curio_zh}</span>
                <span className="curio-desc">{tip.effect}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {cheatsheet.avoid.length > 0 && (
        <div>
          <h4 className="curio-group-title is-danger"><SkullIcon size={13} /><span>千万别碰</span></h4>
          <ul className="curio-rows">
            {cheatsheet.avoid.map((tip, idx) => (
              <li key={`a-${tip.curio_zh}-${idx}`} className="curio-row is-avoid">
                <AlertIcon size={13} />
                <span className="curio-name">{tip.curio_zh}</span>
                <span className="curio-desc">{tip.warning}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
