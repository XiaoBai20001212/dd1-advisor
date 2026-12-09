import type { DisplayLabels, HeroViewMeta, ProvisionTier, RiskMode, TownEventRef } from './types';

export interface TownEventDisplay {
  label: string;
  note: string;
}

const DEFAULT_EVENT_NOTE = '（已在存档中生效，安排减压、升级或出征前可优先利用）';
const TOWN_EVENTS: Record<string, TownEventDisplay> = {
  arena_first: { label: '马戏团开张', note: '（屠夫马戏团竞技场提示事件，不影响单人庄园与地牢推图）' },
  arena_win: { label: '嗜血观众', note: '（屠夫马戏团竞技场事件，不影响单人庄园与地牢推图）' },
};
const DLCS: Record<string, string> = {
  musketeer: '火枪手', crimson_court: '猩红庭院', flagellant: '苦修者', districts: '区域建筑',
  shieldbreaker: '破盾者', color_of_madness: '疯狂色彩', butchers_circus: '屠夫马戏团', arena_mp: '屠夫马戏团',
};
const DUNGEONS: Record<string, string> = {
  crypts: '遗迹', ruins: '遗迹', weald: '荒野', warrens: '兽窟', cove: '海湾',
  darkestdungeon: '极暗地牢', darkest_dungeon: '极暗地牢', courtyard: '猩红庭院', farmstead: '农场', town: '小镇', tutorial: '老路',
};
const BUILDINGS: Record<string, string> = {
  abbey: '教堂', tavern: '酒馆', sanitarium: '疗养院', stage_coach: '驿站马车', guild: '公会',
  blacksmith: '铁匠铺', nomad_wagon: '游牧民货车', camping_trainer: '生存大师', graveyard: '墓园', statue: '先祖回忆录',
};
const QUEST_TYPES: Record<string, string> = {
  explore: '探索房间', cleanse: '清理战斗', kill_boss: '讨伐首领', boss: '讨伐首领', gather: '收集物资',
  collect: '收集物资', activate: '激活奇物', inventory_activate: '激活奇物', plot_quest: '剧情首领',
  tutorial: '教学任务', town_invasion: '城镇保卫', endless: '无尽收割',
};
const HEIRLOOMS: Record<string, string> = { bust: '雕像', portrait: '画像', deed: '地契', crest: '纹章', shard: '彗星碎片', blueprint: '图纸' };
const HEIRLOOM_SHORT: Record<string, string> = { bust: '雕', portrait: '画', deed: '契', crest: '纹', shard: '碎', blueprint: '图' };
const RARITIES: Record<string, string> = {
  very_common: '普通', common: '普通', uncommon: '优良', rare: '稀有', very_rare: '非常稀有', ancestral: '先祖',
  ancestral_shambler: '先祖', trophy: '猎获', darkest_dungeon: '极暗地牢', crimson_court: '猩红庭院',
  comet: '彗星结晶', crystalline: '彗星结晶', crow: '尖叫魔', collector: '非常稀有（收藏家）',
  courtier: '非常稀有（贵族）', madman: '非常稀有（狂人）', kickstarter: 'Kickstarter赞助者', backer: 'Kickstarter赞助者',
};
const AFFLICTIONS: Record<string, string> = {
  abusive: '暴虐', depressed: '绝望', hopeless: '绝望', fearful: '恐惧', irrational: '狂乱',
  masochistic: '自虐', paranoid: '偏执', selfish: '自私', rapturous: '狂喜', refracted: '折射',
};
const VIRTUES: Record<string, string> = { courageous: '无畏', focused: '专注', powerful: '勇猛', prosperous: '兴盛', stalwart: '坚定', vigorous: '振奋' };
const COST_TREES: Record<string, string> = {
  blacksmith: '煅炉（锻造折扣）', guild: '训练技法（技能折扣）', sanitarium: '医学藏书（特质折扣）',
  nomad_wagon: '贸易网络（饰品折扣）', camping_trainer: '篝火（扎营折扣）',
};
const UPGRADE_TREES: Record<string, string> = {
  numrecruits: '驿站马车网络', rostersize: '英雄兵舍', upgraded_recruits: '熟手招募', experienced_recruits: '熟手招募',
  skill_levels: '导师水平', weapon: '武器工匠', armour: '护甲工匠', slots: '病房', treatment: '病房',
  disease: '疾病病房', disease_slots: '疾病病房', disease_quirk_cost: '医疗设备', bar: '吧台', gambling: '赌场',
  brothel: '妓院', cloister: '回廊', meditation: '回廊', transept: '布道厅', prayer: '布道厅', penance: '忏悔室',
  flagellation: '忏悔室', numitems: '货车容量',
};
const CHECKLIST_CATS: Record<string, string> = {
  building: '建筑升级', building_upgrade: '建筑升级', exchange: '传家宝兑换', exchange_heirloom: '传家宝兑换',
  recruit: '马车招募', recruit_hero: '马车招募', stress: '减压休整', stress_relief: '减压休整',
  sanitarium: '疗养洗癖', sanitarium_treatment: '疗养洗癖', lock_quirk: '锁定正癖', dismiss: '裁员换血',
  dismiss_hero: '裁员换血', roster: '裁员换血', weapon: '武器锻造', upgrade_weapon: '武器锻造', armour: '护甲锻造',
  armor: '护甲锻造', upgrade_armour: '护甲锻造', trinket: '饰品配装', equip_trinket: '饰品配装', nomad: '货车购装',
  nomad_trinket: '货车购装', buy_nomad_trinket: '货车购装', skill: '技能研习', unlock_skill: '技能解锁',
  upgrade_skill: '技能升级', quest: '购补给出发', embark_quest: '购补给出发',
};
const STATUS_LABELS: Record<string, string> = {
  available: '可出征', idle: '可出征', '': '可出征', dead: '已阵亡', missing: '失踪', gone: '已离队', inactive: '非激活',
};
const ACTION_FALLBACKS: Record<string, { label: string; tone: 'safe' | 'warn' | 'danger' | 'accent' }> = {
  rest_or_dismiss_watch: { label: '建议观望/换人', tone: 'danger' }, dismiss: { label: '建议观望/换人', tone: 'danger' },
  high_stress_caution: { label: '高压出征警示', tone: 'danger' }, stress_relief: { label: '送去减压', tone: 'warn' },
  idle_rest_watch: { label: '留镇免出战', tone: 'warn' }, sanitarium_treatment: { label: '疗养院洗癖', tone: 'accent' },
  sanitarium_quirk: { label: '疗养院洗癖', tone: 'accent' }, sanitarium_disease: { label: '疗养院洗癖', tone: 'accent' },
  lock_quirk: { label: '锁定正癖', tone: 'safe' },
};

