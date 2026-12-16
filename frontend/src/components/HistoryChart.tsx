import { type KeyboardEvent, type PointerEvent, useEffect, useRef, useState } from "react";
import { nearestIndex, niceTicks } from "../lib/chart";
import { compact, integer } from "../lib/format";

const HEIGHT = 150;
const MARGIN = { top: 10, right: 12, bottom: 22, left: 46 };
const TABLE_ROWS = 28; // a week of six-hourly updates

interface Point {
  t: number;
  v: number;
}

function shortDate(t: number): string {
  return new Date(t).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** One measure over time. `fromZero` also fills the area, which is only honest from zero. */
export function HistoryChart({ name, points, fromZero }: { name: string; points: Point[]; fromZero: boolean }) {
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(440);
  const [hovered, setHovered] = useState<number | null>(null);

  useEffect(() => {
    if (!frame.current) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(200, entry.contentRect.width)));
    observer.observe(frame.current);
    return () => observer.disconnect();
  }, []);

  if (points.length < 2) {
    return (
      <div ref={frame}>
        <h3 className="mb-1 text-xs font-medium text-muted">{name}</h3>
        <p className="rounded border border-line p-3 text-xs text-muted">The trend appears after the next update.</p>
      </div>
    );
  }

  const latest = points[points.length - 1];
  const times = points.map((point) => point.t);
  const values = points.map((point) => point.v);
  const lowest = Math.min(...values);
  const highest = Math.max(...values);
  const ticks = niceTicks(fromZero ? 0 : lowest, highest);
  const low = ticks[0];
  const high = ticks[ticks.length - 1];
  const start = times[0];
  const end = latest.t;
  const plotWidth = width - MARGIN.left - MARGIN.right;
  const bottom = HEIGHT - MARGIN.bottom;
  const x = (t: number): number => MARGIN.left + ((t - start) / (end - start || 1)) * plotWidth;
  const y = (v: number): number => bottom - ((v - low) / (high - low)) * (bottom - MARGIN.top);
  const line = points.map((point) => `${x(point.t).toFixed(1)},${y(point.v).toFixed(1)}`).join(" ");

  const index = hovered === null ? null : Math.min(hovered, points.length - 1);
  const marked = index === null ? latest : points[index];
  const markedX = x(marked.t);

  const onPointerMove = (event: PointerEvent<SVGSVGElement>): void => {
    const pointer = event.clientX - event.currentTarget.getBoundingClientRect().left;
    setHovered(nearestIndex(times.map(x), pointer));
  };
  const onKeyDown = (event: KeyboardEvent): void => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const next = (index ?? points.length - 1) + (event.key === "ArrowLeft" ? -1 : 1);
    setHovered(Math.min(points.length - 1, Math.max(0, next)));
  };

  return (
    <div ref={frame}>
      <h3 className="mb-1 text-xs font-medium text-muted">{name}</h3>
      <div className="relative">
        <svg
          role="img"
          aria-label={`${name} from ${shortDate(start)} to ${shortDate(end)}: lowest ${integer(lowest)}, highest ${integer(highest)}, latest ${integer(latest.v)}`}
          tabIndex={0}
          width={width}
          height={HEIGHT}
          className="block max-w-full touch-pan-y"
          onPointerMove={onPointerMove}
          onPointerLeave={() => setHovered(null)}
          onFocus={() => setHovered(points.length - 1)}
          onBlur={() => setHovered(null)}
          onKeyDown={onKeyDown}
        >
          {ticks.map((tick) => (
            <g key={tick}>
              <line x1={MARGIN.left} x2={width - MARGIN.right} y1={y(tick)} y2={y(tick)} className="stroke-line" />
              <text x={MARGIN.left - 6} y={y(tick)} dy="0.32em" textAnchor="end" className="fill-muted text-[10px] tabular-nums">
                {compact(tick)}
              </text>
            </g>
          ))}
          <text x={MARGIN.left} y={HEIGHT - 6} className="fill-muted text-[10px]">
            {shortDate(start)}
          </text>
          <text x={width - MARGIN.right} y={HEIGHT - 6} textAnchor="end" className="fill-muted text-[10px]">
            {shortDate(end)}
          </text>
          {fromZero && <polygon points={`${x(start)},${bottom} ${line} ${x(end)},${bottom}`} className="fill-accent/10" />}
          <polyline
            points={line}
            fill="none"
            strokeWidth={2}
            strokeLinejoin="round"
            strokeLinecap="round"
            className="stroke-accent"
          />
          {index !== null && <line x1={markedX} x2={markedX} y1={MARGIN.top} y2={bottom} className="stroke-muted" />}
          <circle cx={markedX} cy={y(marked.v)} r={5} strokeWidth={2} className="fill-accent stroke-surface" />
        </svg>
        {index !== null && (
          <div
            className="pointer-events-none absolute top-0 rounded border border-line bg-raised px-2 py-1 text-xs whitespace-nowrap shadow-lg"
            style={markedX > width / 2 ? { right: width - markedX + 10 } : { left: markedX + 10 }}
          >
            <strong className="block font-semibold tabular-nums">{integer(marked.v)}</strong>
            <span className="text-muted">{shortDate(marked.t)}</span>
          </div>
        )}
      </div>
      <details className="mt-1 text-xs text-muted">
        <summary>Show recent values</summary>
        <table className="mt-1 w-full tabular-nums">
          <tbody>
            {points
              .slice(-TABLE_ROWS)
              .reverse()
              .map((point) => (
                <tr key={point.t} className="border-t border-line">
                  <td className="py-0.5">{shortDate(point.t)}</td>
                  <td className="text-right text-ink">{integer(point.v)}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}
