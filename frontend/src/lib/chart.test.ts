import { describe, expect, it } from "vitest";
import { nearestIndex, niceTicks } from "./chart";

describe("niceTicks", () => {
  it("covers the range with round steps", () => {
    expect(niceTicks(0, 2287)).toEqual([0, 1000, 2000, 3000]);
    expect(niceTicks(0, 5)).toEqual([0, 2, 4, 6]);
    expect(niceTicks(352_926, 361_000)).toEqual([350_000, 355_000, 360_000, 365_000]);
  });

  it("handles a flat range with whole steps", () => {
    for (const value of [0, 1, 800, 1_234_567]) {
      const ticks = niceTicks(value, value);
      expect(ticks.length).toBeGreaterThan(1);
      expect(ticks.length).toBeLessThan(7);
      expect(ticks[0]).toBeLessThanOrEqual(value);
      expect(ticks[ticks.length - 1]).toBeGreaterThanOrEqual(value);
      expect(ticks.every(Number.isInteger)).toBe(true);
    }
  });
});

describe("nearestIndex", () => {
  it("picks the closest value", () => {
    expect(nearestIndex([0, 10, 40], 24)).toBe(1);
    expect(nearestIndex([0, 10, 40], 99)).toBe(2);
    expect(nearestIndex([5], -3)).toBe(0);
  });
});