export const lookupDisplayLabel = (t: Record<string, string> | undefined, k?: string | null): string | undefined =>
  t && k ? (t[k] ?? t[k.toLowerCase()]) : undefined;
const pick = (t: Record<string, string> | undefined, fb: Record<string, string>, id?: string | null): string =>
  !id ? '' : (lookupDisplayLabel(t, id) ?? fb[id.toLowerCase()] ?? id);

export const dlcLabel = (id: string) => DLCS[id.toLowerCase()] ?? id;
export const dungeonLabel = (id: string, l?: DisplayLabels | null) => pick(l?.dungeons, DUNGEONS, id);
export const buildingLabel = (id: string, l?: DisplayLabels | null) => pick(l?.buildings, BUILDINGS, id);
export const questTypeLabel = (t: string, l?: DisplayLabels | null) => pick(l?.quest_types, QUEST_TYPES, t);
export const heirloomLabel = (k: string, l?: DisplayLabels | null) => pick(l?.heirlooms, HEIRLOOMS, k);
export const heirloomShortLabel = (k: string, l?: DisplayLabels | null) => pick(l?.heirloom_short, HEIRLOOM_SHORT, k);
export const rarityLabel = (r: string, l?: DisplayLabels | null) => pick(l?.trinket_rarities, RARITIES, r);
export const checklistCategoryLabel = (cat: string) => CHECKLIST_CATS[cat.toLowerCase()] ?? cat;
export const riskModeLabel = (m: RiskMode): '保守' | '标准' | '激进' => (m === 'steady' ? '保守' : m === 'bold' ? '激进' : '标准');
export const provisionTierLabel = (t?: string | null): '带足' | '省钱' => (t === 'budget' || t === 'fallback' ? '省钱' : '带足');
export const normalizeProvisionTier = (t?: string | null): ProvisionTier => (t === 'budget' || t === 'fallback' ? 'budget' : 'steady');
export const isHeroLiving = (s: string) => !['dead', 'missing', 'gone', 'inactive'].includes(s.toLowerCase());
export const isStressReliefBuilding = (n: string | undefined) => ['abbey', 'tavern'].includes((n ?? '').trim().toLowerCase());
export const gameModeLabel = (mode: string) => {
  const k = mode.toLowerCase();
  return k === 'radiant' ? '光照模式' : (k === 'new_game_plus' || k === 'stygian' || k === 'ngp') ? '冥暗模式' : k === 'bloodmoon' ? '血月模式' : '标准模式';
};
const STRATEGY_ROLES: Record<string, string> = {
  steady_progress: '稳健推进',
  cash_or_recovery: '印钞休整',
  high_reward_push: '高回报搏杀',
  cautious_transition: '高危过渡',
  high_risk_recovery: '高压止损',
};
export const strategyRoleLabel = (role?: string | null, labelZh?: string | null) =>
  labelZh?.trim() || (STRATEGY_ROLES[(role ?? '').toLowerCase()] ?? '综合推荐');
