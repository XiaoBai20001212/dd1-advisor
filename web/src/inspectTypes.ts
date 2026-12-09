import type {
  CalcResponse,
  CalcWorkerMode,
  HeroManagementAdvice,
  HeroSnapshot,
  HeroViewMeta,
  RecruitAdvice,
  RiskMode,
  SaveSnapshot,
  ScenarioConstraints,
  TrinketRef,
  Wallet,
  WarningItem,
} from './types';

export interface SnapshotSummary {
  estate_name: string;
  game_mode: string;
  week: number;
  in_raid: boolean;
  total_quests_finished: number;
  wallet: Wallet;
  roster_count: number;
  avg_stress: number;
  unlocked_buildings: string[];
  checklist_completed: number;
  checklist_total: number;
}

export interface PlanApiResponse {
  schema_version: number;
  week: number;
  risk_mode: RiskMode;
  locked_at: string;
  last_synced_at: string;
  save_fingerprint: string;
  recalculated: boolean;
  sync_reason: string;
  plan: CalcResponse;
  snapshot: SaveSnapshot;
  snapshot_summary: SnapshotSummary;
  hero_meta?: Record<string, HeroViewMeta>;
  active_constraints?: ScenarioConstraints | null;
  plan_stale_reason?: string | null;
  warnings: WarningItem[];
}

export interface StatusResponse {
  schema_version: number;
  ready: boolean;
  init_error?: string | null;
  game_dir: string | null;
  save_dir: string | null;
  data_dir: string;
  profile_slot: string | null;
  profile_key?: string;
  available_profiles: string[];
  port: number;
  risk_mode: RiskMode;
  estate_name: string;
  game_mode: string;
  week: number;
  in_raid: boolean;
  installed_dlcs: string[];
  enabled_dlcs: string[];
  game_fingerprint: string;
  save_fingerprint: string;
  plan_id: string;
  locked_at: string;
  last_synced_at: string;
  unknown_fields_count: number;
  warnings_count: number;
  calc_worker_mode?: CalcWorkerMode | null;
}

export interface RescanApiResponse {
  schema_version: number;
  game_fingerprint: string;
  extracted_at: string;
  installed_dlcs: string[];
  heroes_count: number;
  monsters_count: number;
  trinkets_count: number;
  curios_count: number;
  status: StatusResponse;
}

export interface BriefApiResponse {
  schema_version: number;
  week: number;
  plan_id: string;
  char_count: number;
  markdown: string;
}

export interface HistoryPoint {
  week: number;
  gold: number;
  heirlooms: Record<string, number>;
  roster_count: number;
  avg_stress: number;
  deaths: number;
}

export interface InspectResult<T = unknown> {
  schema_version: number;
  kind: string;
  id: string;
  markdown: string;
  data: T;
}

export interface HeroCombatSkillInspect {
  id: string;
  name_zh: string;
  level: number;
  selected: boolean;
}

export interface HeroCampingSkillInspect {
  id: string;
  name_zh: string;
  selected?: boolean;
}

export interface HeroInspectData {
  from_stage_coach: boolean;
  hero: HeroSnapshot;
  affliction_name_zh?: string | null;
  virtue_name_zh?: string | null;
  combat_skills?: HeroCombatSkillInspect[];
  camping_skills?: HeroCampingSkillInspect[];
  trinkets?: TrinketRef[];
  quirk_descriptions?: Record<string, string>;
  management_advice?: HeroManagementAdvice | null;
  recruit_advice?: RecruitAdvice | null;
}

export interface CurioRecommendationDef {
  item_id: string;
  item_name_zh: string;
  effect_summary: string;
}

export interface CurioDef {
  id: string;
  display_name: string;
  name_zh: string;
  region: string;
  tags: string[];
  recommended_interactions: CurioRecommendationDef[];
  barehand_risk: string;
  barehand_summary: string;
  warnings: string[];
}

export interface FreeHeroItem {
  item_id: string;
  name_zh: string;
  qty: number;
  source: string;
}

export interface ProvisionItem {
  item_id: string;
  name_zh: string;
  qty: number;
  unit_price: number;
  reason: string;
}

export interface ProvisionPlan {
  total_cost: number;
  items: ProvisionItem[];
}

export interface CurioItemTip {
  curio_zh: string;
  item_zh: string;
  effect: string;
}

export interface CurioBarehandTip {
  curio_zh: string;
  effect: string;
}

export interface CurioAvoidTip {
  curio_zh: string;
  warning: string;
}

export interface CurioCheatsheet {
  must_use_item: CurioItemTip[];
  safe_barehand: CurioBarehandTip[];
  avoid: CurioAvoidTip[];
}

export interface ProvisionPlanSet {
  free_from_heroes: FreeHeroItem[];
  steady_plan: ProvisionPlan;
  budget_plan: ProvisionPlan;
  curio_cheatsheet: CurioCheatsheet;
}

export interface BossCheckItem {
  name: string;
  passed: boolean;
  detail: string;
}

export interface CurioInspectData {
  dungeon: string;
  region_label: string;
  regional_curios: CurioDef[];
  general_curios: CurioDef[];
}
