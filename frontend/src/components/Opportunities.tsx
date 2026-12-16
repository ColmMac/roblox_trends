import type { GapCell, GapsResponse } from "../api/types";
import { compact, integer } from "../lib/format";
import { GapMatrix } from "./GapMatrix";

const SHOWN_GAMES = 3;

interface OpportunitiesProps {
  data: GapsResponse;
  onSelect: (loop: string, theme: string) => void;
  onOpenGame: (id: number) => void;
}

interface CardProps extends Pick<OpportunitiesProps, "onSelect" | "onOpenGame"> {
  cell: GapCell;
  loop: string;
  theme: string;
}

function Card({ cell, loop, theme, onSelect, onOpenGame }: CardProps) {
  return (
    <li className="flex min-w-0 flex-col gap-3 rounded-lg border border-line bg-surface p-4">
      <div>
        <h3 className="font-semibold">
          {theme} <span className="font-normal text-muted">×</span> {loop}
        </h3>
        <p className="mt-1 text-2xl font-semibold">
          {compact(cell.avg_ccu)} <span className="text-sm font-normal text-muted">players per game</span>
        </p>
        <p className="text-xs text-muted">
          {integer(cell.game_count)} games share {compact(cell.total_ccu)} players. The largest holds{" "}
          {Math.round(cell.top_game_share * 100)}%.
        </p>
      </div>
      <ul className="space-y-1 text-sm">
        {cell.top_games.slice(0, SHOWN_GAMES).map((game) => (
          <li key={game.universe_id}>
            <button
              type="button"
              data-game-id={game.universe_id}
              className="flex w-full items-baseline gap-2 rounded px-1 py-0.5 text-left hover:bg-raised"
              onClick={() => onOpenGame(game.universe_id)}
            >
              <span className="min-w-0 flex-1 truncate">{game.title}</span>
              <span className="text-xs text-muted tabular-nums">{compact(game.ccu)}</span>
            </button>
          </li>
        ))}
      </ul>
      <button
        type="button"
        className="mt-auto self-start rounded border border-line px-3 py-1 text-sm hover:bg-raised"
        onClick={() => onSelect(cell.loop, cell.theme)}
      >
        Show all {integer(cell.game_count)} games
      </button>
    </li>
  );
}

export function Opportunities({ data, onSelect, onOpenGame }: OpportunitiesProps) {
  const loops = new Map(data.loops.map((loop) => [loop.id, loop.label]));
  const themes = new Map(data.themes.map((theme) => [theme.id, theme.label]));
  const cells = data.cells.filter((cell) => cell.is_opportunity); // the API sorts them, busiest first

  return (
    <>
      <section aria-labelledby="opportunities-title">
        <h2 id="opportunities-title" className="text-lg font-semibold">
          Busy niches with little competition
        </h2>
        <p className="mb-3 max-w-3xl text-sm text-muted">
          Combinations of theme and gameplay loop where 2 to 10 games draw well above the typical crowd, and no single
          game takes nearly all of it.
        </p>
        {cells.length === 0 ? (
          <p className="rounded-lg border border-line bg-surface p-8 text-center text-sm text-muted">
            No combination qualifies right now. The next update may change that.
          </p>
        ) : (
          <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {cells.map((cell) => (
              <Card
                key={`${cell.loop}|${cell.theme}`}
                cell={cell}
                loop={loops.get(cell.loop) ?? cell.loop}
                theme={themes.get(cell.theme) ?? cell.theme}
                onSelect={onSelect}
                onOpenGame={onOpenGame}
              />
            ))}
          </ul>
        )}
      </section>
      <GapMatrix data={data} onSelect={onSelect} />
    </>
  );
}
