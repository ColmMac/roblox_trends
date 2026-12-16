import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { postRefresh } from "../api/client";
import type { RefreshResponse, RefreshStatus } from "../api/types";
import { integer, relativeTime } from "../lib/format";

function useNow(intervalMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs]);
  return now;
}

function declineText(response: RefreshResponse): string {
  if (response.reason === "cooldown") {
    return `Refresh declined (cooldown): try again in ${response.retry_after_seconds ?? 0}s.`;
  }
  if (response.reason === "already_running") return "A poll is already running.";
  return "Refresh declined: the data is already fresh.";
}

export function Header({ status }: { status: RefreshStatus | undefined }) {
  const queryClient = useQueryClient();
  const now = useNow(15_000);
  const [notice, setNotice] = useState<{ text: string; seconds: number } | null>(null);

  const refresh = useMutation({
    mutationFn: postRefresh,
    onMutate: () => setNotice(null),
    onSuccess: async (response) => {
      if (!response.started) {
        setNotice({ text: declineText(response), seconds: response.retry_after_seconds ?? 5 });
      }
      // An older in-flight status response must not overwrite this one.
      await queryClient.cancelQueries({ queryKey: ["status"] });
      queryClient.setQueryData(["status"], response.status);
    },
    onError: (error) => setNotice({ text: `Refresh failed: ${error.message}`, seconds: 10 }),
  });

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), notice.seconds * 1000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const running = status?.state === "running";
  const planned = status?.games_planned ?? 0;
  const done = status?.games_done ?? 0;
  const progress = planned > 0 ? Math.min(100, (done / planned) * 100) : 0;

  let updated = "Connecting…";
  if (status) {
    updated = status.last_success_at
      ? `Updated ${relativeTime(status.last_success_at, Math.max(now, Date.parse(status.last_success_at)))}`
      : "No completed poll yet";
  }

  let buttonText = "Refresh / Poll Now";
  if (running) buttonText = planned > 0 ? `Polling ${integer(done)} / ${integer(planned)}` : "Discovering games…";

  return (
    <header className="border-b border-line bg-surface">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
        <h1 className="text-base font-semibold tracking-tight">
          <span className="text-accent">▲</span> Roblox Trend Tracker
        </h1>
        <span className="text-sm text-muted">{updated}</span>
        <div className="ml-auto flex flex-col items-stretch gap-1">
          <button
            type="button"
            className="rounded bg-accent px-3 py-1.5 text-sm font-medium text-bg tabular-nums disabled:bg-raised disabled:text-muted"
            disabled={running || refresh.isPending}
            onClick={() => refresh.mutate()}
          >
            {buttonText}
          </button>
          {running && (
            <div
              role="progressbar"
              aria-label="Poll progress"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={planned > 0 ? Math.round(progress) : undefined}
              className="h-0.5 overflow-hidden rounded bg-line"
            >
              <div className="h-full bg-accent transition-[width]" style={{ width: `${progress}%` }} />
            </div>
          )}
        </div>
      </div>
      {notice && (
        <p role="status" className="border-t border-line bg-raised px-4 py-1.5 text-sm">
          {notice.text}
        </p>
      )}
      {status?.last_error && (
        <p role="alert" className="border-t border-line bg-raised px-4 py-1.5 text-sm break-words">
          <strong className="font-semibold">
            {status.last_run_status === "partial" ? "Last poll was incomplete: " : "Last poll failed: "}
          </strong>
          {status.last_error}
          <span className="text-muted"> Cached data is shown.</span>
        </p>
      )}
    </header>
  );
}
