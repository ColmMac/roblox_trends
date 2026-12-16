/** About `count` round numbers covering `low` to `high`; the first and last enclose both. */
export function niceTicks(low: number, high: number, count = 3): number[] {
  const span = high - low || Math.max(Math.abs(high), 1);
  const rough = span / count;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const step = Math.max(1, magnitude * ([1, 2, 5].find((factor) => factor * magnitude >= rough) ?? 10));
  const first = Math.floor(low / step);
  const last = Math.max(Math.ceil(high / step), first + 1);
  return Array.from({ length: last - first + 1 }, (_, index) => (first + index) * step);
}

/** Index of the value in `values` that is closest to `target`. */
export function nearestIndex(values: readonly number[], target: number): number {
  let best = 0;
  values.forEach((value, index) => {
    if (Math.abs(value - target) < Math.abs(values[best] - target)) best = index;
  });
  return best;
}
