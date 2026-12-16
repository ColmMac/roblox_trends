import type { JSX } from "react";

const WIDTH = 300;
const PADDING = 4;

export function Sparkline({
  points,
  label,
  height = 48,
}: {
  points: { t: number; v: number }[];
  label: string;
  height?: number;
}): JSX.Element {
  if (points.length === 0) return <p className="text-xs text-muted">No data yet.</p>;

  if (points.length === 1) {
    return (
      <div>
        <svg role="img" aria-label={label} viewBox={`0 0 ${WIDTH} ${height}`} width="100%" height={height}>
          <circle cx={WIDTH / 2} cy={height / 2} r={3} className="fill-accent" />
        </svg>
        <p className="text-xs text-muted">Trend appears after the next poll</p>
      </div>
    );
  }

  const times = points.map((point) => point.t);
  const values = points.map((point) => point.v);
  const firstTime = Math.min(...times);
  const timeSpan = Math.max(...times) - firstTime;
  const low = Math.min(...values);
  const valueSpan = Math.max(...values) - low;

  // Spaced by real time, since polls are irregular. A zero span centres instead of dividing by zero.
  const x = (t: number): number =>
    timeSpan === 0 ? WIDTH / 2 : PADDING + ((t - firstTime) / timeSpan) * (WIDTH - 2 * PADDING);
  const y = (v: number): number =>
    valueSpan === 0 ? height / 2 : height - PADDING - ((v - low) / valueSpan) * (height - 2 * PADDING);

  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`0 0 ${WIDTH} ${height}`}
      width="100%"
      height={height}
      preserveAspectRatio="none"
    >
      <polyline
        points={points.map((point) => `${x(point.t).toFixed(2)},${y(point.v).toFixed(2)}`).join(" ")}
        fill="none"
        className="stroke-accent"
        strokeWidth={1.5}
        strokeLinejoin="round"
        strokeLinecap="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}
