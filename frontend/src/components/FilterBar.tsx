import { useEffect, useRef, useState } from "react";
import type { Filters, View, ViewCounts } from "../api/types";
import { CREATED_WINDOWS, LOOP_IDS, MAX_SEARCH_LENGTH, UPDATED_WINDOWS } from "../lib/filters";
import { integer } from "../lib/format";
import { LOOP_LABELS } from "./LoopTag";

const DEBOUNCE_MS = 250;
const VIEW_TABS: { view: View; label: string; hint: string }[] = [
  {
    view: "early_jumps",
    label: "Early Jumps",
    hint: "Growing at least 50% faster than the market, or unusually busy for how few visits they have.",
  },
  {
    view: "validated_traction",
    label: "Validated Traction",
    hint: "2,000 to 25,000 players, many favorites per visit and still growing. Provisional until there is enough history to measure growth.",
  },
  { view: "all", label: "All Games", hint: "Every game ever tracked, including ones recent updates no longer found." },
];
const LIKE_PRESETS = [75, 85];

const CONTROL = "rounded border border-line bg-bg px-2 py-1 text-sm";
const CHIP = "rounded-full border px-2.5 py-0.5 text-xs";
const CHIP_ON = "border-accent bg-accent/20 text-ink";
const CHIP_OFF = "border-line text-muted hover:text-ink";

/**
 * Local copy of an input's value, committed after a pause in typing. An external change to
 * `value`, or a new `resetKey`, discards the draft and any pending commit.
 */
function useDebouncedDraft(
  value: string,
  resetKey: number,
  commit: (draft: string) => void,
): [string, (draft: string) => void] {
  const [draft, setDraft] = useState(value);
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => {
    window.clearTimeout(timer.current);
    setDraft(value);
  }, [value, resetKey]);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const change = (next: string): void => {
    setDraft(next);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => commit(next), DEBOUNCE_MS);
  };
  return [draft, change];
}

/** null for a blank field, undefined for anything that is not a whole number of players. */
function parseCcu(text: string): number | null | undefined {
  if (text === "") return null;
  const value = Number(text);
  return Number.isSafeInteger(value) && value >= 0 ? value : undefined;
}

interface FilterBarProps {
  filters: Filters;
  counts: ViewCounts | undefined;
  themeLabel: string | null;
  resetKey: number;
  onChange: (patch: Partial<Filters>) => void;
  onReset: () => void;
}

