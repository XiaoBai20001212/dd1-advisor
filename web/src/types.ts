import type { BossCheckItem, ProvisionPlanSet } from './inspectTypes';
import type { FiscalStage, RoutePhysicsMetrics, StrategyRole } from './whatifTypes';

export type RiskMode = 'steady' | 'balanced' | 'bold';
export type ActiveTab = 'expedition' | 'hamlet' | 'planning';
export type ProvisionTier = 'steady' | 'budget';
export type RecommendedProvisionTier = 'steady' | 'budget' | 'fallback';
export type MutatingAction = 'replan' | 'rescan' | null;
export type ConnectionState = 'initializing' | 'online' | 'syncing' | 'offline' | 'init_error';
export type RosterSortKey = 'default' | 'stress' | 'level';
export type WarningSeverity = 'danger' | 'warn' | 'info' | (string & {});
export type DeferredDecision =
  | 'defer_next_week'
  | 'skip_low_roi'
  | 'skip_budget_focus'
  | 'skip_town_spending'
  | (string & {});
export type NomadTrinketDecision = 'buy' | 'skip_low_roi' | 'skip_budget_focus' | (string & {});

export interface WarningItem {
  severity: WarningSeverity;
  code: string;
  message: string;
}
export interface QuirkHighlight {
  quirk_id: string;
  name_zh: string;
  track: 'positive' | 'negative' | (string & {});
  tier: string;
  is_locked: boolean;
  is_disease: boolean;
}
export interface DeferredAction {
  action_id: string;
  title_zh: string;
  decision: DeferredDecision;
  plain_reason_zh: string;
}
export interface NomadTrinketAdvice {
  trinket_id: string;
  action_id: string;
  decision: NomadTrinketDecision;
  plain_reason_zh: string;
}
export interface Wallet {
  gold: number;
  bust: number;
  portrait: number;
  deed: number;
  crest: number;
  extra_currencies?: Record<string, number>;
}
export interface BuildingSnapshot {
  id: string;
  name_zh: string;
  unlocked: boolean;
  unlock_hint: string;
  upgrades: Record<string, number>;
}
export interface HeroQuirk {
  id: string;
  name_zh: string;
  is_positive: boolean;
  is_disease: boolean;
  is_locked: boolean;
  is_new: boolean;
}
export interface HeroSnapshot {
  guid: number;
  name: string;
  hero_class: string;
  class_name_zh: string;
  resolve_level: number;
  resolve_xp: number;
  xp_to_next: number;
  status: string;
  building_name: string;
  activity_id?: string;
  hp: number;
  base_max_hp?: number;
  max_hp: number;
  stress: number;
  weapon_rank: number;
  armour_rank: number;
  dd_quests_completed?: number;
  affliction_type_id?: string | null;
  virtue_type_id?: string | null;
  unlocked_combat_skills: string[];
  combat_skill_levels?: Record<string, number>;
  selected_combat_skills: string[];
  unlocked_camping_skills: string[];
  selected_camping_skills: string[];
  trinkets: string[];
  quirks: HeroQuirk[];
}
export interface StorageTrinket {
  id: string;
  name_zh: string;
  rarity: string;
  count: number;
}
export interface NomadTrinket {
  id: string;
  name_zh: string;
  rarity: string;
  price: number;
}
export interface QuestRewards {
  gold: number;
  heirlooms: Record<string, number>;
  trinkets: string[];
}
export interface QuestSnapshot {
  index: number;
  id: string;
  is_plot_quest: boolean;
  dungeon: string;
  dungeon_name_zh: string;
  quest_type: string;
  difficulty: number;
  length: number;
  goal_ids: string[];
  resolve_xp: number;
  rewards: QuestRewards;
}
export interface TownEventRef {
  id: string;
  name_zh: string;
}
export interface UnknownFieldNote {
  source_file: string;
  path: string;
  detail: string;
}
export interface SaveSnapshot {
  estate_name: string;
  game_mode: string;
  week: number;
  in_raid: boolean;
  total_quests_finished: number;
  enabled_dlcs: string[];
  installed_dlcs: string[];
  wallet: Wallet;
  dungeon_levels: Record<string, number>;
  buildings: BuildingSnapshot[];
  roster: HeroSnapshot[];
  stage_coach_recruits: HeroSnapshot[];
  trinket_storage: StorageTrinket[];
  nomad_wagon_trinkets: NomadTrinket[];
  quests: QuestSnapshot[];
  town_event: TownEventRef | null;
  active_free_upgrade_tags?: string[];
  estate_items?: Record<string, number>;
  raid_live?: unknown;
  unknown_fields: UnknownFieldNote[];
}
export interface BudgetBreakdown {
  skills_gear: number;
  sanitarium_stress: number;
  nomad_trinkets: number;
  provisions: number;
}
export interface BudgetSummary {
  starting_gold: number;
  planned_spend: number;
  remaining_gold: number;
  fiscal_stage?: FiscalStage;
  fiscal_stage_zh?: string;
  cash_buffer_target?: number;
  projected_net_cashflow?: number;
  breakdown: BudgetBreakdown;
  deferred_or_skipped?: DeferredAction[];
}
export interface ExchangeDependentUpgrade {
  building: string;
  tree: string;
  min_level: number;
  cost_to_type: number;
}
export type ChecklistMatcher =
  | { kind: 'recruit_hero'; guid: number }
  | { kind: 'building_upgrade'; building: string; tree: string; min_level: number }
  | { kind: 'stress_relief'; guid: number; expected_activity?: string | null }
  | { kind: 'sanitarium_treatment'; guid: number; expected_activity?: string | null }
  | { kind: 'dismiss_hero'; guid: number }
  | { kind: 'equip_trinket'; guid: number; trinket_id: string }
  | { kind: 'unlock_skill'; guid: number; skill_id: string }
  | { kind: 'embark_quest'; quest_id: string }
  | { kind: 'upgrade_weapon'; guid: number; min_rank: number }
  | { kind: 'upgrade_armour'; guid: number; min_rank: number }
  | { kind: 'upgrade_skill'; guid: number; skill_id: string; min_level: number }
  | { kind: 'buy_nomad_trinket'; trinket_id: string; min_owned_total: number }
  | {
      kind: 'exchange_heirloom';
      from_type: string;
      to_type: string;
      target_to_amount: number;
      target_building?: string | null;
      target_tree?: string | null;
      min_level?: number | null;
      dependent_upgrades?: ExchangeDependentUpgrade[];
    }
  | { kind: 'lock_quirk'; guid: number; quirk_id: string; expected_activity?: string | null };

