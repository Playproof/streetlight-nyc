export interface LiveOutage {
  is_out: boolean;
  reason?: string | null;
  outage_since?: string | null;
  estimated_return?: string | null;
  upcoming_outage_since?: string | null;
  ada?: boolean | null;
}

export interface AspCalendarDay {
  date: string;
  status: "IN_EFFECT" | "SUSPENDED" | "NOT_IN_EFFECT";
  reason_en?: string | null;
  reason_es?: string | null;
  meters_in_effect: boolean;
  is_major_legal_holiday: boolean;
  source: string;
}

export interface AspCalendarResponse {
  nyc_now_iso: string;
  today: AspCalendarDay;
  days: AspCalendarDay[];
}

export interface SweepNycStatus {
  swept_logged: boolean;
  date_visited?: string | null;
  cscl_version?: string | null;
  visited_today: boolean;
}

export interface BroomRadarAlert {
  broom_passed_here: boolean;
  source_blockface_key: string;
  source_street: string;
  blocks_upstream: number;
  distance_m: number;
  eta_minutes: number;
  minutes_ago: number;
  spotted_at: string;
  confidence: "verified" | "unconfirmed";
  corroboration_count: number;
}

export interface AspScheduleRule {
  days: string[];
  day_numbers: number[];
  day_badge: string;
  start_time: string;
  end_time: string;
  start_min: number;
  end_min: number;
  arrow_symbol?: string;
}

export interface AspLiveStatus {
  phase: "suspended" | "dormant" | "window_active" | "broom_passed_hold" | "post_window_audit";
  day_status: AspCalendarDay;
  active_window?: AspScheduleRule | null;
  sweep_nyc?: SweepNycStatus | null;
  dsny_discrepancy: boolean;
  dot_sign_discrepancy: boolean;
  corridor_radar?: BroomRadarAlert | null;
  ticket_shield_ready: boolean;
}

export interface TicketShieldDossier {
  dossier_id: string;
  project: string;
  license: string;
  generated_at: string;
  integrity_sha256: string;
  attestation_hmac_sha256?: string;
  asset: {
    asset_id: string;
    external_key: string;
    socrata_portal: string;
    socrata_uid: string;
    borough: string;
    on_street?: string | null;
    from_street?: string | null;
    to_street?: string | null;
    side_of_street?: string | null;
    cscl_physical_id?: number | null;
    dot_order_number?: string | null;
    dot_sign_code?: string | null;
    dot_sign_description?: string | null;
    dot_arrow_direction?: string | null;
    dot_distance_from_intersection_ft?: string | null;
    dot_completed_on_date?: string | null;
    lat: number;
    lon: number;
  };
  evidence: {
    history_id: string;
    submission_id: string;
    discrepancy_type: string;
    observed_schedule_note?: string | null;
    captured_at: string;
    uploaded_at: string;
    device_captured_at?: string;
    server_received_at?: string;
    verified_at: string;
    primary_photo_sha256?: string | null;
    anchor_photo_sha256?: string | null;
    gps_distance_to_pole_m?: number | null;
    confirm_voters: number;
    confirm_weight: number;
    faces_blurred: number;
    plates_blurred: number;
    primary_photo_url: string;
    anchor_photo_url?: string | null;
  };
  legal_notice_en: string;
  legal_notice_es: string;
}

export type SuiteApp = "transit" | "asp";

export type AssetKind =
  | "subway_platform_barrier"
  | "subway_entrance"
  | "elevator_escalator"
  | "asp_sign_pole"
  | "asp_blockface";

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
    on_street?: string;
    from_street?: string;
    to_street?: string;
    side_of_street?: string;
    order_number?: string;
    sign_code?: string;
    sign_description?: string;
    day_badge?: string;
    trafdir?: string;
    parsed_schedule?: AspScheduleRule;
    schedules?: AspScheduleRule[];
    pole_count?: number;
    [key: string]: unknown;
  };
  verified_state: Record<string, unknown>;
  last_verified_at: string | null;
  is_stale: boolean;
  live_outage?: LiveOutage | null;
  mta_discrepancy: boolean;
  cscl_physical_id?: number | null;
  segment_geojson?:
    | {
        type: "MultiLineString";
        coordinates: number[][][];
      }
    | {
        type: "LineString";
        coordinates: number[][];
      }
    | null;
  asp_live?: AspLiveStatus | null;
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
  sweep_nyc?: SweepNycStatus | null;
  claimed_state: Record<string, unknown>;
  captured_at: string;
  photo_url: string;
  anchor_photo_url?: string | null;
}
