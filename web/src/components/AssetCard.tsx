"use client";

import React from "react";
import { useTranslations } from "next-intl";
import { AlertTriangle, Camera, Compass } from "lucide-react";
import type { NearbyAsset } from "@/lib/types";
import {
  BroomIcon,
  GhostBroomIcon,
  MissingSignIcon,
  RadarWaveIcon,
  TicketShieldIcon
} from "./Icons";
import { MtaBullet } from "./MtaBullet";

function dayBulletColor(badge: string): { bg: string; fg: string } {
  const b = badge.toUpperCase();
  if (b.includes("M·TH") || b === "MON") return { bg: "#2563EB", fg: "#FFFFFF" };
  if (b.includes("TU·F") || b === "TUE") return { bg: "#EA580C", fg: "#FFFFFF" };
  if (b.includes("W·SA") || b === "WED") return { bg: "#059669", fg: "#FFFFFF" };
  if (b.includes("M–SA") || b.includes("M–F")) return { bg: "#7C3AED", fg: "#FFFFFF" };
  return { bg: "#F59E0B", fg: "#111318" };
}

function normalizeStructureKey(raw: string | null | undefined): string {
  const s = (raw || "Subway").replace(/\s+/g, "");
  if (
    s === "Subway" ||
    s === "Elevated" ||
    s === "AtGrade" ||
    s === "OpenCut" ||
    s === "Viaduct" ||
    s === "Embankment" ||
    s === "Curb"
  ) {
    return s;
  }
  return "Subway";
}

function statusDotColor(asset: NearbyAsset): string {
  if (
    asset.live_outage?.is_out ||
    asset.mta_discrepancy ||
    asset.asp_live?.dot_sign_discrepancy ||
    asset.asp_live?.dsny_discrepancy
  ) {
    return "#DC2626";
  }
  if (
    asset.asp_live?.phase === "window_active" ||
    asset.asp_live?.phase === "broom_passed_hold"
  ) {
    return "#F59E0B";
  }
  if (asset.asp_live?.phase === "post_window_audit") {
    return "#2563EB";
  }
  if (asset.asp_live?.phase === "suspended" || !asset.is_stale) {
    return "#059669";
  }
  return "#64748B";
}

interface AssetCardProps {
  asset: NearbyAsset;
  selected: boolean;
  isSignedIn: boolean;
  onSelect: () => void;
  onCapture: () => void;
  onOpenTicketShield: () => void;
  onLockEntrance: () => void;
  onOpenSignIn: () => void;
}

