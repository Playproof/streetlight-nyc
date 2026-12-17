"use client";

import React, { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { AlertTriangle, Camera, Check, X } from "lucide-react";
import { offlineDb, type ActiveBreadcrumb } from "@/lib/offlineDb";
import { stripExifAndEncodeWebP, type TranscodedWebP } from "@/lib/webpClient";
import { acquireLiveGps, flushSubmissionOutbox } from "@/lib/api";
import type { NearbyAsset } from "@/lib/types";
import { TicketShieldIcon } from "./Icons";

interface CameraCaptureModalProps {
  asset: NearbyAsset;
  coords: { lat: number; lon: number; accuracy: number } | null;
  breadcrumb: ActiveBreadcrumb | null;
  onUpdateCoords: (coords: { lat: number; lon: number; accuracy: number }) => void;
  onClose: () => void;
  onQueuedAndSynced: () => void;
}

export function CameraCaptureModal({
  asset,
  coords,
  breadcrumb,
  onUpdateCoords,
  onClose,
  onQueuedAndSynced
}: CameraCaptureModalProps) {
  const t = useTranslations("camera");
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);

  const [liveCoords, setLiveCoords] = useState(coords);
  const [acquiringGps, setAcquiringGps] = useState(false);

  const isAspSign = asset.kind === "asp_sign_pole";
  const isAspBlockface = asset.kind === "asp_blockface";
  const isUnderground =
    asset.structure_type === "Subway" &&
    asset.kind !== "subway_entrance" &&
    !isAspSign &&
    !isAspBlockface &&
    !(asset.kind === "elevator_escalator" && Boolean(asset.official_meta.street_access) && liveCoords);

  const requiresAnchorShot = isUnderground || isAspSign;

  const breadcrumbValid =
    Boolean(breadcrumb) &&
    breadcrumb!.complex_id === asset.complex_id &&
    Date.now() - breadcrumb!.locked_at_ms <= 600_000;

  const [cameraReady, setCameraReady] = useState(false);
  const [cameraErr, setCameraErr] = useState<string | null>(null);
  const [compressing, setCompressing] = useState(false);
  const [primaryShot, setPrimaryShot] = useState<TranscodedWebP | null>(null);
  const [anchorShot, setAnchorShot] = useState<TranscodedWebP | null>(null);

  const [barrierPresent, setBarrierPresent] = useState(true);
  const [barrierType, setBarrierType] = useState<
    "yellow_steel_guard" | "mesh_fence" | "platform_screen_door" | "other"
  >("yellow_steel_guard");
  const [barrierCondition, setBarrierCondition] = useState<
    "intact" | "damaged" | "under_installation"
  >("intact");
  const [elevatorStatus, setElevatorStatus] = useState<
    "working" | "out_of_service" | "restricted"
  >("working");
  const [entranceOpen, setEntranceOpen] = useState(true);

  const [aspDiscrepancy, setAspDiscrepancy] = useState<
    | "matches_dot"
    | "missing_sign"
    | "twisted_arrow"
    | "obscured_unreadable"
    | "conflicting_signs"
    | "temp_paper_override"
  >("missing_sign");
  const [aspSignNote, setAspSignNote] = useState("");

  const defaultAspMode =
    asset.asp_live?.phase === "post_window_audit" ? "curb_audit" : "broom_sighting";
  const [aspMode, setAspMode] = useState<"broom_sighting" | "curb_audit">(defaultAspMode);
  const [aspCurbVerdict, setAspCurbVerdict] = useState<
    "swept_clean" | "center_lane_bypass" | "ghost_no_show"
  >("center_lane_bypass");

  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    let active = true;
    if (!liveCoords && !isUnderground) {
      setAcquiringGps(true);
      acquireLiveGps().then((fix) => {
        if (!active) return;
        setAcquiringGps(false);
        if (fix) {
          setLiveCoords(fix);
          onUpdateCoords(fix);
        }
      });
    }
    return () => {
      active = false;
    };
  }, [isUnderground, liveCoords, onUpdateCoords]);

  useEffect(() => {
    let active = true;
    async function startStream() {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: "environment", width: { ideal: 1280 }, height: { ideal: 960 } },
          audio: false
        });
        if (!active) {
          stream.getTracks().forEach((tr) => tr.stop());
          return;
        }
        streamRef.current = stream;
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
          await videoRef.current.play().catch(() => {});
        }
        setCameraReady(true);
      } catch {
        if (active) setCameraErr(t("cameraError"));
      }
    }
    startStream();
    return () => {
      active = false;
      if (streamRef.current) {
        streamRef.current.getTracks().forEach((tr) => tr.stop());
        streamRef.current = null;
      }
    };
  }, [t]);

  async function captureVideoFrame(target: "primary" | "anchor") {
    const video = videoRef.current;
    if (!video) return;
    setCompressing(true);
    try {
      const w = video.videoWidth || 640;
      const h = video.videoHeight || 480;
      const canvas = document.createElement("canvas");
      canvas.width = w;
      canvas.height = h;
      const ctx = canvas.getContext("2d");
      if (!ctx) throw new Error("CANVAS_UNAVAILABLE");
      ctx.drawImage(video, 0, 0, w, h);

      const rawBlob = await new Promise<Blob>((resolve, reject) => {
        canvas.toBlob(
          (b) => (b ? resolve(b) : reject(new Error("FRAME_GRAB_FAILED"))),
          "image/jpeg",
          0.92
        );
      });

      const transcoded = await stripExifAndEncodeWebP(rawBlob);
      if (target === "primary") {
        setPrimaryShot(transcoded);
      } else {
        setAnchorShot(transcoded);
      }
    } finally {
      setCompressing(false);
    }
  }

  function buildClaimedState(): Record<string, unknown> {
    if (asset.kind === "subway_platform_barrier") {
      return barrierPresent
        ? {
            barrier_present: true,
            barrier_type: barrierType,
            condition: barrierCondition
          }
        : {
            barrier_present: false,
            barrier_type: "none",
            condition: null
          };
    }
    if (asset.kind === "elevator_escalator") {
      return { operational_status: elevatorStatus };
    }
    if (asset.kind === "asp_sign_pole") {
      return {
        discrepancy_type: aspDiscrepancy,
        observed_schedule_note: aspSignNote.trim() || null
      };
    }
    if (asset.kind === "asp_blockface") {
      return {
        mode: aspMode,
        curb_verdict: aspMode === "broom_sighting" ? "broom_spotted" : aspCurbVerdict
      };
    }
    return { accessible_entry_open: entranceOpen };
  }

  const hasValidLocationProof = isUnderground
    ? Boolean(anchorShot) && breadcrumbValid
    : isAspSign
      ? Boolean(liveCoords) && Boolean(anchorShot)
      : Boolean(liveCoords);

  const canSubmit = Boolean(primaryShot) && hasValidLocationProof && !submitting;

  async function handleQueueAndSync() {
    if (!primaryShot || !hasValidLocationProof) return;
    setSubmitting(true);
    try {
      const nowMs = Date.now();
      const capturedAtIso = new Date(nowMs).toISOString();
      const anchorAgeSec =
        isUnderground && breadcrumb
          ? Math.max(0, Math.round((nowMs - breadcrumb.locked_at_ms) / 1000))
          : null;

      await offlineDb.outbox.add({
        asset_id: asset.asset_id,
        asset_label: `${asset.official_meta.stop_name || asset.external_key}`,
        structure_type: asset.structure_type,
        primary_webp: primaryShot.webpBlob,
        anchor_webp: requiresAnchorShot && anchorShot ? anchorShot.webpBlob : null,
        captured_at: capturedAtIso,
        lat: isUnderground ? null : liveCoords!.lat,
        lon: isUnderground ? null : liveCoords!.lon,
        gps_accuracy_m: isUnderground ? null : liveCoords!.accuracy,
        entrance_anchor_id: isUnderground && breadcrumb ? breadcrumb.entrance_anchor_id : null,
        anchor_age_sec: anchorAgeSec,
        capture_token: isUnderground && breadcrumb ? breadcrumb.capture_token : null,
        claimed_state: buildClaimedState(),
        sync_status: "pending",
        last_error: null
      });

      if (typeof navigator === "undefined" || navigator.onLine) {
        await flushSubmissionOutbox();
      }
      onQueuedAndSynced();
      onClose();
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      data-testid="camera-modal"
    >
      <div className="w-full max-w-xl rounded-2xl border border-sl-border bg-sl-surface text-sl-ink p-4 space-y-3 max-h-[92vh] overflow-y-auto shadow-sl-hud">
        <div className="flex items-center justify-between gap-2 pb-2.5 border-b border-sl-border">
          <div className="min-w-0">
            <div className="text-xs font-mono text-sl-muted truncate">{asset.external_key}</div>
            <h2 className="text-sm font-bold text-sl-ink">{t("modalTitle")}</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="h-8 px-2.5 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt inline-flex items-center gap-1 text-xs font-semibold text-sl-ink shrink-0"
          >
            <X className="w-3.5 h-3.5" />
            <span>{t("closeBtn")}</span>
          </button>
        </div>

        <div className="rounded-xl border px-3 py-2 text-xs font-medium flex items-start gap-2 sl-badge-amber">
          <TicketShieldIcon className="w-4 h-4 shrink-0 mt-0.5" />
          <span>{t("privacyBanner")}</span>
        </div>

        {isUnderground && !breadcrumbValid && (
          <div className="rounded-xl border px-3 py-2 text-xs font-semibold flex items-start gap-2 sl-badge-red">
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{t("undergroundRequirement")}</span>
          </div>
        )}

        {isAspSign && !anchorShot && (
          <div className="rounded-xl border px-3 py-2 text-xs font-semibold sl-badge-cobalt">
            {t("aspSignAnchorRequirement")}
          </div>
        )}

        {!isUnderground && acquiringGps && (
          <div className="rounded-xl border border-sl-border bg-sl-surface-alt px-3 py-2 text-xs font-medium text-sl-muted">
            {t("gpsAcquiring")}
          </div>
        )}

        {!isUnderground && !acquiringGps && !liveCoords && (
          <div
            className="rounded-xl border px-3 py-2 text-xs font-semibold sl-badge-red"
            data-testid="gps-required-alert"
          >
            {t("gpsRequired")}
          </div>
        )}

        {cameraErr ? (
          <div className="rounded-xl border px-3 py-2 text-xs font-semibold sl-badge-red">
            {cameraErr}
          </div>
        ) : (
          <div className="relative rounded-xl border border-sl-border bg-[#0e1116] aspect-[4/3] overflow-hidden">
            <video
              ref={videoRef}
              autoPlay
              playsInline
              muted
              className="w-full h-full object-cover"
              data-testid="live-camera-video"
            />
            <div
              className="absolute inset-[14%] rounded-lg border-2 border-dashed border-[#F59E0B] pointer-events-none"
              aria-hidden="true"
            />
          </div>
        )}

        <div className={`grid gap-2.5 ${requiresAnchorShot ? "grid-cols-1 sm:grid-cols-2" : "grid-cols-1"}`}>
          <div className="rounded-xl border border-sl-border bg-sl-bg p-2.5 space-y-2">
            <div className="text-xs font-bold text-sl-ink">{t("stepPrimary")}</div>
            <button
              type="button"
              className="w-full h-8 px-3 rounded-lg inline-flex items-center justify-center gap-1.5 text-xs font-bold transition disabled:opacity-45"
              style={{
                backgroundColor: primaryShot ? "var(--sl-emerald)" : "var(--sl-ink)",
                color: primaryShot ? "#FFFFFF" : "var(--sl-bg)"
              }}
              disabled={!cameraReady || compressing}
              onClick={() => captureVideoFrame("primary")}
              data-testid="shutter-primary-btn"
            >
              {primaryShot ? <Check className="w-3.5 h-3.5" /> : <Camera className="w-3.5 h-3.5" />}
              <span>{primaryShot ? t("retake") : t("shutterPrimary")}</span>
            </button>
            {primaryShot && (
              <div
                className="px-2 py-1 rounded-md border text-xs font-semibold sl-badge-emerald"
                data-testid="primary-webp-ready"
              >
                {t("compressedSize", {
                  kb: Math.max(1, Math.round(primaryShot.byteLength / 1024))
                })}
              </div>
            )}
          </div>

          {requiresAnchorShot && (
            <div className="rounded-xl border border-sl-border bg-sl-bg p-2.5 space-y-2">
              <div className="text-xs font-bold text-sl-ink">
                {isAspSign ? t("stepAnchorSign") : t("stepAnchor")}
              </div>
              <button
                type="button"
                className="w-full h-8 px-3 rounded-lg inline-flex items-center justify-center gap-1.5 text-xs font-bold transition disabled:opacity-45"
                style={{
                  backgroundColor: anchorShot ? "var(--sl-emerald)" : "var(--sl-ink)",
                  color: anchorShot ? "#FFFFFF" : "var(--sl-bg)"
                }}
                disabled={!cameraReady || compressing}
                onClick={() => captureVideoFrame("anchor")}
                data-testid="shutter-anchor-btn"
              >
                {anchorShot ? <Check className="w-3.5 h-3.5" /> : <Camera className="w-3.5 h-3.5" />}
                <span>
                  {anchorShot
                    ? t("retake")
                    : isAspSign
                      ? t("shutterAnchorSign")
                      : t("shutterAnchor")}
                </span>
              </button>
              {anchorShot && (
                <div
                  className="px-2 py-1 rounded-md border text-xs font-semibold sl-badge-emerald"
                  data-testid="anchor-webp-ready"
                >
                  {t("compressedSize", {
                    kb: Math.max(1, Math.round(anchorShot.byteLength / 1024))
                  })}
                </div>
              )}
            </div>
          )}
        </div>

        {compressing && (
          <div className="text-xs font-semibold text-sl-muted">{t("compressing")}</div>
        )}

        <div className="pt-2.5 border-t border-sl-border space-y-2.5">
          <div className="text-xs font-bold uppercase tracking-wider text-sl-muted">
            {t("claimSection")}
          </div>

          {asset.kind === "subway_platform_barrier" && (
            <div className="space-y-2.5">
              <div className="flex flex-wrap gap-1.5">
                <button
                  type="button"
                  className={`h-8 px-3 rounded-full border text-xs font-semibold transition ${
                    barrierPresent
                      ? "bg-sl-ink text-sl-bg border-sl-ink"
                      : "bg-sl-surface text-sl-ink border-sl-border"
                  }`}
                  onClick={() => setBarrierPresent(true)}
                >
                  {t("barrierPresentYes")}
                </button>
                <button
                  type="button"
                  className={`h-8 px-3 rounded-full border text-xs font-semibold transition ${
                    !barrierPresent
                      ? "bg-sl-ink text-sl-bg border-sl-ink"
                      : "bg-sl-surface text-sl-ink border-sl-border"
                  }`}
                  onClick={() => setBarrierPresent(false)}
                >
                  {t("barrierPresentNo")}
                </button>
              </div>
              {barrierPresent && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <label className="flex flex-col gap-1 text-xs font-semibold text-sl-ink">
                    <span>{t("barrierTypeLabel")}</span>
                    <select
                      value={barrierType}
                      onChange={(e) => setBarrierType(e.target.value as typeof barrierType)}
                      className="h-9 rounded-lg border border-sl-border bg-sl-bg px-2.5 text-xs text-sl-ink"
                    >
                      <option value="yellow_steel_guard">{t("barrierTypeYellow")}</option>
                      <option value="mesh_fence">{t("barrierTypeMesh")}</option>
                      <option value="platform_screen_door">{t("barrierTypePsd")}</option>
                      <option value="other">{t("barrierTypeOther")}</option>
                    </select>
                  </label>
                  <label className="flex flex-col gap-1 text-xs font-semibold text-sl-ink">
                    <span>{t("conditionLabel")}</span>
                    <select
                      value={barrierCondition}
                      onChange={(e) =>
                        setBarrierCondition(e.target.value as typeof barrierCondition)
                      }
                      className="h-9 rounded-lg border border-sl-border bg-sl-bg px-2.5 text-xs text-sl-ink"
                    >
                      <option value="intact">{t("conditionIntact")}</option>
                      <option value="damaged">{t("conditionDamaged")}</option>
                      <option value="under_installation">{t("conditionInstalling")}</option>
                    </select>
                  </label>
                </div>
              )}
            </div>
          )}

          {asset.kind === "elevator_escalator" && (
            <div className="flex flex-wrap gap-1.5">
              {(
                [
                  ["working", "elevatorWorking"],
                  ["out_of_service", "elevatorOut"],
                  ["restricted", "elevatorRestricted"]
                ] as const
              ).map(([val, key]) => (
                <button
                  key={val}
                  type="button"
                  className={`h-8 px-3 rounded-full border text-xs font-semibold transition ${
                    elevatorStatus === val
                      ? "bg-sl-ink text-sl-bg border-sl-ink"
                      : "bg-sl-surface text-sl-ink border-sl-border"
                  }`}
                  onClick={() => setElevatorStatus(val)}
                >
                  {t(key)}
                </button>
              ))}
            </div>
          )}

          {asset.kind === "subway_entrance" && (
            <div className="flex flex-wrap gap-1.5">
              <button
                type="button"
                className={`h-8 px-3 rounded-full border text-xs font-semibold transition ${
                  entranceOpen
                    ? "bg-sl-ink text-sl-bg border-sl-ink"
                    : "bg-sl-surface text-sl-ink border-sl-border"
                }`}
                onClick={() => setEntranceOpen(true)}
              >
                {t("entranceOpen")}
              </button>
              <button
                type="button"
                className={`h-8 px-3 rounded-full border text-xs font-semibold transition ${
                  !entranceOpen
                    ? "bg-sl-ink text-sl-bg border-sl-ink"
                    : "bg-sl-surface text-sl-ink border-sl-border"
                }`}
                onClick={() => setEntranceOpen(false)}
              >
                {t("entranceClosed")}
              </button>
            </div>
          )}

          {isAspSign && (
            <div className="space-y-2.5">
              <div className="flex flex-wrap gap-1.5">
                {(
                  [
                    ["missing_sign", "aspSignMissing"],
                    ["twisted_arrow", "aspSignTwisted"],
                    ["obscured_unreadable", "aspSignObscured"],
                    ["conflicting_signs", "aspSignConflicting"],
                    ["temp_paper_override", "aspSignTempPaper"],
                    ["matches_dot", "aspSignMatchesDot"]
                  ] as const
                ).map(([val, key]) => (
                  <button
                    key={val}
                    type="button"
                    className={`h-8 px-3 rounded-full border text-xs font-semibold transition ${
                      aspDiscrepancy === val
                        ? "bg-sl-ink text-sl-bg border-sl-ink"
                        : "bg-sl-surface text-sl-ink border-sl-border hover:bg-sl-surface-alt"
                    }`}
                    onClick={() => setAspDiscrepancy(val)}
                    data-testid={`asp-sign-claim-${val}`}
                  >
                    {t(key)}
                  </button>
                ))}
              </div>
              <label className="flex flex-col gap-1 text-xs font-semibold text-sl-ink">
                <span>{t("aspSignNoteLabel")}</span>
                <input
                  type="text"
                  maxLength={160}
                  className="h-9 rounded-lg border border-sl-border bg-sl-bg px-3 text-xs text-sl-ink outline-none focus:border-sl-border-strong"
                  value={aspSignNote}
                  onChange={(e) => setAspSignNote(e.target.value)}
                  placeholder={t("aspSignNotePlaceholder")}
                  data-testid="asp-sign-note-input"
                />
              </label>
            </div>
          )}

          {isAspBlockface && (
            <div className="space-y-2.5">
              <div className="flex flex-wrap gap-1.5">
                <button
                  type="button"
                  className={`h-8 px-3 rounded-full border text-xs font-semibold transition ${
                    aspMode === "broom_sighting"
                      ? "bg-sl-ink text-sl-bg border-sl-ink"
                      : "bg-sl-surface text-sl-ink border-sl-border"
                  }`}
                  onClick={() => setAspMode("broom_sighting")}
                  data-testid="asp-mode-sighting-btn"
                >
                  {t("aspModeSighting")}
                </button>
                <button
                  type="button"
                  className={`h-8 px-3 rounded-full border text-xs font-semibold transition ${
                    aspMode === "curb_audit"
                      ? "bg-sl-ink text-sl-bg border-sl-ink"
                      : "bg-sl-surface text-sl-ink border-sl-border"
                  }`}
                  onClick={() => setAspMode("curb_audit")}
                  data-testid="asp-mode-audit-btn"
                >
                  {t("aspModeAudit")}
                </button>
              </div>
              {aspMode === "broom_sighting" ? (
                <div className="inline-block px-2.5 py-1 rounded-full border text-xs font-semibold sl-badge-amber">
                  {t("aspVerdictBroomSpotted")}
                </div>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {(
                    [
                      ["swept_clean", "aspVerdictSweptClean"],
                      ["center_lane_bypass", "aspVerdictCenterBypass"],
                      ["ghost_no_show", "aspVerdictGhostNoShow"]
                    ] as const
                  ).map(([val, key]) => (
                    <button
                      key={val}
                      type="button"
                      className={`h-8 px-3 rounded-full border text-xs font-semibold transition ${
                        aspCurbVerdict === val
                          ? "bg-sl-ink text-sl-bg border-sl-ink"
                          : "bg-sl-surface text-sl-ink border-sl-border"
                      }`}
                      onClick={() => setAspCurbVerdict(val)}
                    >
                      {t(key)}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        <div className="pt-2 border-t border-sl-border flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="h-9 px-4 rounded-lg border border-sl-border text-xs font-semibold text-sl-ink hover:bg-sl-surface-alt"
          >
            {t("closeBtn")}
          </button>
          <button
            type="button"
            className="h-9 px-4 rounded-lg text-white text-xs font-bold hover:opacity-90 disabled:opacity-40 transition"
            style={{ backgroundColor: "var(--sl-emerald)" }}
            disabled={!canSubmit}
            onClick={handleQueueAndSync}
            data-testid="submit-capture-btn"
          >
            {t("submitBtn")}
          </button>
        </div>
      </div>
    </div>
  );
}
