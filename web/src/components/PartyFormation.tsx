import type { ReactNode } from 'react';
import { CheckIcon, ShieldIcon } from './Icons';
import {
  afflictionLabel, formatGold, heroStatusInfo, isHeroLiving, stressToneClass, virtueLabel,
} from '../format';
import type {
  DisplayLabels, HeroSnapshot, HeroViewMeta, PartyMemberPlan, SkillPlanItem, TorchStrategy,
} from '../types';

interface PartyFormationProps {
  party: PartyMemberPlan[];
  rosterLookup: Map<number, HeroSnapshot>;
  coachLookup: Map<number, HeroSnapshot>;
  heroMeta?: Record<string, HeroViewMeta>;
  labels?: DisplayLabels | null;
  torchStrategy?: TorchStrategy | null;
  baseTorchStrategy?: TorchStrategy | null;
  effectiveTorch?: string | null;
  reserveFloor?: number | null;
  pinnedHeroes?: number[];
  bannedHeroes?: number[];
  inRaid?: boolean;
  onSetTorch?: (strategy: TorchStrategy | null) => void;
  onSetReserveFloor?: (gold: number | null) => void;
  onTogglePinHero?: (guid: number) => void;
  onToggleBanHero?: (guid: number) => void;
  onInspectHero: (guid: number) => void;
  footer?: ReactNode;
}

const TORCH_OPTIONS: { value: TorchStrategy; label: string }[] = [
  { value: 'radiant', label: '满亮' },
  { value: 'dim', label: '暗火' },
  { value: 'torchless', label: '无光' },
];

