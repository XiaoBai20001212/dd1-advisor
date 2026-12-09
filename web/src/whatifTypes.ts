import type { CalcResponse, RiskMode } from './types';

export type TorchStrategy = 'radiant' | 'dim' | 'torchless';
export type CalcWorkerMode = 'daemon' | 'oneshot_fallback' | (string & {});
export type FiscalStage = 'tight' | 'balanced' | 'ample' | (string & {});
export type StrategyRole =
  | 'steady_progress'
  | 'cash_or_recovery'
  | 'high_reward_push'
  | 'cautious_transition'
  | 'high_risk_recovery'
  | (string & {});
export type HeroTone = 'safe' | 'warn' | 'danger' | 'accent' | 'neutral' | (string & {});

export interface RoutePhysicsMetrics {
  t1_suppression_pct: number;
  affliction_risk_pct: number;
  deaths_door_risk_pct: number;
  expected_net_cashflow: number;
  torch_strategy?: TorchStrategy | (string & {});
  expected_gross_loot: number;
  expected_provision_cost: number;
  expected_repair_cost: number;
  expected_deaths: number;
}

export interface HeroViewMeta {
  stress_tone: 'safe' | 'warn' | 'danger' | (string & {});
  affliction_name_zh?: string | null;
  virtue_name_zh?: string | null;
  status_zh: string;
  building_name_zh?: string | null;
  action_zh?: string | null;
  action_tone?: HeroTone | null;
  expected_buildings: string[];
  expected_activity?: string | null;
}

export interface DisplayLabels {
  game_fingerprint: string;
  buildings: Record<string, string>;
  dungeons: Record<string, string>;
  heirlooms: Record<string, string>;
  heirloom_short: Record<string, string>;
  trinket_rarities: Record<string, string>;
  upgrade_trees: Record<string, string>;
  resistances: Record<string, string>;
  quest_types: Record<string, string>;
}

export interface HypotheticalExchange {
  from_type: string;
  to_type: string;
  count: number;
}

export interface ScenarioConstraints {
  pin_quest_index?: number | null;
  pin_heroes: number[];
  ban_heroes: number[];
  keep_heroes: number[];
  torch_strategy?: TorchStrategy | null;
  gold_reserve_floor?: number | null;
  pin_actions: string[];
  ban_actions: string[];
  hypothetical_exchanges: HypotheticalExchange[];
  amortization_weeks?: number | null;
  skip_town_spending?: boolean;
}

export interface ChecklistStatus {
  id: string;
  action_id?: string | null;
  completed: boolean;
}

export interface CrowdedOutAction {
  action_id: string;
  title_zh: string;
  gold_cost: number;
  reason_zh: string;
}

export interface AddedAction {
  action_id: string;
  title_zh: string;
  gold_cost: number;
}

export interface SimulationDelta {
  t1_suppression_base: number | null;
  t1_suppression_sim: number | null;
  t1_suppression_delta: number | null;
  affliction_risk_base: number | null;
  affliction_risk_sim: number | null;
  affliction_risk_delta: number | null;
  deaths_door_risk_base: number | null;
  deaths_door_risk_sim: number | null;
  deaths_door_risk_delta: number | null;
  expected_net_cashflow_base: number | null;
  expected_net_cashflow_sim: number | null;
  expected_net_cashflow_delta: number | null;
  planned_spend_base: number;
  planned_spend_sim: number;
  planned_spend_delta: number;
  remaining_gold_base: number;
  remaining_gold_sim: number;
  remaining_gold_delta: number;
  party_added_guids: number[];
  party_removed_guids: number[];
  crowded_out_actions: CrowdedOutAction[];
  added_actions: AddedAction[];
  town_actions_unchanged: boolean;
  summary_zh: string;
  zero_reserve_warning_zh: string | null;
}

export interface SimulateRequest {
  risk_mode?: RiskMode | null;
  constraints: ScenarioConstraints;
}

export interface SimulateResponse {
  schema_version: number;
  base_plan_id: string;
  elapsed_ms: number;
  risk_mode: RiskMode;
  constraints: ScenarioConstraints;
  simulated_plan: CalcResponse;
  checklist_status: ChecklistStatus[];
  hero_meta: Record<string, HeroViewMeta>;
  delta: SimulationDelta;
}

export interface CommitPlanRequest {
  expected_save_fingerprint: string;
  risk_mode?: RiskMode | null;
  constraints: ScenarioConstraints;
}

export interface StyleDiffEntry {
  risk_mode: RiskMode;
  label_zh: '保守' | '标准' | '激进' | (string & {});
  top_quest_title_zh: string | null;
  planned_spend: number;
  town_action_ids: string[];
  town_action_titles_zh: string[];
  differs_from_current: boolean;
}

export interface StyleDiffResponse {
  schema_version: number;
  base_plan_id: string;
  save_fingerprint: string;
  has_divergence: boolean;
  summary_zh: string | null;
  styles: StyleDiffEntry[];
}
