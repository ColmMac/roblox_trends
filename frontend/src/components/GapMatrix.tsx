import { useState } from "react";
import type { GapCell, GapsResponse } from "../api/types";
import { compact, integer } from "../lib/format";

interface GapMatrixProps {
  data: GapsResponse | undefined;
  error: Error | null;
  onRetry: () => void;
  onSelect: (loop: string, theme: string) => void;
}

function tooltip(cell: GapCell): string {
  const games = cell.top_games.map((game) => `${game.title} (${integer(game.ccu)})`);
  return [`Median CCU ${compact(cell.median_ccu)}`, ...games].join("\n");
}

function Matrix({ data, trendingOnly, onSelect }: { data: GapsResponse; trendingOnly: boolean } & Pick<GapMatrixProps, "onSelect">) {
  const themes = data.themes.filter((theme) => !trendingOnly || theme.is_trending);
  if (themes.length === 0) {
    return (
      <p className="p-3 text-sm text-muted">
        {data.themes.length === 0
          ? "No themes yet. They appear once games have been polled."
          : "No themes are trending right now. Switch to All themes."}
      </p>
    );
  }

  const cells = new Map(data.cells.map((cell) => [`${cell.loop}|${cell.theme}`, cell]));
  const shown = new Set(themes.map((theme) => theme.id));
  const logs = data.cells.filter((cell) => shown.has(cell.theme)).map((cell) => Math.log(Math.max(cell.avg_ccu, 1)));
  const low = Math.min(...logs);
  const span = Math.max(...logs) - low;
  const opacity = (cell: GapCell): number => {
    const level = span > 0 ? (Math.log(Math.max(cell.avg_ccu, 1)) - low) / span : 0.5;
    return 0.06 + 0.42 * level;
  };

  return (
    <div className="max-h-[60vh] overflow-auto">
      <table className="border-separate border-spacing-1 text-sm">
        <thead>
          <tr>
            <th className="sticky top-0 left-0 z-20 bg-surface" />
            {themes.map((theme) => (
              <th
                key={theme.id}
                scope="col"
                className="sticky top-0 z-10 min-w-28 bg-surface px-1 py-1 text-xs font-medium text-muted"
                title={`${theme.rising_count} rising of ${theme.total_count} games, lift ${theme.lift.toFixed(2)}`}
              >
                {theme.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.loops.map((loop) => (
            <tr key={loop.id}>
              <th
                scope="row"
                className="sticky left-0 z-10 bg-surface px-2 text-left text-xs font-medium whitespace-nowrap text-muted"
              >
                {loop.label}
              </th>
              {themes.map((theme) => {
                const cell = cells.get(`${loop.id}|${theme.id}`);
                if (!cell) {
                  return (
                    <td key={theme.id} className="rounded text-center text-line">
                      ·
                    </td>
                  );
                }
                return (
                  <td key={theme.id} className="h-16 p-0">
                    <button
                      type="button"
                      className={`h-full w-full rounded px-2 py-1 text-center ${
                        cell.is_opportunity ? "outline-2 -outline-offset-2 outline-ink" : "hover:outline-1 hover:outline-accent"
                      }`}
                      style={{
                        backgroundColor: `color-mix(in srgb, var(--color-accent) ${Math.round(opacity(cell) * 100)}%, transparent)`,
                      }}
                      title={tooltip(cell)}
                      onClick={() => onSelect(loop.id, theme.id)}
                    >
                      <span className="block text-base font-semibold tabular-nums">{compact(cell.avg_ccu)}</span>
                      <span className="block text-[11px] whitespace-nowrap tabular-nums">
                        {integer(cell.game_count)} {cell.game_count === 1 ? "game" : "games"} · {compact(cell.total_ccu)}
                      </span>
                      {cell.is_opportunity && (
                        <span className="block text-[10px] font-semibold tracking-wide uppercase">Opportunity</span>
                      )}
                    </button>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function GapMatrix({ data, error, onRetry, onSelect }: GapMatrixProps) {
  const [open, setOpen] = useState(true);
  const [trendingOnly, setTrendingOnly] = useState(true);

  return (
    <section aria-label="Gap matrix" className="rounded-lg border border-line bg-surface">
      <div className="flex flex-wrap items-center gap-3 px-3 py-2">
        <button type="button" aria-expanded={open} className="text-sm font-semibold" onClick={() => setOpen(!open)}>
          <span aria-hidden="true">{open ? "▾" : "▸"}</span> Gap Matrix
        </button>
        <span className="text-xs text-muted">
          Average CCU per loop × theme
          {data && ` · ${integer(data.unclassified_game_count)} unclassified games not shown`}
        </span>
        {open && (
          <div role="group" aria-label="Themes shown" className="ml-auto flex gap-1 text-xs">
            {[true, false].map((value) => (
              <button
                key={String(value)}
                type="button"
                aria-pressed={trendingOnly === value}
                className={`rounded px-2 py-0.5 ${trendingOnly === value ? "bg-accent/20" : "text-muted hover:text-ink"}`}
                onClick={() => setTrendingOnly(value)}
              >
                {value ? "Trending only" : "All themes"}
              </button>
            ))}
          </div>
        )}
      </div>
      {open && (
        <div className="border-t border-line p-1">
          {error && (
            <p role="alert" className="p-2 text-sm">
              Could not load the gap matrix: {error.message}{" "}
              <button type="button" className="text-accent underline" onClick={onRetry}>
                Retry
              </button>
            </p>
          )}
          {data ? (
            <Matrix data={data} trendingOnly={trendingOnly} onSelect={onSelect} />
          ) : (
            !error && <p className="p-3 text-sm text-muted">Loading…</p>
          )}
        </div>
      )}
    </section>
  );
}
