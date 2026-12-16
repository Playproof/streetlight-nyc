export interface LiveOutage {
  is_out: boolean;
  reason?: string | null;
  outage_since?: string | null;
  estimated_return?: string | null;
  upcoming_outage_since?: string | null;
  ada?: boolean | null;
}

export type AssetKind =
  | "subway_platform_barrier"
  | "subway_entrance"
  | "elevator_escalator";

export interface NearbyAsset {
  asset_id: string;
  kind: AssetKind;
  socrata_uid: string;
  external_key: string;
  complex_id: number | null;
  station_id: number | null;
  gtfs_stop_id: string | null;
  structure_type: string | null;
  borough: string;
  lat: number;
  lon: number;
  distance_m: number;
  official_meta: {
    stop_name?: string;
    display_name?: string;
    routes?: string[];
    platform_direction?: string;
    direction_label?: string;
    equipment_code?: string;
    elevator_or_escalator?: string;
    serving_notes?: string;
    street_access?: boolean;
    entrance_type?: string;
    [key: string]: unknown;
  };
  verified_state: Record<string, unknown>;
  last_verified_at: string | null;
  is_stale: boolean;
  live_outage?: LiveOutage | null;
  mta_discrepancy: boolean;
}

export interface UserProfile {
  user_id: string;
  handle: string;
  preferred_locale: "en" | "es";
  trust_tier: number;
  vote_weight: number;
  canary_correct: number;
  canary_total: number;
  accepted_captures: number;
  rejected_captures: number;
  points_balance: number;
  points_pending: number;
}

export interface ReviewCard {
  submission_id: string;
  asset_id: string;
  asset_kind: AssetKind;
  external_key: string;
  structure_type: string | null;
  borough: string;
  official_meta: Record<string, unknown>;
  live_outage?: LiveOutage | null;
  claimed_state: Record<string, unknown>;
  captured_at: string;
  photo_url: string;
  anchor_photo_url?: string | null;
}