export const torchStrategyLabel = (s?: string | null) =>
  ({ dim: '暗火照明', torchless: '无光潜行', radiant: '满亮火把' }[(s ?? '').toLowerCase()] ?? '');
export const torchShortLabel = (s?: string | null) =>
  ({ dim: '暗火', torchless: '无光', radiant: '满亮' }[(s ?? '').toLowerCase()] ?? '满亮');
export const horizonLabel = (h: string) => ({ short_term: '近期', mid_term: '中期', long_term: '远期' }[h] ?? h);
export const afflictionLabel = (id: string | null | undefined) => {
  const t = id?.trim();
  return !t || t.toLowerCase() === 'nothing' ? '' : (AFFLICTIONS[t.toLowerCase()] ?? t);
};
export const virtueLabel = (id: string | null | undefined) => {
  const t = id?.trim();
  return !t || t.toLowerCase() === 'nothing' ? '' : (VIRTUES[t.toLowerCase()] ?? t);
};
export function upgradeTreeLabel(tree: string, buildingId?: string, labels?: DisplayLabels | null): string {
  const key = tree.toLowerCase();
  const bldg = buildingId?.toLowerCase() ?? '';
  const qualified = bldg ? (lookupDisplayLabel(labels?.upgrade_trees, `${buildingId}.${tree}`) ?? lookupDisplayLabel(labels?.upgrade_trees, `${bldg}.${key}`)) : undefined;
  return qualified ?? lookupDisplayLabel(labels?.upgrade_trees, tree) ?? (key === 'cost' ? (COST_TREES[bldg] ?? '费用折扣') : (UPGRADE_TREES[key] ?? tree));
}
export function townEventDisplay(event: TownEventRef | null): TownEventDisplay | null {
  if (!event) return null;
  const id = event.id.trim();
  const raw = event.name_zh.trim();
  const lo = id.toLowerCase();
  if ((!id && !raw) || lo === 'none' || lo === 'nothing') return null;
  const localized = raw.length > 0 && raw !== id && !/^[a-z0-9_.-]+$/i.test(raw);
  if (TOWN_EVENTS[lo]) return { label: localized ? raw : TOWN_EVENTS[lo].label, note: TOWN_EVENTS[lo].note };
  if (localized) return { label: raw, note: DEFAULT_EVENT_NOTE };
  return lo.startsWith('arena_')
    ? { label: '屠夫马戏团竞技场事件', note: '（PVP 竞技场扩展事件，不影响单人庄园与地牢推图）' }
    : { label: '特殊城镇事件', note: '（已在存档中生效，具体效果请以游戏内城镇公告栏为准）' };
}
export function stressToneClass(stress: number, isAfflicted: boolean, metaTone?: string | null): 'is-danger' | 'is-warn' | 'is-safe' {
  const t = metaTone?.trim().toLowerCase();
  if (t === 'danger' || t === 'warn' || t === 'safe') return `is-${t}`;
  return isAfflicted || stress >= 70 ? 'is-danger' : stress >= 40 ? 'is-warn' : 'is-safe';
}
export function isPlanFulfilledInBuilding(action: string | undefined, buildingName: string | undefined, meta?: HeroViewMeta | null, activityId?: string | null): boolean {
  const bldg = (buildingName ?? '').trim().toLowerCase();
  if (!bldg) return false;
  const key = (action ?? '').trim().toLowerCase();
  const expected = meta?.expected_buildings?.length
    ? meta.expected_buildings.map((b) => b.trim().toLowerCase()).filter(Boolean)
    : key === 'stress_relief' ? ['abbey', 'tavern'] : ['sanitarium_treatment', 'sanitarium_quirk', 'sanitarium_disease', 'lock_quirk'].includes(key) ? ['sanitarium'] : [];
  if (!expected.includes(bldg)) return false;
  if (isStressReliefBuilding(bldg)) return true;
  const expAct = meta?.expected_activity?.trim().toLowerCase() || (key === 'sanitarium_disease' ? 'disease_treatment' : key === 'lock_quirk' ? 'treatment' : '');
  const curAct = (activityId ?? '').trim().toLowerCase();
  return !(expAct && curAct && expAct !== curAct);
}
export function fiscalStageInfo(stage?: string | null, stageZh?: string | null): { label: string; tone: 'safe' | 'warn' | 'danger' | 'accent' } | null {
  const k = (stage ?? '').trim().toLowerCase();
  const txt = (stageZh ?? '').trim();
  if (!k && !txt) return null;
  return k === 'tight' ? { label: txt || '紧绷', tone: 'danger' } : k === 'balanced' ? { label: txt || '平衡', tone: 'warn' } : k === 'ample' ? { label: txt || '宽裕', tone: 'safe' } : { label: txt || k, tone: 'accent' };
}
export const riskLevelInfo = (level?: string | null): { label: string; tone: 'safe' | 'warn' | 'danger' } => {
  const k = (level ?? '').toLowerCase();
  return k === 'low' ? { label: '低风险', tone: 'safe' } : k === 'high' ? { label: '高风险', tone: 'danger' } : { label: '中风险', tone: 'warn' };
};
export function heroStatusInfo(status: string, buildingName: string, labels?: DisplayLabels | null, meta?: HeroViewMeta | null): { label: string; tone: 'safe' | 'warn' | 'danger' | 'neutral' } {
  const lo = (status ?? '').toLowerCase();
  const baseTone: 'safe' | 'warn' | 'danger' | 'neutral' = lo === 'available' || lo === 'idle' || !lo ? 'safe' : lo === 'staffed' ? 'warn' : lo === 'dead' || lo === 'missing' ? 'danger' : 'neutral';
  const ms = meta?.status_zh?.trim() ?? '';
  if (lo === 'staffed') {
    const bn = meta?.building_name_zh?.trim() || (buildingName ? buildingLabel(buildingName, labels) : '');
    return bn ? { label: (ms || '休整中').includes(bn) ? (ms || '休整中') : `${ms || '休整中'} · ${bn}`, tone: 'warn' } : { label: ms || '城镇休整', tone: 'warn' };
  }
  return { label: ms || STATUS_LABELS[lo] || status, tone: baseTone };
}
export function heroActionInfo(action: string, meta?: HeroViewMeta | null): { label: string; tone: 'safe' | 'warn' | 'danger' | 'accent' } {
  const mt = meta?.action_tone?.trim().toLowerCase();
  const tone = mt === 'safe' || mt === 'warn' || mt === 'danger' || mt === 'accent' ? mt : null;
  if (meta?.action_zh?.trim()) return { label: meta.action_zh.trim(), tone: tone ?? 'accent' };
  const fb = ACTION_FALLBACKS[action];
  return fb ? { label: fb.label, tone: tone ?? fb.tone } : { label: action, tone: tone ?? 'accent' };
}
export function recruitVerdictBadgeClass(verdictTone?: string | null, verdict?: string): string {
  const t = (verdictTone ?? '').trim().toLowerCase();
  if (t === 'safe' || t === 'accent' || t === 'warn' || t === 'danger') return `badge-${t}`;
  return /推荐|必招|优先/.test(verdict ?? '') ? 'badge-safe' : /可考虑|备选|过渡/.test(verdict ?? '') ? 'badge-accent' : 'badge-warn';
}
