import Dexie, { type Table } from "dexie";
import type { AspCalendarDay, NearbyAsset } from "./types";

export interface ActiveBreadcrumb {
  id: "active";
  entrance_anchor_id: string;
  complex_id: number;
  stop_name: string;
  locked_at_ms: number;
  capture_token: string | null;
}

export interface OutboxSubmission {
  local_id?: number;
  asset_id: string;
  asset_label: string;
  structure_type: string | null;
  primary_webp: Blob;
  anchor_webp: Blob | null;
  captured_at: string;
  lat: number | null;
  lon: number | null;
  gps_accuracy_m: number | null;
  entrance_anchor_id: string | null;
  anchor_age_sec: number | null;
  capture_token: string | null;
  claimed_state: Record<string, unknown>;
  sync_status: "pending" | "syncing" | "failed";
  last_error?: string | null;
}

class StreetlightOfflineDB extends Dexie {
  cachedAssets!: Table<NearbyAsset, string>;
  breadcrumbs!: Table<ActiveBreadcrumb, string>;
  outbox!: Table<OutboxSubmission, number>;
  aspCalendar!: Table<AspCalendarDay, string>;

  constructor() {
    super("StreetlightNycOfflineDB");
    this.version(1).stores({
      cachedAssets: "asset_id, kind, complex_id, station_id",
      breadcrumbs: "id",
      outbox: "++local_id, asset_id, sync_status, captured_at"
    });
    this.version(2).stores({
      cachedAssets: "asset_id, kind, complex_id, station_id",
      breadcrumbs: "id",
      outbox: "++local_id, asset_id, sync_status, captured_at",
      aspCalendar: "date"
    });
  }
}

export const offlineDb = new StreetlightOfflineDB();