export function AssetCard({
  asset,
  selected,
  isSignedIn,
  onSelect,
  onCapture,
  onOpenTicketShield,
  onLockEntrance,
  onOpenSignIn
}: AssetCardProps) {
  const tMap = useTranslations("map");
  const tAsp = useTranslations("asp");
  const tBread = useTranslations("breadcrumb");
  const tStructures = useTranslations("structures");
  const tHud = useTranslations("hud");

  const routes = Array.isArray(asset.official_meta.routes)
    ? asset.official_meta.routes
    : [];
  const kindLabel =
    asset.kind === "subway_platform_barrier"
      ? tMap("kindBarrier")
      : asset.kind === "elevator_escalator"
        ? tMap("kindElevator")
        : asset.kind === "asp_sign_pole"
          ? tMap("kindAspSign")
          : asset.kind === "asp_blockface"
            ? tMap("kindAspBlockface")
            : tMap("kindEntrance");
  const localizedStructure = tStructures(normalizeStructureKey(asset.structure_type));
  const dayBadge = asset.official_meta.day_badge || null;
  const badgePalette = dayBadge ? dayBulletColor(dayBadge) : null;
  const radar = asset.asp_live?.corridor_radar || null;
  const activeWin = asset.asp_live?.active_window || null;

  const is2xBounty =
    asset.asp_live?.phase === "post_window_audit" ||
    asset.asp_live?.dsny_discrepancy ||
    asset.asp_live?.dot_sign_discrepancy ||
    asset.mta_discrepancy ||
    asset.is_stale;

  const schedSummary = asset.official_meta.parsed_schedule
    ? `${asset.official_meta.parsed_schedule.days.join("/")} ${asset.official_meta.parsed_schedule.start_time}–${asset.official_meta.parsed_schedule.end_time}`
    : Array.isArray(asset.official_meta.schedules) &&
        asset.official_meta.schedules.length > 0
      ? asset.official_meta.schedules
          .map((s) => `${s.days.join("/")} ${s.start_time}–${s.end_time}`)
          .join(" · ")
      : null;

  return (
    <article
      onClick={onSelect}
      className={`rounded-xl border p-3 cursor-pointer transition space-y-2.5 ${
        selected
          ? "bg-sl-bg border-sl-border-strong ring-1 ring-sl-border-strong"
          : "bg-sl-surface border-sl-border hover:bg-sl-surface-alt"
      }`}
      data-testid={`asset-card-${asset.external_key}`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-sl-muted">
            <span
              className="w-2.5 h-2.5 rounded-full shrink-0"
              style={{ backgroundColor: statusDotColor(asset) }}
            />
            <span>{asset.borough}</span>
            <span>·</span>
            <span className="truncate">{kindLabel}</span>
            <span>·</span>
            <span className="whitespace-nowrap">
              {tMap("distanceMeters", { m: Math.round(asset.distance_m) })}
            </span>
          </div>

          <h3 className="text-sm font-bold text-sl-ink leading-snug mt-0.5">
            {asset.official_meta.stop_name || asset.external_key}
          </h3>

          <div className="text-xs text-sl-muted mt-0.5 leading-snug">
            {schedSummary || asset.external_key}
            {asset.official_meta.direction_label
              ? ` — ${asset.official_meta.direction_label}`
              : ""}
            {asset.official_meta.serving_notes
              ? ` — ${asset.official_meta.serving_notes}`
              : ""}
            {asset.official_meta.order_number
              ? ` · ${tAsp("dotOrderLabel", {
                  order: asset.official_meta.order_number,
                  code: asset.official_meta.sign_code || "ASP"
                })}`
              : ""}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-end gap-1 shrink-0">
          {dayBadge && badgePalette && (
            <span
              className="px-2 py-0.5 rounded-full text-xs font-extrabold whitespace-nowrap"
              style={{ backgroundColor: badgePalette.bg, color: badgePalette.fg }}
            >
              {dayBadge}
            </span>
          )}
          {routes.map((r) => (
            <MtaBullet key={r} route={r} />
          ))}
        </div>
      </div>

      {/* Corridor Broom Radar Callout */}
      {radar && (
        <div
          className="rounded-xl border p-2.5 space-y-1.5 sl-badge-amber"
          data-testid={`radar-box-${asset.external_key}`}
        >
          <div className="flex items-center justify-between gap-2 text-xs font-bold">
            <span className="inline-flex items-center gap-1.5">
              <RadarWaveIcon className="w-4 h-4 shrink-0" />
              <span>{tAsp("radarHeading")}</span>
            </span>
            <span className="px-1.5 py-0.5 rounded text-xs font-bold bg-sl-surface text-sl-ink">
              {radar.confidence === "verified"
                ? tAsp("radarConfidenceVerified")
                : tAsp("radarConfidenceUnconfirmed")}
            </span>
          </div>
          <p className="text-xs font-medium leading-snug">
            {radar.broom_passed_here
              ? tAsp("radarPassedHere", {
                  mins: radar.minutes_ago,
                  end: activeWin?.end_time || "—"
                })
              : tAsp("radarUpstream", {
                  blocks: radar.blocks_upstream,
                  street: radar.source_street,
                  mins: radar.minutes_ago,
                  eta: radar.eta_minutes
                })}
          </p>
          <div className="pt-1.5 border-t border-amber-700/25 flex items-start gap-1.5 text-xs font-semibold">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
            <span>{tAsp("stayWithCarGuard")}</span>
          </div>
        </div>
      )}

      {/* Ghost Broom Discrepancy Callout */}
      {asset.asp_live?.dsny_discrepancy && (
        <div className="rounded-xl border p-2.5 flex items-start gap-2 sl-badge-red">
          <GhostBroomIcon className="w-4 h-4 shrink-0 mt-0.5" />
          <div className="text-xs">
            <div className="font-bold">{tAsp("dsnyDiscrepancyTag")}</div>
          </div>
        </div>
      )}

      {/* Compact Semantic Badges Row */}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="px-2 py-0.5 rounded-full border border-sl-border text-xs font-semibold text-sl-muted">
          {tMap("structureLabel", { structure: localizedStructure })}
        </span>

        <span
          className={`px-2 py-0.5 rounded-full border text-xs font-semibold ${
            asset.is_stale ? "border-sl-border text-sl-ink" : "sl-badge-emerald"
          }`}
        >
          {asset.is_stale ? tMap("staleTag") : tMap("verifiedTag")}
        </span>

        <span
          className={`px-2 py-0.5 rounded-full border text-xs font-bold ${
            is2xBounty ? "sl-badge-amber" : "sl-badge-cobalt"
          }`}
        >
          {is2xBounty ? tHud("bounty2x") : tHud("bountyBase")}
        </span>

        {asset.live_outage && (
          <span
            className={`px-2 py-0.5 rounded-full border text-xs font-semibold ${
              asset.live_outage.is_out ? "sl-badge-red" : "sl-badge-emerald"
            }`}
          >
            {asset.live_outage.is_out ? tMap("mtaOutTag") : tMap("mtaOkTag")}
          </span>
        )}

        {asset.mta_discrepancy && (
          <span className="px-2 py-0.5 rounded-full border text-xs font-bold sl-badge-red">
            {tMap("mtaDiscrepancyTag")}
          </span>
        )}

        {asset.asp_live && (
          <>
            <span
              className={`px-2 py-0.5 rounded-full border text-xs font-semibold ${
                asset.asp_live.phase === "suspended"
                  ? "sl-badge-emerald"
                  : asset.asp_live.phase === "post_window_audit"
                    ? "sl-badge-cobalt"
                    : asset.asp_live.phase === "window_active" ||
                        asset.asp_live.phase === "broom_passed_hold"
                      ? "sl-badge-amber"
                      : "border-sl-border text-sl-muted"
              }`}
            >
              {asset.asp_live.phase === "suspended"
                ? tAsp("phaseSuspended")
                : asset.asp_live.phase === "window_active"
                  ? tAsp("phaseWindowActive")
                  : asset.asp_live.phase === "broom_passed_hold"
                    ? tAsp("phaseBroomHold", { end: activeWin?.end_time || "—" })
                    : asset.asp_live.phase === "post_window_audit"
                      ? tAsp("phasePostAudit")
                      : tAsp("phaseDormant")}
            </span>

            {asset.asp_live.sweep_nyc && (
              <span
                className={`px-2 py-0.5 rounded-full border text-xs font-medium inline-flex items-center gap-1 ${
                  asset.asp_live.sweep_nyc.swept_logged
                    ? "sl-badge-cobalt"
                    : "border-sl-border text-sl-muted"
                }`}
              >
                <BroomIcon className="w-3.5 h-3.5" />
                <span>
                  {asset.asp_live.sweep_nyc.swept_logged
                    ? tAsp("sweepLogged")
                    : tAsp("sweepNone")}
                </span>
              </span>
            )}

            {asset.asp_live.dot_sign_discrepancy && (
              <span className="px-2 py-0.5 rounded-full border text-xs font-bold inline-flex items-center gap-1 sl-badge-red">
                <MissingSignIcon className="w-3.5 h-3.5" />
                <span>{tAsp("dotDiscrepancyTag")}</span>
              </span>
            )}
          </>
        )}
      </div>

      {/* Compact Action Strip */}
      <div className="flex flex-wrap items-center gap-2 pt-0.5">
        {asset.kind === "subway_entrance" && asset.complex_id && (
          <button
            type="button"
            className="h-8 px-2.5 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt inline-flex items-center gap-1.5 text-xs font-semibold text-sl-ink transition"
            onClick={(e) => {
              e.stopPropagation();
              onLockEntrance();
            }}
            data-testid={`lock-entrance-${asset.external_key}`}
          >
            <Compass className="w-3.5 h-3.5 text-sl-cobalt" />
            <span>{tBread("startUndergroundBtn")}</span>
          </button>
        )}

        {asset.asp_live?.ticket_shield_ready && (
          <button
            type="button"
            className="h-8 px-3 rounded-lg inline-flex items-center gap-1.5 text-xs font-bold text-white transition hover:opacity-90"
            style={{ backgroundColor: "var(--sl-red)" }}
            onClick={(e) => {
              e.stopPropagation();
              onOpenTicketShield();
            }}
            data-testid={`ticket-shield-btn-${asset.external_key}`}
          >
            <TicketShieldIcon className="w-4 h-4" />
            <span>{tAsp("openTicketShield")}</span>
          </button>
        )}

        {isSignedIn ? (
          <button
            type="button"
            className="h-8 px-3 rounded-lg bg-sl-ink text-sl-bg hover:opacity-90 inline-flex items-center gap-1.5 text-xs font-semibold transition"
            onClick={(e) => {
              e.stopPropagation();
              onCapture();
            }}
            data-testid={`capture-btn-${asset.external_key}`}
          >
            <Camera className="w-3.5 h-3.5" />
            <span>{tMap("captureBtn")}</span>
          </button>
        ) : (
          <button
            type="button"
            className="h-7 px-2.5 rounded-lg border border-sl-border bg-sl-surface-alt hover:opacity-85 text-xs font-semibold text-sl-muted hover:text-sl-ink transition"
            onClick={(e) => {
              e.stopPropagation();
              onOpenSignIn();
            }}
          >
            {tMap("signInRequired")}
          </button>
        )}
      </div>
    </article>
  );
}
