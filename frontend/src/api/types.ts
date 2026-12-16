// Mirrors backend/schemas.py.

export type View = "early_jumps" | "validated_traction" | "all";

export type SortKey =
  | "breakout_score"
  | "ccu"
  | "growth"
  | "growth_24h"
  | "growth_72h"
  | "like_ratio"
  | "ccu_per_visit"
  | "favorites_per_visit"
  | "visits"
  | "favorites"
  | "created_at"
  | "updated_at"
  | "title";

export interface Filters {
  view: View;
  search: string;
  minLikeRatio: number;
  createdWithinDays: 14 | 30 | 90 | null;
  updatedWithinDays: 7 | 14 | 30 | null;
  loops: string[];
  loopMatch: "any" | "primary";
  theme: string | null;
  minCcu: number | null;
  maxCcu: number | null;
  sort: SortKey;
  order: "asc" | "desc";
  offset: number;
}

export interface RefreshStatus {
  state: "idle" | "running";
  phase: "discovering" | "fetching" | null;
  trigger: "manual" | "auto" | null;
  games_planned: number;
  games_done: number;
  started_at: string | null;
  last_success_at: string | null;
  next_update_at: string | null;
  is_stale: boolean;
  last_run_status: "success" | "partial" | "failed" | null;
  last_error: string | null;
}

export interface RefreshResponse {
  started: boolean;
  reason: "started" | "already_running" | "fresh" | "cooldown";
  retry_after_seconds: number | null;
  status: RefreshStatus;
}

export interface Growth {
  baseline_at: string;
  baseline_ccu: number;
  delta: number;
  pct: number;
  market_ratio: number;
  adjusted_pct: number;
}

export interface GameRow {
  universe_id: number;
  root_place_id: number;
  title: string;
  creator_name: string;
  creator_type: string;
  genre_l1: string;
  genre_l2: string;
  roblox_url: string;
  created_at: string;
  updated_at: string;
  captured_at: string;
  discovery_source: string;
  icon_url: string;
  is_current: boolean;
  ccu: number;
  visits: number;
  favorites: number;
  upvotes: number | null;
  downvotes: number | null;
  like_ratio: number | null;
  ccu_per_visit: number | null;
  favorites_per_visit: number | null;
  growth_24h: Growth | null;
  growth_72h: Growth | null;
  ccu_slope_per_hour: number | null;
  snapshot_count: number;
  is_cold_start: boolean;
  breakout_score: number;
  is_early_jump: boolean;
  early_jump_reason: "growth" | "ccu_per_visit" | null;
  is_validated_traction: boolean;
  traction_provisional: boolean;
  primary_loop: string;
  loops: string[];
  themes: string[];
}

export interface GameDetail extends GameRow {
  description: string;
}

export interface ViewCounts {
  early_jumps: number;
  validated_traction: number;
  all: number;
}

export interface GamesResponse {
  total: number;
  limit: number;
  offset: number;
  items: GameRow[];
  view_counts: ViewCounts;
  refresh: RefreshStatus;
}

export interface HistoryPoint {
  timestamp: string;
  ccu: number;
  visits: number;
  favorites: number;
  upvotes: number | null;
  downvotes: number | null;
}

export interface HistoryResponse {
  universe_id: number;
  points: HistoryPoint[];
}

export interface LoopInfo {
  id: string;
  label: string;
}

export interface Theme {
  id: string;
  label: string;
  kind: "curated" | "keyword";
  rising_count: number;
  total_count: number;
  total_ccu: number;
  lift: number;
  trend_score: number;
  is_trending: boolean;
}

export interface TopGame {
  universe_id: number;
  title: string;
  ccu: number;
}

export interface GapCell {
  loop: string;
  theme: string;
  total_ccu: number;
  game_count: number;
  avg_ccu: number;
  median_ccu: number;
  top_game_share: number;
  is_opportunity: boolean;
  top_games: TopGame[];
}

export interface GapsResponse {
  loops: LoopInfo[];
  themes: Theme[];
  cells: GapCell[];
  median_cell_avg_ccu: number;
  unclassified_game_count: number;
  refresh: RefreshStatus;
}
