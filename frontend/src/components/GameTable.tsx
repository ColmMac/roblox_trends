import type { Filters, GameRow, Growth, SortKey } from "../api/types";
import { PAGE_SIZE } from "../lib/filters";
import { age, compact, dateTime, integer, pct, ratio, relativeTime } from "../lib/format";
import { LoopTag } from "./LoopTag";

interface Column {
  label: string;
  sort: SortKey | null;
  numeric: boolean;
}

const COLUMNS: Column[] = [
  { label: "Title", sort: "title", numeric: false },
  { label: "Loop", sort: null, numeric: false },
  { label: "CCU", sort: "ccu", numeric: true },
  { label: "Growth", sort: "growth_72h", numeric: true },
  { label: "Score", sort: "breakout_score", numeric: true },
  { label: "Like %", sort: "like_ratio", numeric: true },
  { label: "CCU/Visits", sort: "ccu_per_visit", numeric: true },
  { label: "Favs/Visits", sort: "favorites_per_visit", numeric: true },
  { label: "Visits", sort: "visits", numeric: true },
  { label: "Age", sort: "created_at", numeric: true },
  { label: "Updated", sort: "updated_at", numeric: true },
];

export function growthColor(value: number): string {
  if (Number(value.toFixed(1)) === 0) return "";
  return value > 0 ? "text-up" : "text-down";
}

function growthTooltip(window: string, growth: Growth): string {
  return `${window} window: raw ${pct(growth.pct, true)} from ${integer(growth.baseline_ccu)} CCU at ${dateTime(
    growth.baseline_at,
  )}`;
}

/** The window with the highest market-adjusted growth. */
function GrowthCell({ game }: { game: GameRow }) {
  if (game.is_cold_start) {
    return (
      <span className="rounded border border-accent/50 px-1 text-[10px] font-semibold text-accent" title="Not enough history yet">
        NEW
      </span>
    );
  }
  const windows = (
    [
      ["24h", game.growth_24h],
      ["72h", game.growth_72h],
    ] as const
  ).flatMap(([name, growth]) => (growth ? [{ name, growth }] : []));
  if (windows.length === 0) return <>–</>;
  const best = windows.reduce((a, b) => (b.growth.adjusted_pct > a.growth.adjusted_pct ? b : a));
  return (
    <span className={growthColor(best.growth.adjusted_pct)} title={growthTooltip(best.name, best.growth)}>
      {pct(best.growth.adjusted_pct, true)}
    </span>
  );
}

function ariaSort(column: Column, filters: Filters): "ascending" | "descending" | undefined {
  const active = column.sort === filters.sort || (column.sort === "growth_72h" && filters.sort === "growth_24h");
  if (!active) return undefined;
  // Age is sorted by creation time, so its displayed values run the opposite way.
  const ascending = (filters.order === "asc") !== (column.sort === "created_at");
  return ascending ? "ascending" : "descending";
}

interface GameTableProps {
  games: GameRow[];
  total: number;
  filters: Filters;
  stale: boolean;
  onChange: (patch: Partial<Filters>) => void;
  onPage: (offset: number) => void;
  onSelect: (id: number) => void;
}

export function GameTable({ games, total, filters, stale, onChange, onPage, onSelect }: GameTableProps) {
  const sortBy = (sort: SortKey): void => {
    if (filters.sort === sort) onChange({ order: filters.order === "asc" ? "desc" : "asc" });
    else onChange({ sort, order: sort === "title" ? "asc" : "desc" });
  };
  const now = Date.now();
  const first = games.length === 0 ? 0 : filters.offset + 1;

  return (
    <div className="rounded-lg border border-line bg-surface">
      <div className={`max-h-[75vh] overflow-auto ${stale ? "opacity-60" : ""}`} aria-busy={stale}>
        <table className="w-full min-w-[1100px] border-collapse text-sm">
          <thead>
            <tr>
              {COLUMNS.map((column) => {
                const direction = ariaSort(column, filters);
                return (
                  <th
                    key={column.label}
                    scope="col"
                    aria-sort={direction}
                    className={`sticky top-0 z-10 border-b border-line bg-raised px-2 py-2 text-xs font-medium whitespace-nowrap text-muted ${
                      column.numeric ? "text-right" : "text-left"
                    }`}
                  >
                    {column.sort === null ? (
                      column.label
                    ) : (
                      <button
                        type="button"
                        className={`hover:text-ink ${direction ? "text-ink" : ""}`}
                        onClick={() => sortBy(column.sort as SortKey)}
                      >
                        {column.label}
                        {direction && <span aria-hidden="true">{direction === "ascending" ? " ↑" : " ↓"}</span>}
                      </button>
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {games.map((game) => (
              <tr
                key={game.universe_id}
                data-game-id={game.universe_id}
                tabIndex={0}
                className="h-9 cursor-pointer border-b border-line/60 hover:bg-raised focus-visible:bg-raised"
                onClick={() => onSelect(game.universe_id)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") onSelect(game.universe_id);
                }}
              >
                <td className="max-w-md px-2">
                  <div className="flex items-baseline gap-2 whitespace-nowrap">
                    <span className="truncate font-medium" title={game.title}>
                      {game.title}
                    </span>
                    <span className="max-w-32 shrink-0 truncate text-xs text-muted">{game.creator_name}</span>
                    {game.is_validated_traction && game.traction_provisional && (
                      <span className="shrink-0 rounded border border-line px-1 text-[10px] text-muted">
                        provisional
                      </span>
                    )}
                  </div>
                </td>
                <td className="px-2">
                  <LoopTag loop={game.primary_loop} />
                </td>
                <td className="px-2 text-right" title={integer(game.ccu)}>
                  {compact(game.ccu)}
                </td>
                <td className="px-2 text-right">
                  <GrowthCell game={game} />
                </td>
                <td className="px-2 text-right font-medium">{game.breakout_score.toFixed(1)}</td>
                <td className="px-2 text-right">{pct(game.like_ratio)}</td>
                <td className="px-2 text-right">{ratio(game.ccu_per_visit)}</td>
                <td className="px-2 text-right">{ratio(game.favorites_per_visit)}</td>
                <td className="px-2 text-right">{compact(game.visits)}</td>
                <td className="px-2 text-right" title={dateTime(game.created_at)}>
                  {age(game.created_at, now)}
                </td>
                <td className="px-2 text-right whitespace-nowrap" title={dateTime(game.updated_at)}>
                  {relativeTime(game.updated_at, now)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <nav aria-label="Pagination" className="flex items-center justify-end gap-3 px-3 py-2 text-sm">
        <span className="text-muted tabular-nums">
          {integer(first)}–{integer(filters.offset + games.length)} of {integer(total)}
        </span>
        <button
          type="button"
          className="rounded border border-line px-2 py-0.5 disabled:opacity-40"
          disabled={filters.offset === 0}
          onClick={() => onPage(Math.max(0, filters.offset - PAGE_SIZE))}
        >
          Previous
        </button>
        <button
          type="button"
          className="rounded border border-line px-2 py-0.5 disabled:opacity-40"
          disabled={filters.offset + PAGE_SIZE >= total}
          onClick={() => onPage(filters.offset + PAGE_SIZE)}
        >
          Next
        </button>
      </nav>
    </div>
  );
}
