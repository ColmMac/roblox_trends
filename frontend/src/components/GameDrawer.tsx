import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useEffect, useRef } from "react";
import { getGame, getHistory } from "../api/client";
import type { GameDetail, Growth, HistoryPoint } from "../api/types";
import { age, compact, dateTime, integer, pct, ratio, relativeTime } from "../lib/format";
import { GameIcon } from "./GameIcon";
import { growthColor } from "./GameTable";
import { HistoryChart } from "./HistoryChart";
import { LoopTag } from "./LoopTag";

const FOCUSABLE = 'a[href], button:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';

function History({ points }: { points: HistoryPoint[] }) {
  const series = (pick: (point: HistoryPoint) => number) =>
    points.map((point) => ({ t: Date.parse(point.timestamp), v: pick(point) }));
  return (
    <>
      <HistoryChart name="Players online" points={series((point) => point.ccu)} fromZero />
      <HistoryChart name="Total visits" points={series((point) => point.visits)} fromZero={false} />
    </>
  );
}

function GrowthValue({ growth }: { growth: Growth | null }) {
  if (!growth) return <>–</>;
  return (
    <>
      <span className={growthColor(growth.adjusted_pct)}>{pct(growth.adjusted_pct, true)}</span>
      <span className="block text-xs text-muted">
        raw {pct(growth.pct, true)} from {integer(growth.baseline_ccu)}, {age(growth.baseline_at)} ago
      </span>
    </>
  );
}

function Metric({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="rounded border border-line p-2">
      <dt className="text-xs text-muted">{name}</dt>
      <dd className="tabular-nums">{children}</dd>
    </div>
  );
}

function slope(value: number | null): string {
  if (value === null) return "–";
  const rounded = Math.round(value);
  const sign = rounded > 0 ? "+" : rounded < 0 ? "−" : "";
  return `${sign}${integer(Math.abs(rounded))} CCU/h`;
}

function Details({ game, themeLabel }: { game: GameDetail; themeLabel: (id: string) => string }) {
  return (
    <>
      <p className="text-sm text-muted">
        Created {age(game.created_at)} ago · updated {relativeTime(game.updated_at)}
        {!game.is_current && ` · not found by recent updates, figures are from ${dateTime(game.captured_at)}`}
      </p>
      <div className="flex flex-wrap gap-1.5">
        {(game.loops.length > 0 ? game.loops : [game.primary_loop]).map((loop) => (
          <LoopTag key={loop} loop={loop} />
        ))}
        {game.themes.map((theme) => (
          <span key={theme} className="rounded border border-line px-1.5 text-xs leading-5">
            {themeLabel(theme)}
          </span>
        ))}
      </div>
      <dl className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-3">
        <Metric name="Players online">{integer(game.ccu)}</Metric>
        <Metric name="Breakout score">{game.breakout_score.toFixed(1)}</Metric>
        <Metric name="Visits">{compact(game.visits)}</Metric>
        <Metric name="CCU/Visits">{ratio(game.ccu_per_visit)}</Metric>
        <Metric name="Favorites/Visits">{ratio(game.favorites_per_visit)}</Metric>
        <Metric name="Like %">{pct(game.like_ratio)}</Metric>
        <Metric name="24h growth">
          <GrowthValue growth={game.growth_24h} />
        </Metric>
        <Metric name="72h growth">
          <GrowthValue growth={game.growth_72h} />
        </Metric>
        <Metric name="Slope per hour">
          <span className={game.ccu_slope_per_hour === null ? "" : growthColor(game.ccu_slope_per_hour)}>
            {slope(game.ccu_slope_per_hour)}
          </span>
        </Metric>
      </dl>
    </>
  );
}

interface GameDrawerProps {
  id: number;
  themeLabel: (id: string) => string;
  onClose: () => void;
}

export function GameDrawer({ id, themeLabel, onClose }: GameDrawerProps) {
  const game = useQuery({ queryKey: ["game", id], queryFn: ({ signal }) => getGame(id, signal) });
  const history = useQuery({ queryKey: ["history", id], queryFn: ({ signal }) => getHistory(id, signal) });
  const panel = useRef<HTMLDivElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);

  useEffect(() => closeButton.current?.focus(), []);

  // The page behind must not scroll along.
  useEffect(() => {
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = "";
    };
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") {
        onClose();
        return;
      }
      if (event.key !== "Tab" || !panel.current) return;
      // Keep keyboard focus inside the dialog.
      const items = panel.current.querySelectorAll<HTMLElement>(FOCUSABLE);
      const first = items[0];
      const last = items[items.length - 1];
      const inside = panel.current.contains(document.activeElement);
      if (event.shiftKey && (!inside || document.activeElement === first)) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && (!inside || document.activeElement === last)) {
        event.preventDefault();
        first?.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  const error = game.error ?? history.error;

  return (
    <div className="fixed inset-0 z-40">
      <div className="absolute inset-0 bg-black/60" onClick={onClose} aria-hidden="true" />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby="drawer-title"
        className="absolute inset-y-0 right-0 flex w-full max-w-lg animate-slide-in flex-col border-l border-line bg-surface motion-reduce:animate-none"
      >
        <div className="flex items-start gap-3 border-b border-line p-4">
          {game.data && <GameIcon url={game.data.icon_url} title={game.data.title} className="size-14" />}
          <div className="min-w-0 flex-1">
            <h2 id="drawer-title" className="text-lg font-semibold break-words">
              {game.data?.title ?? "Game details"}
            </h2>
            {game.data && (
              <p className="text-sm text-muted">
                by {game.data.creator_name || "unknown creator"}
                {game.data.creator_type && ` (${game.data.creator_type.toLowerCase()})`}
              </p>
            )}
          </div>
          <button
            ref={closeButton}
            type="button"
            aria-label="Close"
            className="rounded border border-line px-2 py-0.5 hover:bg-raised"
            onClick={onClose}
          >
            ✕
          </button>
        </div>
        <div className="flex-1 space-y-4 overflow-y-auto overscroll-contain p-4">
          {error && (
            <p role="alert" className="text-sm">
              Could not load this game: {error.message}{" "}
              <button
                type="button"
                className="text-accent underline"
                onClick={() => {
                  void game.refetch();
                  void history.refetch();
                }}
              >
                Retry
              </button>
            </p>
          )}
          {!error && (game.isPending || history.isPending) && <p className="text-sm text-muted">Loading…</p>}
          {game.data && (
            <>
              <Details game={game.data} themeLabel={themeLabel} />
              <a
                href={game.data.roblox_url}
                target="_blank"
                rel="noreferrer"
                className="inline-block rounded bg-accent px-3 py-1.5 text-sm font-medium text-bg"
              >
                Open on Roblox
              </a>
            </>
          )}
          {history.data && <History points={history.data.points} />}
          {game.data && (
            <div>
                <h3 className="mb-1 text-xs font-medium text-muted">Description</h3>
                {/* Roblox text is untrusted: rendered as a text node only. */}
                <p className="text-sm break-words whitespace-pre-wrap">{game.data.description || "No description."}</p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
