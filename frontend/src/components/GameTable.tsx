import type { Filters, GameRow, Growth, SortKey, View } from "../api/types";
import { PAGE_SIZE } from "../lib/filters";
import { age, compact, dateTime, integer, pct, ratio, relativeTime } from "../lib/format";
import { GameIcon } from "./GameIcon";
import { LoopTag } from "./LoopTag";

interface Column {
  label: string;
  sort: SortKey | null;
  numeric: boolean;
  show: string; // hides the column on screens too narrow for it
  hint?: string;
}

const SM = "hidden sm:table-cell";
const MD = "hidden md:table-cell";
const LG = "hidden lg:table-cell";
const XL = "hidden xl:table-cell";

const COLUMNS: Column[] = [
  { label: "Game", sort: "title", numeric: false, show: "" },
  { label: "Loop", sort: null, numeric: false, show: LG, hint: "Main gameplay loop" },
  { label: "CCU", sort: "ccu", numeric: true, show: "", hint: "Players online at the last update" },
  {
    label: "Growth",
    sort: "growth",
    numeric: true,
    show: SM,
    hint: "Player growth relative to the whole market, over 24 or 72 hours, whichever is higher",
  },
  { label: "Score", sort: "breakout_score", numeric: true, show: "", hint: "Breakout score, 0 to 100" },
  { label: "Like %", sort: "like_ratio", numeric: true, show: MD, hint: "Likes as a share of all votes" },
  { label: "CCU/Visits", sort: "ccu_per_visit", numeric: true, show: XL, hint: "High when a game is busy for its size" },
  { label: "Favs/Visits", sort: "favorites_per_visit", numeric: true, show: XL, hint: "High when players mean to return" },
  { label: "Visits", sort: "visits", numeric: true, show: LG, hint: "All-time visits" },
  { label: "Age", sort: "created_at", numeric: true, show: MD, hint: "Time since the game was created" },
  { label: "Updated", sort: "updated_at", numeric: true, show: XL, hint: "Last update by the developer" },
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
      <span className="rounded border border-accent/50 px-1 text-[10px] font-semibold text-accent" title="Newly tracked. Growth appears after the next update.">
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

/** What the current view does not already say about the game. */
function remarks(game: GameRow, view: View, now: number): string {
  if (!game.is_current) return ` · last seen ${relativeTime(game.captured_at, now)}`;
  const found: string[] = [];
  if (view !== "early_jumps" && game.is_early_jump) found.push("early jump");
  if (view !== "validated_traction" && game.is_validated_traction) found.push("traction");
  if (view === "validated_traction" && game.traction_provisional) found.push("provisional");
  return found.map((text) => ` · ${text}`).join("");
}

function ariaSort(column: Column, filters: Filters): "ascending" | "descending" | undefined {
  if (column.sort !== filters.sort) return undefined;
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
      <div className={stale ? "opacity-60" : ""} aria-busy={stale}>
        <table className="w-full border-collapse text-sm">
          <thead>
            <tr>
              {COLUMNS.map((column) => {
                const direction = ariaSort(column, filters);
                return (
                  <th
                    key={column.label}
                    scope="col"
                    aria-sort={direction}
                    title={column.hint}
                    className={`sticky top-0 z-10 border-b border-line bg-raised px-2 py-2 text-xs font-medium whitespace-nowrap text-muted ${
                      column.numeric ? "text-right" : "text-left"
                    } ${column.show}`}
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
                className="h-13 cursor-pointer border-b border-line/60 hover:bg-raised focus-visible:bg-raised"
                onClick={() => onSelect(game.universe_id)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") onSelect(game.universe_id);
                }}
              >
                {/* max-w-0 with w-full: takes the remaining width, and truncates instead of growing. */}
                <td className="w-full max-w-0 px-2">
                  <div className="flex items-center gap-3">
                    <GameIcon url={game.icon_url} title={game.title} className="size-9" />
                    <div className="min-w-0">
                      <div className="truncate font-medium" title={game.title}>
                        {game.title}
                      </div>
                      <div className="truncate text-xs text-muted">
                        {game.creator_name}
                        {remarks(game, filters.view, now)}
                      </div>
                    </div>
                  </div>
                </td>
                <td className={`px-2 ${LG}`}>
                  <LoopTag loop={game.primary_loop} />
                </td>
                <td className="px-2 text-right" title={integer(game.ccu)}>
                  {compact(game.ccu)}
                </td>
                <td className={`px-2 text-right ${SM}`}>
                  <GrowthCell game={game} />
                </td>
                <td className="px-2 text-right font-semibold">{game.breakout_score.toFixed(1)}</td>
                <td className={`px-2 text-right ${MD}`}>{pct(game.like_ratio)}</td>
                <td className={`px-2 text-right ${XL}`}>{ratio(game.ccu_per_visit)}</td>
                <td className={`px-2 text-right ${XL}`}>{ratio(game.favorites_per_visit)}</td>
                <td className={`px-2 text-right ${LG}`}>{compact(game.visits)}</td>
                <td className={`px-2 text-right ${MD}`} title={dateTime(game.created_at)}>
                  {age(game.created_at, now)}
                </td>
                <td className={`px-2 text-right whitespace-nowrap ${XL}`} title={dateTime(game.updated_at)}>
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