export interface ChecklistItem {
  id: string;
  action_id?: string | null;
  category: string;
  priority: number;
  title: string;
  reason: string;
  cost_gold: number;
  cost_heirlooms: Record<string, number>;
  matcher: ChecklistMatcher;
  completed: boolean;
}
export interface SkillPlanItem {
  id: string;
  name_zh: string;
  already_unlocked: boolean;
  unlock_cost: number;
}
export interface TrinketRef {
  id: string;
  name_zh: string;
}
export interface PartyMemberPlan {
  position: number;
  hero_guid: number;
  name: string;
  hero_class: string;
  class_name_zh: string;
  is_recruit_from_coach: boolean;
  recommended_skills: SkillPlanItem[];
  recommended_trinkets: TrinketRef[];
  role_note: string;
}
export interface QuestRecommendation {
  rank: number;
  strategy_role: StrategyRole;
  strategy_label_zh: string;
  quest_index: number;
  quest_id: string;
  dungeon: string;
  dungeon_name_zh: string;
  difficulty: number;
  length: number;
  quest_type: string;
  risk_level: string;
  summary: string;
  recommended_provision_tier?: RecommendedProvisionTier;
  physics_metrics: RoutePhysicsMetrics;
  party: PartyMemberPlan[];
  provisions: ProvisionPlanSet;
  boss_checks: BossCheckItem[];
  unquantified_notes: string[];
}
export interface RecruitAdvice {
  guid: number;
  name: string;
  class_name_zh: string;
  score: number;
  verdict: string;
  verdict_tone?: 'safe' | 'accent' | 'warn' | 'danger' | (string & {});
  reasons: string[];
}
export interface HeroManagementAdvice {
  guid: number;
  name: string;
  action: string;
  reason: string;
  estimated_cost: number;
}
export interface BuildingPriorityAdvice {
  building_id: string;
  tree: string;
  name_zh: string;
  cost_heirlooms: Record<string, number>;
  affordable_now: boolean;
  reason: string;
}
export interface HorizonWarning {
  horizon: string;
  severity: string;
  title: string;
  detail: string;
}
export interface RoleGap {
  role: string;
  current: number;
  target: number;
  note: string;
}
export interface EndgameRosterTracker {
  target_lv6_count: number;
  current_lv5_plus: number;
  never_again_enforced?: boolean;
  recommended_core_count?: number;
  role_gaps: RoleGap[];
}
export interface HamletAdvice {
  recruits: RecruitAdvice[];
  hero_management: HeroManagementAdvice[];
  building_priorities: BuildingPriorityAdvice[];
  nomad_trinket_advice?: NomadTrinketAdvice[];
  horizon_warnings: HorizonWarning[];
  endgame_roster_tracker: EndgameRosterTracker;
  past_trend_summary: string;
}
export interface CalcResponse {
  schema_version: number;
  week: number;
  plan_id: string;
  generated_at: string;
  budget_summary: BudgetSummary;
  checklist: ChecklistItem[];
  quest_recommendations: QuestRecommendation[];
  hamlet_advice: HamletAdvice;
  hero_quirk_highlights?: Record<string, QuirkHighlight[]>;
  warnings: WarningItem[];
}

export type * from './whatifTypes';
export type * from './inspectTypes';
