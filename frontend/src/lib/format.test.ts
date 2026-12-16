import { describe, expect, it } from "vitest";
import { age, compact, pct, ratio, relativeTime } from "./format";

describe("compact", () => {
  it("abbreviates large numbers", () => {
    expect(compact(66100015407)).toBe("66.1B");
    expect(compact(282546)).toBe("282.5K");
    expect(compact(999999)).toBe("1M");
    expect(compact(42)).toBe("42");
    expect(compact(0)).toBe("0");
    expect(compact(-1500)).toBe("-1.5K");
  });

  it("renders null as a dash", () => {
    expect(compact(null)).toBe("–");
  });
});

describe("pct", () => {
  it("formats percentages with an optional sign", () => {
    expect(pct(87.5)).toBe("87.5%");
    expect(pct(13.02, true)).toBe("+13.0%");
    expect(pct(-4, true)).toBe("−4.0%");
    expect(pct(-4)).toBe("−4.0%");
    expect(pct(-0.01, true)).toBe("0.0%");
    expect(pct(null, true)).toBe("–");
  });
});

describe("ratio", () => {
  it("shows raw fractions as percentages", () => {
    expect(ratio(0.00000427)).toBe("0.0004%");
    expect(ratio(0.000309)).toBe("0.0309%");
    expect(ratio(0.0123)).toBe("1.23%");
    expect(ratio(0.0000000001)).toBe("<0.0001%");
    expect(ratio(0)).toBe("0%");
    expect(ratio(null)).toBe("–");
  });
});

describe("relativeTime", () => {
  const now = Date.parse("2026-12-16T12:00:00Z");

  it("picks a single unit", () => {
    expect(relativeTime("2026-12-16T11:59:30Z", now)).toBe("just now");
    expect(relativeTime("2026-12-16T11:48:00Z", now)).toBe("12m ago");
    expect(relativeTime("2026-12-16T09:00:00Z", now)).toBe("3h ago");
    expect(relativeTime("2026-12-10T12:00:00Z", now)).toBe("6d ago");
    expect(relativeTime("2026-10-01T12:00:00Z", now)).toBe("2mo ago");
    expect(relativeTime("2019-01-16T03:29:19Z", now)).toBe("7y ago");
  });

  it("handles missing, invalid and future values", () => {
    expect(relativeTime(null, now)).toBe("–");
    expect(relativeTime("nonsense", now)).toBe("–");
    expect(relativeTime("2026-12-16T12:05:00Z", now)).toBe("just now");
    expect(age("2026-12-16T11:48:00Z", now)).toBe("12m");
  });
});
