import { describe, expect, it } from "vitest";
import type { Filters } from "../api/types";
import { DEFAULT_FILTERS, filtersFromSearch, toQueryString } from "./filters";

const EVERY_FILTER: Filters = {
  view: "all",
  search: "pet shop & co",
  minLikeRatio: 82.5,
  createdWithinDays: 30,
  updatedWithinDays: 7,
  loops: ["tycoon", "unclassified"],
  loopMatch: "primary",
  theme: "kw:pet shop",
  minCcu: 0,
  maxCcu: 5000,
  sort: "growth_72h",
  order: "asc",
  offset: 200,
};

describe("toQueryString", () => {
  it("omits defaults and nulls", () => {
    expect(toQueryString(DEFAULT_FILTERS)).toBe("");
    expect(toQueryString({ ...DEFAULT_FILTERS, minCcu: 10 })).toBe("min_ccu=10");
  });

  it("uses the API parameter names and repeats loop", () => {
    const params = new URLSearchParams(toQueryString(EVERY_FILTER));
    expect(params.get("q")).toBe("pet shop & co");
    expect(params.getAll("loop")).toEqual(["tycoon", "unclassified"]);
    expect(params.get("min_like_ratio")).toBe("82.5");
    expect(params.get("created_within_days")).toBe("30");
    expect(params.get("updated_within_days")).toBe("7");
    expect(params.get("loop_match")).toBe("primary");
    expect(params.get("theme")).toBe("kw:pet shop");
    expect(params.get("min_ccu")).toBe("0");
    expect(params.get("max_ccu")).toBe("5000");
  });
});

describe("filtersFromSearch", () => {
  it("round-trips every filter", () => {
    expect(filtersFromSearch(`?${toQueryString(EVERY_FILTER)}`)).toEqual(EVERY_FILTER);
  });

  it("returns the defaults for an empty search", () => {
    expect(filtersFromSearch("")).toEqual(DEFAULT_FILTERS);
  });

  it("ignores invalid values", () => {
    const search =
      "?view=nope&min_like_ratio=101&created_within_days=15&updated_within_days=abc&loop=bogus" +
      "&loop_match=all&theme=&min_ccu=-1&max_ccu=1.5&sort=price&order=up&offset=-100&extra=1";
    expect(filtersFromSearch(search)).toEqual(DEFAULT_FILTERS);
  });

  it("keeps valid loops once and drops an inverted CCU range", () => {
    const filters = filtersFromSearch("?loop=tycoon&loop=bogus&loop=tycoon&min_ccu=500&max_ccu=100");
    expect(filters.loops).toEqual(["tycoon"]);
    expect(filters.minCcu).toBe(500);
    expect(filters.maxCcu).toBeNull();
  });
});
