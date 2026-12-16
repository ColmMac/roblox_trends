import type { Filters, SortKey, View } from "../api/types";

export const PAGE_SIZE = 100; // the API's default `limit`

export const LOOP_IDS: readonly string[] = [
  "tower_defense",
  "asymmetrical_horror",
  "obby_parkour",
  "rng_gacha",
  "survival_extraction",
  "pvp_arena",
  "tycoon",
  "incremental_simulator",
  "social_hangout",
  "unclassified",
];

export const CREATED_WINDOWS = [14, 30, 90] as const;
export const UPDATED_WINDOWS = [7, 14, 30] as const;

const VIEWS: readonly View[] = ["early_jumps", "validated_traction", "all"];
const SORT_KEYS: readonly SortKey[] = [
  "breakout_score",
  "ccu",
  "growth",
  "growth_24h",
  "growth_72h",
  "like_ratio",
  "ccu_per_visit",
  "favorites_per_visit",
  "visits",
  "favorites",
  "created_at",
  "updated_at",
  "title",
];

export const MAX_SEARCH_LENGTH = 100; // the API rejects more

export const DEFAULT_FILTERS: Filters = {
  view: "early_jumps",
  search: "",
  minLikeRatio: 0,
  createdWithinDays: null,
  updatedWithinDays: null,
  loops: [],
  loopMatch: "any",
  theme: null,
  minCcu: null,
  maxCcu: null,
  sort: "breakout_score",
  order: "desc",
  offset: 0,
};

/** Query string without the leading "?", shared by the API call and the page URL. */
export function toQueryString(f: Filters): string {
  const params = new URLSearchParams();
  const add = (name: string, value: string | number | null, fallback: string | number | null = null): void => {
    if (value !== null && value !== fallback) params.append(name, String(value));
  };
  add("view", f.view, DEFAULT_FILTERS.view);
  add("q", f.search.trim(), DEFAULT_FILTERS.search);
  add("min_like_ratio", f.minLikeRatio, DEFAULT_FILTERS.minLikeRatio);
  add("created_within_days", f.createdWithinDays);
  add("updated_within_days", f.updatedWithinDays);
  for (const loop of f.loops) add("loop", loop);
  add("loop_match", f.loopMatch, DEFAULT_FILTERS.loopMatch);
  add("theme", f.theme);
  add("min_ccu", f.minCcu);
  add("max_ccu", f.maxCcu);
  add("sort", f.sort, DEFAULT_FILTERS.sort);
  add("order", f.order, DEFAULT_FILTERS.order);
  add("offset", f.offset, DEFAULT_FILTERS.offset);
  return params.toString();
}

function oneOf<T extends string | number>(value: unknown, allowed: readonly T[]): T | null {
  return allowed.find((item) => item === value) ?? null;
}

function nonNegativeInteger(value: string | null): number | null {
  if (value === null || !/^\d+$/.test(value)) return null;
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) ? parsed : null;
}

export function filtersFromSearch(search: string): Filters {
  const params = new URLSearchParams(search);
  const likeText = params.get("min_like_ratio");
  const like = likeText === null || likeText.trim() === "" ? Number.NaN : Number(likeText);
  const minCcu = nonNegativeInteger(params.get("min_ccu"));
  let maxCcu = nonNegativeInteger(params.get("max_ccu"));
  // The API rejects an inverted range.
  if (minCcu !== null && maxCcu !== null && minCcu > maxCcu) maxCcu = null;

  return {
    view: oneOf(params.get("view"), VIEWS) ?? DEFAULT_FILTERS.view,
    search: (params.get("q") ?? "").slice(0, MAX_SEARCH_LENGTH),
    minLikeRatio: like >= 0 && like <= 100 ? like : DEFAULT_FILTERS.minLikeRatio,
    createdWithinDays: oneOf(nonNegativeInteger(params.get("created_within_days")), CREATED_WINDOWS),
    updatedWithinDays: oneOf(nonNegativeInteger(params.get("updated_within_days")), UPDATED_WINDOWS),
    loops: [...new Set(params.getAll("loop").filter((loop) => LOOP_IDS.includes(loop)))],
    loopMatch: oneOf(params.get("loop_match"), ["any", "primary"] as const) ?? DEFAULT_FILTERS.loopMatch,
    theme: params.get("theme") || null,
    minCcu,
    maxCcu,
    sort: oneOf(params.get("sort"), SORT_KEYS) ?? DEFAULT_FILTERS.sort,
    order: oneOf(params.get("order"), ["asc", "desc"] as const) ?? DEFAULT_FILTERS.order,
    offset: nonNegativeInteger(params.get("offset")) ?? DEFAULT_FILTERS.offset,
  };
}
