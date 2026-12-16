import { toQueryString } from "../lib/filters";
import type {
  Filters,
  GameDetail,
  GamesResponse,
  GapsResponse,
  HistoryResponse,
  RefreshResponse,
  RefreshStatus,
} from "./types";

export class ApiError extends Error {
  /** HTTP status, or 0 when no response arrived. */
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** FastAPI puts a string or a list of validation errors in `detail`. */
async function errorMessage(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail.map((item: { msg?: string }) => item.msg ?? "invalid request").join("; ");
    }
  } catch {
    // Not JSON: typically the dev proxy answering for a stopped backend.
  }
  return response.status >= 500
    ? `The backend is unreachable or failed (HTTP ${response.status})`
    : `Request failed (HTTP ${response.status})`;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch (error) {
    if (init?.signal?.aborted) throw error;
    throw new ApiError(0, "Cannot reach the backend");
  }
  if (!response.ok) throw new ApiError(response.status, await errorMessage(response));
  try {
    return (await response.json()) as T;
  } catch (error) {
    if (init?.signal?.aborted) throw error;
    throw new ApiError(response.status, "The backend sent an invalid response");
  }
}

export function getGames(f: Filters, signal?: AbortSignal): Promise<GamesResponse> {
  const query = toQueryString(f);
  return request(query ? `/api/games?${query}` : "/api/games", { signal });
}

export function getGame(id: number, signal?: AbortSignal): Promise<GameDetail> {
  return request(`/api/games/${id}`, { signal });
}

export function getHistory(id: number, signal?: AbortSignal): Promise<HistoryResponse> {
  return request(`/api/games/${id}/history`, { signal });
}

export function getGaps(signal?: AbortSignal): Promise<GapsResponse> {
  return request("/api/gaps", { signal });
}

export function getStatus(signal?: AbortSignal): Promise<RefreshStatus> {
  return request("/api/status", { signal });
}

export function postRefresh(): Promise<RefreshResponse> {
  return request("/api/refresh", { method: "POST" });
}
