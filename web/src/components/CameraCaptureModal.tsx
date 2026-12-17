"use client";

import React, { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { offlineDb, type ActiveBreadcrumb } from "@/lib/offlineDb";
import { stripExifAndEncodeWebP, type TranscodedWebP } from "@/lib/webpClient";
import { acquireLiveGps, flushSubmissionOutbox } from "@/lib/api";
import type { NearbyAsset } from "@/lib/types";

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
    <div className="sl-modal-backdrop" role="dialog" aria-modal="true" data-testid="camera-modal">
      <div className="sl-modal">
        <div className="sl-modal-header">
          <div>
            <div className="sl-eyebrow">{asset.external_key}</div>
            <h2>{t("modalTitle")}</h2>
          </div>
          <button type="button" className="sl-btn" onClick={onClose}>
            {t("closeBtn")}
          </button>
        </div>

        <div className="sl-privacy-banner">{t("privacyBanner")}</div>

        {isUnderground && !breadcrumbValid && (
          <div className="sl-alert-box">{t("undergroundRequirement")}</div>
        )}

        {isAspSign && !anchorShot && (
          <div className="sl-meta-tag">{t("aspSignAnchorRequirement")}</div>
        )}

        {!isUnderground && acquiringGps && (
          <div className="sl-meta-tag">{t("gpsAcquiring")}</div>
        )}

        {!isUnderground && !acquiringGps && !liveCoords && (
          <div className="sl-alert-box" data-testid="gps-required-alert">
            {t("gpsRequired")}
          </div>
        )}

        {cameraErr ? (
          <div className="sl-alert-box">{cameraErr}</div>
        ) : (
          <div className="sl-viewfinder-wrap">
            <video
              ref={videoRef}
              autoPlay
              playsInline
              muted
              className="sl-video"
              data-testid="live-camera-video"
            />
            <div className="sl-reticle" aria-hidden="true" />
          </div>
        )}

        <div className="sl-capture-steps">
          <div className="sl-step-box">
            <div className="sl-step-title">{t("stepPrimary")}</div>
            <button
              type="button"
              className="sl-btn sl-btn-primary"
              disabled={!cameraReady || compressing}
              onClick={() => captureVideoFrame("primary")}
              data-testid="shutter-primary-btn"
            >
              {primaryShot ? t("retake") : t("shutterPrimary")}
            </button>
            {primaryShot && (
              <div className="sl-meta-tag" data-testid="primary-webp-ready">
                {t("compressedSize", {
                  kb: Math.max(1, Math.round(primaryShot.byteLength / 1024))
                })}
              </div>
            )}
          </div>

          {requiresAnchorShot && (
            <div className="sl-step-box">
              <div className="sl-step-title">
                {isAspSign ? t("stepAnchorSign") : t("stepAnchor")}
              </div>
              <button
                type="button"
                className="sl-btn sl-btn-primary"
                disabled={!cameraReady || compressing}
                onClick={() => captureVideoFrame("anchor")}
                data-testid="shutter-anchor-btn"
              >
                {anchorShot
                  ? t("retake")
                  : isAspSign
                    ? t("shutterAnchorSign")
                    : t("shutterAnchor")}
              </button>
              {anchorShot && (
                <div className="sl-meta-tag" data-testid="anchor-webp-ready">
                  {t("compressedSize", {
                    kb: Math.max(1, Math.round(anchorShot.byteLength / 1024))
                  })}
                </div>
              )}
            </div>
          )}
        </div>

        {compressing && <div className="sl-meta-tag">{t("compressing")}</div>}

        <div className="sl-claim-panel">
          <div className="sl-step-title">{t("claimSection")}</div>

          {asset.kind === "subway_platform_barrier" && (
            <div className="sl-claim-controls">
              <div className="sl-btn-group">
                <button
                  type="button"
                  className={`sl-btn ${barrierPresent ? "sl-btn-active" : ""}`}
                  onClick={() => setBarrierPresent(true)}
                >
                  {t("barrierPresentYes")}
                </button>
                <button
                  type="button"
                  className={`sl-btn ${!barrierPresent ? "sl-btn-active" : ""}`}
                  onClick={() => setBarrierPresent(false)}
                >
                  {t("barrierPresentNo")}
                </button>
              </div>
              {barrierPresent && (
                <div className="sl-claim-subgrid">
                  <label className="sl-field">
                    <span>{t("barrierTypeLabel")}</span>
                    <select
                      value={barrierType}
                      onChange={(e) =>
                        setBarrierType(e.target.value as typeof barrierType)
                      }
                    >
                      <option value="yellow_steel_guard">{t("barrierTypeYellow")}</option>
                      <option value="mesh_fence">{t("barrierTypeMesh")}</option>
                      <option value="platform_screen_door">{t("barrierTypePsd")}</option>
                      <option value="other">{t("barrierTypeOther")}</option>
                    </select>
                  </label>
                  <label className="sl-field">
                    <span>{t("conditionLabel")}</span>
                    <select
                      value={barrierCondition}
                      onChange={(e) =>
                        setBarrierCondition(e.target.value as typeof barrierCondition)
                      }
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
            <div className="sl-btn-group">
              <button
                type="button"
                className={`sl-btn ${elevatorStatus === "working" ? "sl-btn-active" : ""}`}
                onClick={() => setElevatorStatus("working")}
              >
                {t("elevatorWorking")}
              </button>
              <button
                type="button"
                className={`sl-btn ${elevatorStatus === "out_of_service" ? "sl-btn-active" : ""}`}
                onClick={() => setElevatorStatus("out_of_service")}
              >
                {t("elevatorOut")}
              </button>
              <button
                type="button"
                className={`sl-btn ${elevatorStatus === "restricted" ? "sl-btn-active" : ""}`}
                onClick={() => setElevatorStatus("restricted")}
              >
                {t("elevatorRestricted")}
              </button>
            </div>
          )}

          {asset.kind === "subway_entrance" && (
            <div className="sl-btn-group">
              <button
                type="button"
                className={`sl-btn ${entranceOpen ? "sl-btn-active" : ""}`}
                onClick={() => setEntranceOpen(true)}
              >
                {t("entranceOpen")}
              </button>
              <button
                type="button"
                className={`sl-btn ${!entranceOpen ? "sl-btn-active" : ""}`}
                onClick={() => setEntranceOpen(false)}
              >
                {t("entranceClosed")}
              </button>
            </div>
          )}

          {isAspSign && (
            <div className="sl-claim-controls">
              <div className="sl-btn-group">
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
                    className={`sl-btn sl-btn-compact ${aspDiscrepancy === val ? "sl-btn-active" : ""}`}
                    onClick={() => setAspDiscrepancy(val)}
                    data-testid={`asp-sign-claim-${val}`}
                  >
                    {t(key)}
                  </button>
                ))}
              </div>
              <label className="sl-field">
                <span>{t("aspSignNoteLabel")}</span>
                <input
                  type="text"
                  maxLength={160}
                  className="sl-input"
                  value={aspSignNote}
                  onChange={(e) => setAspSignNote(e.target.value)}
                  placeholder={t("aspSignNotePlaceholder")}
                  data-testid="asp-sign-note-input"
                />
              </label>
            </div>
          )}

          {isAspBlockface && (
            <div className="sl-claim-controls">
              <div className="sl-btn-group">
                <button
                  type="button"
                  className={`sl-btn sl-btn-compact ${aspMode === "broom_sighting" ? "sl-btn-active" : ""}`}
                  onClick={() => setAspMode("broom_sighting")}
                  data-testid="asp-mode-sighting-btn"
                >
                  {t("aspModeSighting")}
                </button>
                <button
                  type="button"
                  className={`sl-btn sl-btn-compact ${aspMode === "curb_audit" ? "sl-btn-active" : ""}`}
                  onClick={() => setAspMode("curb_audit")}
                  data-testid="asp-mode-audit-btn"
                >
                  {t("aspModeAudit")}
                </button>
              </div>
              {aspMode === "broom_sighting" ? (
                <div className="sl-meta-tag">{t("aspVerdictBroomSpotted")}</div>
              ) : (
                <div className="sl-btn-group">
                  <button
                    type="button"
                    className={`sl-btn sl-btn-compact ${aspCurbVerdict === "swept_clean" ? "sl-btn-active" : ""}`}
                    onClick={() => setAspCurbVerdict("swept_clean")}
                  >
                    {t("aspVerdictSweptClean")}
                  </button>
                  <button
                    type="button"
                    className={`sl-btn sl-btn-compact ${aspCurbVerdict === "center_lane_bypass" ? "sl-btn-active" : ""}`}
                    onClick={() => setAspCurbVerdict("center_lane_bypass")}
                  >
                    {t("aspVerdictCenterBypass")}
                  </button>
                  <button
                    type="button"
                    className={`sl-btn sl-btn-compact ${aspCurbVerdict === "ghost_no_show" ? "sl-btn-active" : ""}`}
                    onClick={() => setAspCurbVerdict("ghost_no_show")}
                  >
                    {t("aspVerdictGhostNoShow")}
                  </button>
                </div>
              )}
            </div>
          )}
        </div>

        <div className="sl-modal-footer">
          <button
            type="button"
            className="sl-btn sl-btn-primary sl-btn-full"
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
