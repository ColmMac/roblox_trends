import { keepPreviousData, type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { getGames, getGaps, getStatus } from "./api/client";
import type { Filters, RefreshStatus } from "./api/types";
import { FilterBar } from "./components/FilterBar";
import { GameDrawer } from "./components/GameDrawer";
import { GameTable } from "./components/GameTable";
import { Header, type Page } from "./components/Header";
import { Opportunities } from "./components/Opportunities";
import { DEFAULT_FILTERS, filtersFromSearch, toQueryString } from "./lib/filters";

const STATUS_RUNNING_MS = 3_000;
const STATUS_IDLE_MS = 60_000;
const DATA_RUNNING_MS = 10_000;

/** A data response may show that it started a poll before the status query has noticed. */
function noticeState(queryClient: QueryClient, refresh: RefreshStatus): void {
  const known = queryClient.getQueryData<RefreshStatus>(["status"]);
  if (known?.state !== refresh.state) void queryClient.invalidateQueries({ queryKey: ["status"] });
}

function pageFromHash(): Page {
  return window.location.hash === "#opportunities" ? "opportunities" : "games";
}

export function App() {
  const queryClient = useQueryClient();
  const [filters, setFilters] = useState<Filters>(() => filtersFromSearch(window.location.search));
  const [resetKey, setResetKey] = useState(0);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [page, setPage] = useState<Page>(pageFromHash);
  const tableRef = useRef<HTMLDivElement>(null);
  const lastSelected = useRef<number | null>(null);

  useEffect(() => {
    const query = toQueryString(filters);
    const { pathname, hash } = window.location;
    window.history.replaceState(null, "", `${pathname}${query ? `?${query}` : ""}${hash}`);
  }, [filters]);

  useEffect(() => {
    const onHashChange = (): void => {
      setPage(pageFromHash());
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const status = useQuery({
    queryKey: ["status"],
    queryFn: ({ signal }) => getStatus(signal),
    refetchInterval: (query) => (query.state.data?.state === "running" ? STATUS_RUNNING_MS : STATUS_IDLE_MS),
  });
  const running = status.data?.state === "running";

  const games = useQuery({
    queryKey: ["games", toQueryString(filters)],
    queryFn: async ({ signal }) => {
      const response = await getGames(filters, signal);
      noticeState(queryClient, response.refresh);
      return response;
    },
    placeholderData: keepPreviousData,
    refetchInterval: running ? DATA_RUNNING_MS : false,
  });
  const gaps = useQuery({
    queryKey: ["gaps"],
    queryFn: async ({ signal }) => {
      const response = await getGaps(signal);
      noticeState(queryClient, response.refresh);
      return response;
    },
    refetchInterval: running ? DATA_RUNNING_MS : false,
  });

  // Refetch once when a poll ends, including one that ran entirely between two status checks.
  const previous = useRef<RefreshStatus | undefined>(undefined);
  useEffect(() => {
    const before = previous.current;
    const after = status.data;
    previous.current = after;
    if (!before || !after) return;
    const finished = before.state === "running" && after.state === "idle";
    if (finished || before.last_success_at !== after.last_success_at) {
      for (const key of ["games", "gaps", "game", "history"]) {
        void queryClient.invalidateQueries({ queryKey: [key] });
      }
    }
  }, [status.data, queryClient]);

  /** Every filter change goes back to the first page. */
  const changeFilters = useCallback((patch: Partial<Filters>) => {
    setFilters((current) => ({ ...current, ...patch, offset: 0 }));
  }, []);
  const changePage = useCallback((offset: number) => {
    setFilters((current) => ({ ...current, offset }));
    tableRef.current?.scrollIntoView({ block: "start" });
  }, []);
  const resetFilters = useCallback(() => {
    setFilters(DEFAULT_FILTERS);
    setResetKey((key) => key + 1);
  }, []);

  const selectCell = useCallback((loop: string, theme: string) => {
    setFilters({ ...DEFAULT_FILTERS, view: "all", loops: [loop], loopMatch: "primary", theme, minCcu: 10 });
    setResetKey((key) => key + 1);
    window.location.hash = "games";
  }, []);

  const openGame = useCallback((id: number) => {
    lastSelected.current = id;
    setSelectedId(id);
  }, []);
  const closeGame = useCallback(() => setSelectedId(null), []);

  // Return focus to the row that opened the drawer.
  useEffect(() => {
    if (selectedId !== null || lastSelected.current === null) return;
    const row = document.querySelector<HTMLElement>(`[data-game-id="${lastSelected.current}"]`);
    (row ?? tableRef.current)?.focus();
    lastSelected.current = null;
  }, [selectedId]);

  const themeLabel = useCallback(
    (id: string) => gaps.data?.themes.find((theme) => theme.id === id)?.label ?? id.replace(/^kw:/, ""),
    [gaps.data],
  );

  const data = games.data;
  const refresh = status.data ?? data?.refresh;

  return (
    <div className="min-h-screen">
      <Header status={refresh} page={page} />
      <main className="mx-auto max-w-[1600px] space-y-4 p-3 md:p-4">
        {page === "opportunities" && gaps.error && (
          <Notice>
            Could not load the opportunities: {gaps.error.message}{" "}
            <button type="button" className="text-accent underline" onClick={() => void gaps.refetch()}>
              Retry
            </button>
          </Notice>
        )}
        {page === "opportunities" && !gaps.data && !gaps.error && <Notice>Loading…</Notice>}
        {page === "opportunities" && gaps.data && (
          <Opportunities data={gaps.data} onSelect={selectCell} onOpenGame={openGame} />
        )}
        {page === "games" && (
          <>
            <FilterBar
              filters={filters}
              counts={data?.view_counts}
              themeLabel={filters.theme === null ? null : themeLabel(filters.theme)}
              resetKey={resetKey}
              onChange={changeFilters}
              onReset={resetFilters}
            />
            <div ref={tableRef} tabIndex={-1} className="scroll-mt-3 space-y-3">
              {games.error && (
                <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-raised p-3 text-sm">
                  <span>Could not load games: {games.error.message}</span>
                  <button
                    type="button"
                    className="rounded bg-accent px-3 py-1 font-medium text-bg"
                    onClick={() => {
                      void games.refetch();
                      void status.refetch();
                      void gaps.refetch();
                    }}
                  >
                    Retry
                  </button>
                </div>
              )}
              {!data && !games.error && <Notice>Loading…</Notice>}
              {data && data.items.length === 0 && (
                <EmptyState
                  firstPoll={data.view_counts.all === 0 && refresh?.last_success_at === null}
                  running={refresh?.state === "running"}
                  pastEnd={data.total > 0}
                  onFirstPage={() => changePage(0)}
                  onReset={resetFilters}
                  filtered={toQueryString(filters) !== ""}
                />
              )}
              {data && data.items.length > 0 && (
                <GameTable
                  games={data.items}
                  total={data.total}
                  filters={filters}
                  stale={games.isPlaceholderData}
                  onChange={changeFilters}
                  onPage={changePage}
                  onSelect={openGame}
                />
              )}
            </div>
          </>
        )}
      </main>
      {selectedId !== null && <GameDrawer id={selectedId} themeLabel={themeLabel} onClose={closeGame} />}
    </div>
  );
}

function Notice({ children }: { children: React.ReactNode }) {
  return <div className="rounded-lg border border-line bg-surface p-8 text-center text-sm text-muted">{children}</div>;
}

interface EmptyStateProps {
  firstPoll: boolean;
  running: boolean;
  pastEnd: boolean;
  filtered: boolean;
  onFirstPage: () => void;
  onReset: () => void;
}

function EmptyState({ firstPoll, running, pastEnd, filtered, onFirstPage, onReset }: EmptyStateProps) {
  const link = "ml-2 rounded border border-line px-3 py-1 text-ink hover:bg-raised";
  if (firstPoll && running) return <Notice>First update in progress. Games appear as they arrive.</Notice>;
  if (firstPoll && !filtered) return <Notice>No data yet. Select Update now to fetch games.</Notice>;
  if (pastEnd) {
    return (
      <Notice>
        No rows on this page.
        <button type="button" className={link} onClick={onFirstPage}>
          First page
        </button>
      </Notice>
    );
  }
  return (
    <Notice>
      No games match these filters.
      <button type="button" className={link} onClick={onReset}>
        Reset
      </button>
    </Notice>
  );
}