export function FilterBar({ filters, counts, themeLabel, resetKey, onChange, onReset }: FilterBarProps) {
  const [open, setOpen] = useState(false); // small screens only; always shown on larger ones
  const active = [
    filters.minLikeRatio > 0,
    filters.createdWithinDays !== null,
    filters.updatedWithinDays !== null,
    filters.minCcu !== null || filters.maxCcu !== null,
    filters.loops.length > 0,
  ].filter(Boolean).length;
  const [search, setSearch] = useDebouncedDraft(filters.search, resetKey, (text) => onChange({ search: text }));
  const [like, setLike] = useDebouncedDraft(String(filters.minLikeRatio), resetKey, (text) => {
    const value = Number(text);
    if (Number.isFinite(value)) onChange({ minLikeRatio: Math.min(100, Math.max(0, value)) });
  });

  // Both bounds share one draft so that an inverted range is never sent to the API.
  const [range, setRange] = useDebouncedDraft(
    `${filters.minCcu ?? ""}|${filters.maxCcu ?? ""}`,
    resetKey,
    (text) => {
      const [minCcu, maxCcu] = text.split("|").map(parseCcu);
      if (minCcu === undefined || maxCcu === undefined) return;
      if (minCcu !== null && maxCcu !== null && minCcu > maxCcu) return;
      onChange({ minCcu, maxCcu });
    },
  );
  const [minText, maxText] = range.split("|");
  const inverted = minText !== "" && maxText !== "" && Number(minText) > Number(maxText);

  const toggleLoop = (loop: string): void => {
    const loops = filters.loops.includes(loop)
      ? filters.loops.filter((item) => item !== loop)
      : [...filters.loops, loop];
    onChange(loops.length === 0 ? { loops, loopMatch: "any" } : { loops });
  };

  return (
    <section aria-label="Filters" className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-3">
      <div className="flex flex-wrap items-center gap-1 border-b border-line pb-2">
        {VIEW_TABS.map(({ view, label }) => (
          <button
            key={view}
            type="button"
            aria-pressed={filters.view === view}
            className={`rounded px-3 py-1 text-sm ${
              filters.view === view ? "bg-accent/20 font-medium text-ink" : "text-muted hover:text-ink"
            }`}
            onClick={() => onChange({ view })}
          >
            {label}
            <span className="ml-1.5 text-xs text-muted tabular-nums">{counts ? integer(counts[view]) : "…"}</span>
          </button>
        ))}
        <div className="flex w-full items-center gap-2 md:ml-auto md:w-auto">
          <input
            type="search"
            placeholder="Search title or creator"
            aria-label="Search title or creator"
            maxLength={MAX_SEARCH_LENGTH}
            className={`${CONTROL} min-w-0 flex-1 md:w-64`}
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
          <button
            type="button"
            aria-expanded={open}
            className={`${CONTROL} hover:bg-raised md:hidden`}
            onClick={() => setOpen(!open)}
          >
            Filters{active > 0 && ` (${active})`}
          </button>
          <button type="button" className={`${CONTROL} hover:bg-raised`} onClick={onReset}>
            Reset
          </button>
        </div>
      </div>
      <p className="text-xs text-muted">{VIEW_TABS.find(({ view }) => view === filters.view)?.hint}</p>

      <div className={`${open ? "flex" : "hidden"} flex-wrap items-center gap-x-6 gap-y-2 text-sm md:flex`}>
        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor="like-ratio" className="text-muted">
            Like Ratio ≥
          </label>
          <input
            type="range"
            min={0}
            max={100}
            step={1}
            aria-label="Minimum like ratio slider"
            className="w-32 accent-accent"
            value={like === "" ? 0 : like}
            onChange={(event) => setLike(event.target.value)}
          />
          <input
            id="like-ratio"
            type="number"
            min={0}
            max={100}
            className={`${CONTROL} w-16 tabular-nums`}
            value={like}
            onChange={(event) => {
              if (!event.target.validity.badInput) setLike(event.target.value);
            }}
          />
          {LIKE_PRESETS.map((preset) => (
            <button
              key={preset}
              type="button"
              aria-pressed={filters.minLikeRatio === preset}
              className={`${CHIP} ${filters.minLikeRatio === preset ? CHIP_ON : CHIP_OFF}`}
              onClick={() => onChange({ minLikeRatio: preset })}
            >
              {preset}%
            </button>
          ))}
        </div>

        <label className="flex items-center gap-2">
          <span className="text-muted">Game Age</span>
          <select
            className={CONTROL}
            value={filters.createdWithinDays ?? ""}
            onChange={(event) =>
              onChange({
                createdWithinDays: CREATED_WINDOWS.find((days) => String(days) === event.target.value) ?? null,
              })
            }
          >
            {CREATED_WINDOWS.map((days) => (
              <option key={days} value={days}>
                {days} days
              </option>
            ))}
            <option value="">All Time</option>
          </select>
        </label>

        <label className="flex items-center gap-2">
          <span className="text-muted">Last Updated</span>
          <select
            className={CONTROL}
            value={filters.updatedWithinDays ?? ""}
            onChange={(event) =>
              onChange({
                updatedWithinDays: UPDATED_WINDOWS.find((days) => String(days) === event.target.value) ?? null,
              })
            }
          >
            <option value="">Any</option>
            {UPDATED_WINDOWS.map((days) => (
              <option key={days} value={days}>
                {days} days
              </option>
            ))}
          </select>
        </label>

        <div className="flex flex-wrap items-center gap-2">
          <span className="text-muted">CCU</span>
          <input
            type="number"
            min={0}
            placeholder="min"
            aria-label="Minimum CCU"
            aria-invalid={inverted}
            className={`${CONTROL} w-24 tabular-nums`}
            value={minText}
            onChange={(event) => setRange(`${event.target.value}|${maxText}`)}
          />
          <span className="text-muted">to</span>
          <input
            type="number"
            min={0}
            placeholder="max"
            aria-label="Maximum CCU"
            aria-invalid={inverted}
            className={`${CONTROL} w-24 tabular-nums`}
            value={maxText}
            onChange={(event) => setRange(`${minText}|${event.target.value}`)}
          />
          {inverted && (
            <span role="alert" className="text-xs text-ink">
              Min CCU is above max CCU
            </span>
          )}
        </div>
      </div>

      <div className={`${open || themeLabel !== null ? "flex" : "hidden"} flex-wrap items-center gap-1.5 md:flex`}>
        {LOOP_IDS.map((loop) => (
          <button
            key={loop}
            type="button"
            aria-pressed={filters.loops.includes(loop)}
            className={`${CHIP} ${filters.loops.includes(loop) ? CHIP_ON : CHIP_OFF}`}
            onClick={() => toggleLoop(loop)}
          >
            {LOOP_LABELS[loop]}
          </button>
        ))}
        {filters.loops.length > 0 && (
          <label className="ml-2 flex items-center gap-1.5 text-xs text-muted">
            <input
              type="checkbox"
              className="accent-accent"
              checked={filters.loopMatch === "primary"}
              onChange={(event) => onChange({ loopMatch: event.target.checked ? "primary" : "any" })}
            />
            Primary loop only
          </label>
        )}
        {themeLabel !== null && (
          <button
            type="button"
            className={`${CHIP} ${CHIP_ON} ml-2`}
            aria-label={`Remove theme filter ${themeLabel}`}
            onClick={() => onChange({ theme: null })}
          >
            Theme: {themeLabel} ✕
          </button>
        )}
      </div>
    </section>
  );
}
