import { useMemo } from 'react';
import { BagIcon, CastleIcon, LockIcon, MapIcon } from './Icons';
import {
  buildingLabel, dungeonLabel, formatGold, formatHeirlooms, rarityLabel, upgradeTreeLabel,
} from '../format';
import type {
  BuildingPriorityAdvice, BuildingSnapshot, DisplayLabels, NomadTrinket,
  NomadTrinketAdvice, PlanApiResponse, ScenarioConstraints,
} from '../types';

const REGION_ORDER = ['crypts', 'weald', 'warrens', 'cove', 'darkestdungeon', 'darkest_dungeon', 'courtyard', 'farmstead'];
const CORE_REGIONS = new Set(['crypts', 'warrens', 'weald', 'cove']);
const DARKEST_IDS = new Set(['darkestdungeon', 'darkest_dungeon']);

function describeRegionProgress(regionId: string, level: number) {
  const id = regionId.toLowerCase();
  const isCore = CORE_REGIONS.has(id);
  const isDarkest = DARKEST_IDS.has(id);
  const maxLevel = Math.max(isDarkest ? 4 : 7, level);
  const pct = Math.min(100, Math.max(0, (level / maxLevel) * 100));
  if (isCore) {
    const tier = level >= 5 ? '冠军首领档' : level >= 3 ? '老兵首领档' : '学徒探索期';
    return { groupTag: '核心 4 区', badgeCls: 'badge-accent', badgeText: `Lv.${level}`, maxLevel, pct, isComplete: level >= 7, detail: `${tier}（${level}/${maxLevel} 级）` };
  }
  if (isDarkest) {
    return {
      groupTag: '极暗终局', badgeCls: 'badge-brass', badgeText: level > 0 ? `Lv.${level}` : '终局挑战',
      maxLevel, pct, isComplete: level >= 4,
      detail: level > 0 ? `极暗推进中（Lv.${level}）` : '终局副本（需 Lv.5-6 满配梯队）',
    };
  }
  return {
    groupTag: 'DLC / 扩展区', badgeCls: '', badgeText: `Lv.${level}`, maxLevel, pct, isComplete: false,
    detail: level > 0 ? `扩展区域进度 Lv.${level}` : '扩展区域（暂未推进）',
  };
}

function resolveBuildingTitle(b: BuildingSnapshot, labels?: DisplayLabels | null): string {
  const fromLabels = labels ? buildingLabel(b.id, labels) : '';
  return fromLabels && fromLabels !== b.id ? fromLabels : b.name_zh || buildingLabel(b.id, labels);
}

function regionRank(id: string): number {
  const idx = REGION_ORDER.indexOf(id.toLowerCase());
  return idx === -1 ? 999 : idx;
}

