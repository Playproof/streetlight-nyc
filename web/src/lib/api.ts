import { offlineDb, type OutboxSubmission } from "./offlineDb";
import type {
  AspCalendarDay,
  AspCalendarResponse,
  NearbyAsset,
  ReviewCard,
  SuiteApp,
  TicketShieldDossier,
  UserProfile
} from "./types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000/api/v1";

export type OutboxErrorCode = "errPresign" | "errUpload" | "errSubmit" | "errNetwork";

class OutboxSyncError extends Error {
  code: OutboxErrorCode;
  permanent: boolean;
  constructor(code: OutboxErrorCode, permanent = false) {
    super(code);
    this.code = code;
    this.permanent = permanent;
  }
}

export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers || {});
  headers.set("X-Requested-With", "Streetlight");
  if (init.body && typeof init.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  return fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
    credentials: "include"
  });
}

export async function requestMagicLink(
  email: string,
  locale: "en" | "es"
): Promise<{ status: string; dev_token?: string | null }> {
  const res = await apiFetch("/auth/magic-link", {
    method: "POST",
    body: JSON.stringify({ email, preferred_locale: locale })
  });
  if (!res.ok) throw new Error("AUTH_MAGIC_LINK_FAILED");
  return res.json();
}

export async function verifyMagicLink(
  token: string
): Promise<{ user: UserProfile }> {
  const res = await apiFetch("/auth/verify", {
    method: "POST",
    body: JSON.stringify({ token })
  });
  if (!res.ok) throw new Error("AUTH_VERIFY_FAILED");
  return res.json();
}

export async function fetchCurrentUser(): Promise<UserProfile | null> {
  try {
    const res = await apiFetch("/auth/me");
    if (!res.ok) return null;
    return res.json();
  } catch {
    return null;
  }
}

export async function logoutSession(): Promise<void> {
  try {
    await apiFetch("/auth/logout", { method: "POST" });
  } catch {
    // Offline logout proceeds to wipe local IndexedDB state
  }
  await Promise.all([offlineDb.breadcrumbs.clear(), offlineDb.outbox.clear()]);
}

const TRANSIT_KINDS = new Set([
  "subway_platform_barrier",
  "subway_entrance",
  "elevator_escalator"
]);
const ASP_KINDS = new Set(["asp_sign_pole", "asp_blockface"]);

export async function fetchNearbyAssetsWithOfflineFallback(
  lat: number,
  lon: number,
  radius_m = 1200,
  module?: SuiteApp
): Promise<{ assets: NearbyAsset[]; fromCache: boolean }> {
  try {
    const modParam = module ? `&module=${encodeURIComponent(module)}` : "";
    const res = await apiFetch(
      `/assets/nearby?lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lon)}&radius_m=${radius_m}${modParam}`
    );
    if (!res.ok) throw new Error("ASSETS_HTTP_ERR");
    const assets: NearbyAsset[] = await res.json();
    await offlineDb.cachedAssets.bulkPut(assets);
    return { assets, fromCache: false };
  } catch {
    const cached = await offlineDb.cachedAssets.toArray();
    const filtered =
      module === "transit"
        ? cached.filter((a) => TRANSIT_KINDS.has(a.kind))
        : module === "asp"
          ? cached.filter((a) => ASP_KINDS.has(a.kind))
          : cached;
    return { assets: filtered, fromCache: true };
  }
}

function todayNycIso(): string {
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: "America/New_York",
      year: "numeric",
      month: "2-digit",
      day: "2-digit"
    }).formatToParts(new Date());
    const y = parts.find((p) => p.type === "year")?.value || "2026";
    const m = parts.find((p) => p.type === "month")?.value || "01";
    const d = parts.find((p) => p.type === "day")?.value || "01";
    return `${y}-${m}-${d}`;
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

export async function fetchAspCalendarWithOfflineFallback(
  days = 14
): Promise<{ today: AspCalendarDay | null; days: AspCalendarDay[]; fromCache: boolean }> {
  try {
    const res = await apiFetch(`/asp/calendar?days=${encodeURIComponent(days)}`);
    if (!res.ok) throw new Error("ASP_CAL_HTTP_ERR");
    const data: AspCalendarResponse = await res.json();
    if (data.days.length > 0) {
      await offlineDb.aspCalendar.bulkPut(data.days);
    }
    return { today: data.today, days: data.days, fromCache: false };
  } catch {
    const cached = await offlineDb.aspCalendar.orderBy("date").toArray();
    const todayKey = todayNycIso();
    const today = cached.find((d) => d.date === todayKey) || cached[0] || null;
    return { today, days: cached, fromCache: true };
  }
}

export async function fetchTicketShieldDossier(assetId: string): Promise<TicketShieldDossier> {
  const res = await apiFetch(`/export/ticket-shield/${encodeURIComponent(assetId)}`);
  if (!res.ok) throw new Error("TICKET_SHIELD_UNAVAILABLE");
  return res.json();
}

export async function mintUndergroundSessionToken(params: {
  complex_id: number;
  entrance_anchor_id: string;
  lat: number;
  lon: number;
  gps_accuracy_m: number;
}): Promise<string | null> {
  try {
    const res = await apiFetch("/captures/session-token", {
      method: "POST",
      body: JSON.stringify(params)
    });
    if (!res.ok) return null;
    const data = await res.json();
    return data.capture_token || null;
  } catch {
    return null;
  }
}

let flushingPromise: Promise<number> | null = null;