export function PartyFormation(props: PartyFormationProps) {
  const {
    party, rosterLookup, coachLookup, heroMeta, labels, torchStrategy, baseTorchStrategy, effectiveTorch,
    reserveFloor, pinnedHeroes = [], bannedHeroes = [], inRaid = false, onSetTorch, onSetReserveFloor,
    onTogglePinHero, onToggleBanHero, onInspectHero, footer,
  } = props;

  const ordered = [...party].sort((a, b) => b.position - a.position);
  const pinSet = new Set(pinnedHeroes);
  const banSet = new Set(bannedHeroes);
  const activeTorch: TorchStrategy =
    torchStrategy ?? (effectiveTorch === 'dim' || effectiveTorch === 'torchless' ? effectiveTorch : 'radiant');
  const reserveVal = reserveFloor == null ? '' : String(reserveFloor);
  const hasCustomReserve = reserveVal !== '' && reserveVal !== '5000' && reserveVal !== '0';

  const handleTorchClick = (val: TorchStrategy) => {
    if (!onSetTorch) return;
    if (val !== 'radiant') {
      onSetTorch(val);
      return;
    }
    if (baseTorchStrategy === 'radiant') {
      onSetTorch('radiant');
      return;
    }
    if (torchStrategy == null && effectiveTorch && effectiveTorch !== 'radiant') {
      onSetTorch('radiant');
      return;
    }
    onSetTorch(null);
  };

  return (
    <section className="panel">
      <div className="panel-header">
        <h3 className="panel-title">
          <ShieldIcon size={16} />
          <span>出征阵型（4 → 1 号位）</span>
        </h3>

        <div className="formation-toolbar">
          {onSetTorch && (
            <div className="seg-group" role="group" aria-label="出征火把亮度">
              {TORCH_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  className="seg-btn"
                  aria-pressed={activeTorch === opt.value}
                  disabled={inRaid}
                  onClick={() => handleTorchClick(opt.value)}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          )}

          {onSetReserveFloor && (
            <select
              className="reserve-select"
              aria-label="出征备用金底线"
              disabled={inRaid}
              value={reserveVal}
              onChange={(e) => {
                const raw = e.target.value;
                onSetReserveFloor(raw === '' ? null : Number(raw));
              }}
            >
              <option value="">备用金：默认</option>
              <option value="5000">备用金：留5k</option>
              <option value="0">备用金：不留底(0金)</option>
              {hasCustomReserve && <option value={reserveVal}>备用金：{formatGold(Number(reserveVal))}</option>}
            </select>
          )}
        </div>
      </div>

      <div className="panel-body">
        <div className="formation-grid">
          {ordered.map((member) => (
            <FormationSlot
              key={`${member.position}-${member.hero_guid}`}
              member={member}
              rosterHero={rosterLookup.get(member.hero_guid)}
              coachHero={coachLookup.get(member.hero_guid)}
              meta={heroMeta?.[String(member.hero_guid)]}
              labels={labels}
              isPinned={pinSet.has(member.hero_guid)}
              isBanned={banSet.has(member.hero_guid)}
              inRaid={inRaid}
              onTogglePinHero={onTogglePinHero}
              onToggleBanHero={onToggleBanHero}
              onInspectHero={onInspectHero}
            />
          ))}
        </div>
        {footer}
      </div>
    </section>
  );
}

function FormationSlot({
  member, rosterHero, coachHero, meta, labels, isPinned, isBanned, inRaid, onTogglePinHero, onToggleBanHero, onInspectHero,
}: {
  member: PartyMemberPlan;
  rosterHero?: HeroSnapshot;
  coachHero?: HeroSnapshot;
  meta?: HeroViewMeta;
  labels?: DisplayLabels | null;
  isPinned: boolean;
  isBanned: boolean;
  inRaid: boolean;
  onTogglePinHero?: (guid: number) => void;
  onToggleBanHero?: (guid: number) => void;
  onInspectHero: (guid: number) => void;
}) {
  const liveHero = rosterHero ?? coachHero;
  const recruitedLive = member.is_recruit_from_coach && Boolean(rosterHero);
  const pendingRecruit = member.is_recruit_from_coach && !rosterHero;
  const stressVal = liveHero ? Math.round(liveHero.stress) : 0;
  const affliction = meta?.affliction_name_zh?.trim() || afflictionLabel(liveHero?.affliction_type_id);
  const virtue = meta?.virtue_name_zh?.trim() || virtueLabel(liveHero?.virtue_type_id);
  const stressClass = stressToneClass(stressVal, Boolean(affliction), meta?.stress_tone);
  const rosterStatus =
    rosterHero && (!isHeroLiving(rosterHero.status) || rosterHero.status.toLowerCase() === 'staffed')
      ? heroStatusInfo(rosterHero.status, rosterHero.building_name, labels, meta)
      : null;

  const slotTone = isPinned ? 'is-pinned' : pendingRecruit ? 'is-recruit' : recruitedLive ? 'is-ready' : '';

  return (
    <article className={`slot-box ${slotTone}`} title={member.role_note || undefined}>
      <div className="slot-head">
        <span className="slot-pos num">{member.position}号位</span>
        {(onTogglePinHero || onToggleBanHero) && (
          <div className="slot-pin-actions">
            {onTogglePinHero && (
              <button
                type="button"
                className="slot-micro-btn is-pin"
                aria-pressed={isPinned}
                disabled={inRaid}
                aria-label={`${isPinned ? '取消锁定' : '锁定'} ${member.name} 出征`}
                title={inRaid ? '地牢探索中暂不可调整城镇试算' : '试算锁定该英雄必须出征'}
                onClick={() => onTogglePinHero(member.hero_guid)}
              >
                锁
              </button>
            )}
            {onToggleBanHero && (
              <button
                type="button"
                className="slot-micro-btn is-ban"
                aria-pressed={isBanned}
                disabled={inRaid}
                aria-label={`${isBanned ? '取消排除' : '排除'} ${member.name} 出征`}
                title={inRaid ? '地牢探索中暂不可调整城镇试算' : '试算排除该英雄本周不出征'}
                onClick={() => onToggleBanHero(member.hero_guid)}
              >
                排
              </button>
            )}
          </div>
        )}
      </div>

      <div>
        <button
          type="button"
          className="hero-name-btn slot-hero-name"
          onClick={() => onInspectHero(member.hero_guid)}
          title={`查看 ${member.name} 详情与怪癖`}
        >
          {member.name}
        </button>
        <div className="slot-hero-sub">
          {member.class_name_zh}
          {liveHero ? ` · Lv.${liveHero.resolve_level}` : ''}
          {pendingRecruit ? ' · 待招' : recruitedLive ? ' · 已入队' : ''}
        </div>
      </div>

      {(liveHero || rosterStatus) && (
        <div className="slot-vitals num">
          {liveHero && <span>血{Math.round(liveHero.hp)}/{Math.round(liveHero.max_hp)}</span>}
          {liveHero && <span className={`stress-value ${stressClass}`}>压{stressVal}</span>}
          {affliction && <span className="badge badge-danger">折磨·{affliction}</span>}
          {!affliction && virtue && <span className="badge badge-safe">美德·{virtue}</span>}
          {rosterStatus && (
            <span className={`badge ${rosterStatus.tone === 'neutral' ? '' : `badge-${rosterStatus.tone}`}`}>
              {rosterStatus.label}
            </span>
          )}
        </div>
      )}

      <FormationSkillsList skills={member.recommended_skills} liveHero={liveHero} />

      {member.recommended_trinkets.length > 0 && (
        <div className="trinket-line">
          {member.recommended_trinkets.map((trinket) => {
            const equipped = Boolean(rosterHero?.trinkets.includes(trinket.id));
            return (
              <span
                key={trinket.id}
                className={`badge ${equipped ? 'badge-safe' : 'badge-accent'}`}
                title={equipped ? '已穿戴' : '出发前待穿戴'}
              >
                {equipped && <CheckIcon size={10} />}
                <span>{trinket.name_zh}</span>
              </span>
            );
          })}
        </div>
      )}
    </article>
  );
}

function FormationSkillsList({ skills, liveHero }: { skills: SkillPlanItem[]; liveHero?: HeroSnapshot }) {
  return (
    <ul className="skill-list">
      {skills.map((skill) => {
        const unlocked = liveHero
          ? liveHero.unlocked_combat_skills.includes(skill.id) || liveHero.unlocked_camping_skills.includes(skill.id)
          : skill.already_unlocked;
        const selected = liveHero ? liveHero.selected_combat_skills.includes(skill.id) : false;
        const newlyUnlocked = !skill.already_unlocked && unlocked;
        return (
          <li
            key={skill.id}
            className={`skill-row ${!unlocked ? 'is-locked' : newlyUnlocked ? 'is-live-done' : ''}`}
          >
            <span className="skill-name-wrap"><span>{skill.name_zh}</span></span>
            {!unlocked ? (
              <span className="num" title={`需解锁 ${formatGold(skill.unlock_cost)}`}>{formatGold(skill.unlock_cost)}</span>
            ) : newlyUnlocked ? (
              <span className="skill-state-safe" title="已解锁"><CheckIcon size={11} /></span>
            ) : liveHero && !selected ? (
              <span className="skill-state-muted">待选</span>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