export function DungeonLevelsPanel({
  dungeonLevels, totalQuestsFinished, labels,
}: { dungeonLevels: Record<string, number>; totalQuestsFinished: number; labels?: DisplayLabels | null }) {
  const entries = useMemo(
    () => Object.entries(dungeonLevels).sort(([a], [b]) => regionRank(a) - regionRank(b) || a.localeCompare(b)),
    [dungeonLevels],
  );
  if (entries.length === 0) return null;

  return (
    <section className="panel">
      <div className="panel-header">
        <h2 className="panel-title"><MapIcon size={16} /><span>各区域探索进度</span></h2>
        <span className="badge num">累计完成任务 {totalQuestsFinished} 局</span>
      </div>
      <div className="panel-body">
        <div className="dungeon-levels-grid">
          {entries.map(([regionId, level]) => {
            const info = describeRegionProgress(regionId, level);
            const regionName = dungeonLabel(regionId, labels);
            return (
              <div key={regionId} className="dungeon-level-card">
                <div className="score-item-head">
                  <strong>{regionName}</strong>
                  <span className={`badge num ${info.badgeCls}`}>{info.badgeText}</span>
                </div>
                <div className="bar-track" role="progressbar" aria-label={`${regionName}探索进度`} aria-valuenow={level} aria-valuemin={0} aria-valuemax={info.maxLevel}>
                  <div className={`bar-fill ${info.isComplete ? 'is-safe' : ''}`} style={{ inlineSize: `${info.pct}%` }} />
                </div>
                <div className="score-detail">{info.groupTag} · {info.detail}</div>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}

export function BuildingsStatusPanel({
  buildings, labels,
}: { buildings: BuildingSnapshot[]; labels?: DisplayLabels | null }) {
  const unlockedCount = buildings.filter((b) => b.unlocked).length;
  return (
    <section className="panel">
      <div className="panel-header">
        <h2 className="panel-title"><CastleIcon size={16} /><span>城镇建筑解锁状态</span></h2>
        <span className="badge num">已解锁 {unlockedCount} / {buildings.length}</span>
      </div>
      <div className="panel-body">
        <ul className="building-list">
          {buildings.map((b) => (
            <li key={b.id} className={`building-row ${b.unlocked ? '' : 'is-locked'}`}>
              <div className="building-row-top">
                <strong>{resolveBuildingTitle(b, labels)}</strong>
                <span className={`badge ${b.unlocked ? 'badge-safe' : ''}`}>
                  {!b.unlocked && <LockIcon size={11} />}
                  <span>{b.unlocked ? '已解锁' : '未解锁'}</span>
                </span>
              </div>
              {b.unlocked ? (
                <div className="building-meta num">
                  {Object.keys(b.upgrades).length > 0 ? Object.entries(b.upgrades).map(([tree, lv]) => (
                    <span key={tree} className="badge">{upgradeTreeLabel(tree, b.id, labels)} Lv.{lv}</span>
                  )) : <span>暂无升级分支数据</span>}
                </div>
              ) : <p className="score-detail">{b.unlock_hint || '随任务推进自动解锁'}</p>}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

export function UpgradePriorityPanel({
  priorities, labels,
}: { priorities: BuildingPriorityAdvice[]; labels?: DisplayLabels | null }) {
  return (
    <section className="panel">
      <div className="panel-header">
        <h2 className="panel-title"><CastleIcon size={16} /><span>传家宝升级优先级</span></h2>
        <span className="badge">已解锁建筑按性价比排序</span>
      </div>
      <div className="panel-body">
        {priorities.length === 0 ? <p className="score-detail">当前已解锁建筑暂无可继续升级项。</p> : (
          <ol className="building-list">
            {priorities.map((item, idx) => (
              <li key={`${item.building_id}-${item.tree}`} className="building-row">
                <div className="building-row-top">
                  <strong>#{idx + 1} {item.name_zh}</strong>
                  <div className="check-meta">
                    <span className="badge num">{formatHeirlooms(item.cost_heirlooms, labels) || '无传家宝消耗'}</span>
                    <span className={`badge ${item.affordable_now ? 'badge-safe' : 'badge-warn'}`}>
                      {item.affordable_now ? '当前可升' : '传家宝不足'}
                    </span>
                  </div>
                </div>
                {item.reason && (
                  <details className="fold-details"><summary>升级依据</summary><p className="score-detail">{item.reason}</p></details>
                )}
              </li>
            ))}
          </ol>
        )}
      </div>
    </section>
  );
}

const NOMAD_BADGES: Record<string, { text: string; cls: string }> = {
  buy: { text: '建议入手', cls: 'badge-safe' },
  skip_budget_focus: { text: '预算优先他项', cls: 'badge-warn' },
  skip_low_roi: { text: '性价比偏低', cls: '' },
};

function NomadRow({
  trinket, adv, labels, isPinned, isBanned, inRaid, onTogglePinAction, onToggleBanAction,
}: {
  trinket: NomadTrinket; adv?: NomadTrinketAdvice; labels?: DisplayLabels | null;
  isPinned: boolean; isBanned: boolean; inRaid: boolean;
  onTogglePinAction?: (actionId: string) => void;
  onToggleBanAction?: (actionId: string) => void;
}) {
  const actionId = adv?.action_id || `nomad_trinket:${trinket.id}`;
  const badge = adv?.decision ? NOMAD_BADGES[adv.decision] : undefined;
  const showPin = Boolean(onTogglePinAction) && (adv?.decision === 'skip_budget_focus' || isPinned);
  const showBan = Boolean(onToggleBanAction) && (adv?.decision === 'buy' || isBanned);

  return (
    <li className="nomad-row">
      <div className="nomad-row-top">
        <div className="check-meta num">
          <strong>{trinket.name_zh}</strong>
          <span className="badge">{rarityLabel(trinket.rarity, labels)}</span>
          <span className="badge">{formatGold(trinket.price)}</span>
          {badge && <span className={`badge ${badge.cls}`}>{badge.text}</span>}
        </div>
        {(showPin || showBan) && (
          <div className="nomad-actions">
            {showPin && onTogglePinAction && (
              <button
                type="button"
                className={`btn btn-micro ${isPinned ? 'btn-accent' : ''}`}
                aria-pressed={isPinned}
                disabled={inRaid}
                title={inRaid ? '地牢探索中暂不可调整城镇试算' : undefined}
                onClick={() => onTogglePinAction(actionId)}
              >
                {isPinned ? '已试买' : '试买'}
              </button>
            )}
            {showBan && onToggleBanAction && (
              <button
                type="button"
                className={`btn btn-micro ${isBanned ? 'btn-accent' : ''}`}
                aria-pressed={isBanned}
                disabled={inRaid}
                title={inRaid ? '地牢探索中暂不可调整城镇试算' : undefined}
                onClick={() => onToggleBanAction(actionId)}
              >
                {isBanned ? '已不买' : '不买'}
              </button>
            )}
          </div>
        )}
      </div>
      {adv?.plain_reason_zh && (
        <details className="fold-details"><summary>军师判断</summary><p className="score-detail">{adv.plain_reason_zh}</p></details>
      )}
    </li>
  );
}

export function TrinketsOverview({
  storage, nomad, nomadAdvice, labels, constraints, inRaid = false, onTogglePinAction, onToggleBanAction,
}: {
  storage: PlanApiResponse['snapshot']['trinket_storage'];
  nomad: PlanApiResponse['snapshot']['nomad_wagon_trinkets'];
  nomadAdvice?: NomadTrinketAdvice[]; labels?: DisplayLabels | null;
  constraints?: ScenarioConstraints;
  inRaid?: boolean;
  onTogglePinAction?: (actionId: string) => void;
  onToggleBanAction?: (actionId: string) => void;
}) {
  const adviceMap = useMemo(() => new Map((nomadAdvice ?? []).map((i) => [i.trinket_id, i])), [nomadAdvice]);
  const pinnedSet = useMemo(() => new Set(constraints?.pin_actions ?? []), [constraints?.pin_actions]);
  const bannedSet = useMemo(() => new Set(constraints?.ban_actions ?? []), [constraints?.ban_actions]);
  const nomadName = buildingLabel('nomad_wagon', labels);

  return (
    <div className="hamlet-two-col">
      <section className="panel">
        <div className="panel-header"><h3 className="panel-title"><BagIcon size={15} /><span>庄园饰品仓库（{storage.length} 种）</span></h3></div>
        <div className="panel-body">
          {storage.length === 0 ? <p className="score-detail">仓库暂无闲置饰品。</p> : (
            <div className="trinket-shelf">
              {storage.map((t) => (
                <span key={t.id} className="badge num">{t.name_zh} · {rarityLabel(t.rarity, labels)}{t.count > 1 ? ` ×${t.count}` : ''}</span>
              ))}
            </div>
          )}
        </div>
      </section>
      <section className="panel">
        <div className="panel-header"><h3 className="panel-title"><BagIcon size={15} /><span>{nomadName}在售饰品（{nomad.length} 件）</span></h3></div>
        <div className="panel-body">
          {nomad.length === 0 ? <p className="score-detail">{nomadName}暂未解锁或本周无商品。</p> : (
            <ul className="nomad-list">
              {nomad.map((t) => {
                const adv = adviceMap.get(t.id);
                const actionId = adv?.action_id || `nomad_trinket:${t.id}`;
                return (
                  <NomadRow
                    key={t.id} trinket={t} adv={adv} labels={labels}
                    isPinned={pinnedSet.has(actionId)} isBanned={bannedSet.has(actionId)} inRaid={inRaid}
                    onTogglePinAction={onTogglePinAction} onToggleBanAction={onToggleBanAction}
                  />
                );
              })}
            </ul>
          )}
        </div>
      </section>
    </div>
  );
}