export async function flushSubmissionOutbox(includeFailed = false): Promise<number> {
  if (typeof navigator !== "undefined" && !navigator.onLine) {
    return 0;
  }
  if (flushingPromise) return flushingPromise;

  const runner = async (): Promise<number> => {
    let syncedCount = 0;
    const items = await offlineDb.outbox.orderBy("local_id").toArray();
    for (const item of items) {
      if (!item.local_id) continue;
      if (!includeFailed && item.sync_status === "failed") continue;
      try {
        await offlineDb.outbox.update(item.local_id, {
          sync_status: "syncing",
          last_error: null
        });
        await uploadSingleOutboxItem(item);
        await offlineDb.outbox.delete(item.local_id);
        syncedCount += 1;
      } catch (err) {
        const code: OutboxErrorCode =
          err instanceof OutboxSyncError ? err.code : "errNetwork";
        const isPermanent = err instanceof OutboxSyncError && err.permanent;
        await offlineDb.outbox.update(item.local_id, {
          sync_status: isPermanent ? "failed" : "pending",
          last_error: code
        });
      }
    }
    return syncedCount;
  };

  const lockExecute = async (): Promise<number> => {
    if (typeof navigator !== "undefined" && "locks" in navigator) {
      return navigator.locks.request("streetlight-outbox-flush", runner);
    }
    return runner();
  };

  flushingPromise = lockExecute().finally(() => {
    flushingPromise = null;
  });

  return flushingPromise;
}

async function uploadSingleOutboxItem(item: OutboxSubmission): Promise<void> {
  let presignRes: Response;
  try {
    presignRes = await apiFetch("/submissions/presign", {
      method: "POST",
      body: JSON.stringify({
        asset_id: item.asset_id,
        needs_anchor_photo: Boolean(item.anchor_webp)
      })
    });
  } catch {
    throw new OutboxSyncError("errNetwork", false);
  }
  if (!presignRes.ok) {
    throw new OutboxSyncError("errPresign", presignRes.status >= 400 && presignRes.status < 500);
  }
  const presign = await presignRes.json();

  let putPrimary: Response;
  try {
    putPrimary = await fetch(presign.upload_url, {
      method: "PUT",
      headers: { "Content-Type": "image/webp" },
      body: item.primary_webp
    });
  } catch {
    throw new OutboxSyncError("errNetwork", false);
  }
  if (!putPrimary.ok) {
    throw new OutboxSyncError("errUpload", false);
  }

  let anchorKey: string | null = null;
  if (item.anchor_webp && presign.anchor_upload_url && presign.r2_anchor_key) {
    let putAnchor: Response;
    try {
      putAnchor = await fetch(presign.anchor_upload_url, {
        method: "PUT",
        headers: { "Content-Type": "image/webp" },
        body: item.anchor_webp
      });
    } catch {
      throw new OutboxSyncError("errNetwork", false);
    }
    if (!putAnchor.ok) {
      throw new OutboxSyncError("errUpload", false);
    }
    anchorKey = presign.r2_anchor_key;
  }

  let createRes: Response;
  try {
    createRes = await apiFetch("/submissions", {
      method: "POST",
      body: JSON.stringify({
        submission_id: presign.submission_id,
        asset_id: item.asset_id,
        r2_object_key: presign.r2_object_key,
        r2_anchor_key: anchorKey,
        capture_source: "in_app_camera",
        captured_at: item.captured_at,
        lat: item.lat,
        lon: item.lon,
        gps_accuracy_m: item.gps_accuracy_m,
        entrance_anchor_id: item.entrance_anchor_id,
        anchor_age_sec: item.anchor_age_sec,
        capture_token: item.capture_token,
        claimed_state: item.claimed_state
      })
    });
  } catch {
    throw new OutboxSyncError("errNetwork", false);
  }
  if (!createRes.ok) {
    throw new OutboxSyncError(
      "errSubmit",
      createRes.status >= 400 && createRes.status < 500 && createRes.status !== 429
    );
  }
  const created = await createRes.json().catch(() => null);
  if (created && created.status === "auto_rejected") {
    // Surface auto-rejection clearly in Outbox rather than silently discarding user capture
    throw new OutboxSyncError("errSubmit", true);
  }
}

export async function fetchNextReviewCard(
  module?: SuiteApp
): Promise<ReviewCard | null> {
  const query = module ? `?module=${encodeURIComponent(module)}` : "";
  const res = await apiFetch(`/review/next${query}`);
  if (res.status === 204) return null;
  if (!res.ok) throw new Error("REVIEW_FETCH_FAILED");
  return res.json();
}

export async function submitPeerVote(
  submissionId: string,
  verdict:
    | "confirm"
    | "reject_wrong_state"
    | "reject_bad_photo"
    | "reject_wrong_station"
    | "flag_pii",
  responseMs: number
): Promise<{
  submission_status: string;
  weight_applied: number;
  voter_points_balance: number;
}> {
  const res = await apiFetch(`/review/${encodeURIComponent(submissionId)}/vote`, {
    method: "POST",
    body: JSON.stringify({
      verdict,
      response_ms: responseMs
    })
  });
  if (!res.ok) throw new Error("REVIEW_VOTE_FAILED");
  return res.json();
}

export function acquireLiveGps(): Promise<{
  lat: number;
  lon: number;
  accuracy: number;
} | null> {
  if (typeof navigator === "undefined" || !navigator.geolocation) {
    return Promise.resolve(null);
  }
  return new Promise((resolve) => {
    navigator.geolocation.getCurrentPosition(
      (pos) =>
        resolve({
          lat: pos.coords.latitude,
          lon: pos.coords.longitude,
          accuracy: pos.coords.accuracy
        }),
      () => resolve(null),
      { enableHighAccuracy: true, maximumAge: 15000, timeout: 8000 }
    );
  });
}
