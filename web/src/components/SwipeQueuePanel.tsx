"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { fetchNextReviewCard, submitPeerVote } from "@/lib/api";
import type { ReviewCard, SuiteApp } from "@/lib/types";
import { MtaBullet } from "./MtaBullet";

interface SwipeQueuePanelProps {
  isAuthenticated: boolean;
  defaultModule?: "all" | SuiteApp;
  onVoteRecorded: () => void;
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

export function SwipeQueuePanel({
  isAuthenticated,
  defaultModule = "all",
  onVoteRecorded
}: SwipeQueuePanelProps) {
  const t = useTranslations("review");
  const tMap = useTranslations("map");
  const tCam = useTranslations("camera");
  const tAsp = useTranslations("asp");
  const tStructures = useTranslations("structures");
  const tStatuses = useTranslations("statuses");

  const [moduleFilter, setModuleFilter] = useState<"all" | SuiteApp>(defaultModule);
  const [card, setCard] = useState<ReviewCard | null>(null);
  const [loading, setLoading] = useState(true);
  const [voting, setVoting] = useState(false);
  const [lastResult, setLastResult] = useState<{ statusKey: string; weight: string } | null>(
    null
  );
  const imageLoadedAtRef = useRef<number>(0);
  const fetchSeqRef = useRef<number>(0);

  const loadNext = useCallback(async () => {
    if (!isAuthenticated) return;
    const seq = ++fetchSeqRef.current;
    setLoading(true);
    setCard(null);
    try {
      const next = await fetchNextReviewCard(moduleFilter === "all" ? undefined : moduleFilter);
      if (seq !== fetchSeqRef.current) return;
      setCard(next);
      imageLoadedAtRef.current = performance.now();
    } catch {
      if (seq === fetchSeqRef.current) setCard(null);
    } finally {
      if (seq === fetchSeqRef.current) setLoading(false);
    }
  }, [isAuthenticated, moduleFilter]);

  useEffect(() => {
    loadNext();
  }, [loadNext]);

  function formatLocalizedClaim(item: ReviewCard): string {
    const cs = item.claimed_state;
    if (item.asset_kind === "subway_platform_barrier") {
      if (!cs.barrier_present) return tCam("barrierPresentNo");
      const typeMap: Record<string, string> = {
        yellow_steel_guard: tCam("barrierTypeYellow"),
        mesh_fence: tCam("barrierTypeMesh"),
        platform_screen_door: tCam("barrierTypePsd"),
        other: tCam("barrierTypeOther")
      };
      const condMap: Record<string, string> = {
        intact: tCam("conditionIntact"),
        damaged: tCam("conditionDamaged"),
        under_installation: tCam("conditionInstalling")
      };
      const parts = [tCam("barrierPresentYes")];
      if (typeof cs.barrier_type === "string" && typeMap[cs.barrier_type]) {
        parts.push(typeMap[cs.barrier_type]);
      }
      if (typeof cs.condition === "string" && condMap[cs.condition]) {
        parts.push(condMap[cs.condition]);
      }
      return parts.join(" · ");
    }
    if (item.asset_kind === "elevator_escalator") {
      const op = String(cs.operational_status || "");
      if (op === "out_of_service") return tCam("elevatorOut");
      if (op === "restricted") return tCam("elevatorRestricted");
      return tCam("elevatorWorking");
    }
    if (item.asset_kind === "asp_sign_pole") {
      const discMap: Record<string, string> = {
        matches_dot: tCam("aspSignMatchesDot"),
        missing_sign: tCam("aspSignMissing"),
        twisted_arrow: tCam("aspSignTwisted"),
        obscured_unreadable: tCam("aspSignObscured"),
        conflicting_signs: tCam("aspSignConflicting"),
        temp_paper_override: tCam("aspSignTempPaper")
      };
      const d = String(cs.discrepancy_type || "");
      const label = discMap[d] || d;
      const note = typeof cs.observed_schedule_note === "string" ? cs.observed_schedule_note : "";
      return note ? `${label} · ${note}` : label;
    }
    if (item.asset_kind === "asp_blockface") {
      const verdict = String(cs.curb_verdict || "");
      if (verdict === "broom_spotted") return tCam("aspVerdictBroomSpotted");
      if (verdict === "swept_clean") return tCam("aspVerdictSweptClean");
      if (verdict === "center_lane_bypass") return tCam("aspVerdictCenterBypass");
      if (verdict === "ghost_no_show") return tCam("aspVerdictGhostNoShow");
      return verdict;
    }
    return cs.accessible_entry_open ? tCam("entranceOpen") : tCam("entranceClosed");
  }

  function formatStatusKey(rawStatus: string): string {
    if (
      rawStatus === "verified" ||
      rawStatus === "disputed" ||
      rawStatus === "rejected" ||
      rawStatus === "auto_rejected" ||
      rawStatus === "pending_peer_review"
    ) {
      return tStatuses(rawStatus);
    }
    return tStatuses("pending_peer_review");
  }

  async function handleVerdict(
    verdict:
      | "confirm"
      | "reject_wrong_state"
      | "reject_bad_photo"
      | "reject_wrong_station"
      | "flag_pii"
  ) {
    if (!card || voting) return;
    setVoting(true);
    try {
      const elapsed = Math.max(1, Math.round(performance.now() - imageLoadedAtRef.current));
      const res = await submitPeerVote(card.submission_id, verdict, elapsed);
      setLastResult({
        statusKey: res.submission_status,
        weight: res.weight_applied.toFixed(2)
      });
      onVoteRecorded();
      await loadNext();
    } catch {
      // Recover cleanly from 409 (already resolved) or 403 (expired assignment) by advancing queue
      await loadNext();
    } finally {
      setVoting(false);
    }
  }

  if (!isAuthenticated) {
    return (
      <section className="sl-panel" data-testid="review-panel">
        <h2 className="sl-section-title">{t("title")}</h2>
        <p className="sl-muted">{tMap("signInRequired")}</p>
      </section>
    );
  }

  const routes = Array.isArray(card?.official_meta?.routes)
    ? (card?.official_meta?.routes as string[])
    : [];
  const dayBadge =
    typeof card?.official_meta?.day_badge === "string" ? card.official_meta.day_badge : null;
  const dotDesc =
    typeof card?.official_meta?.sign_description === "string"
      ? card.official_meta.sign_description
      : null;

  return (
    <section className="sl-panel" data-testid="review-panel">
      <div className="sl-panel-header">
        <div>
          <h2 className="sl-section-title">{t("title")}</h2>
          <p className="sl-muted">{t("subtitle")}</p>
        </div>
        <div className="sl-btn-group">
          <button
            type="button"
            className={`sl-btn sl-btn-compact ${moduleFilter === "all" ? "sl-btn-active" : ""}`}
            onClick={() => setModuleFilter("all")}
            data-testid="review-filter-all"
          >
            {t("filterAll")}
          </button>
          <button
            type="button"
            className={`sl-btn sl-btn-compact ${moduleFilter === "transit" ? "sl-btn-active" : ""}`}
            onClick={() => setModuleFilter("transit")}
            data-testid="review-filter-transit"
          >
            {t("filterTransit")}
          </button>
          <button
            type="button"
            className={`sl-btn sl-btn-compact ${moduleFilter === "asp" ? "sl-btn-active" : ""}`}
            onClick={() => setModuleFilter("asp")}
            data-testid="review-filter-asp"
          >
            {t("filterAsp")}
          </button>
          <button type="button" className="sl-btn sl-btn-compact" onClick={loadNext} disabled={loading}>
            {t("refreshBtn")}
          </button>
        </div>
      </div>

      {lastResult && (
        <div className="sl-status-callout" data-testid="vote-result-banner">
          {t("lastVoteResult", {
            status: formatStatusKey(lastResult.statusKey),
            weight: lastResult.weight
          })}
        </div>
      )}

      {loading && !card ? (
        <div className="sl-empty-box" data-testid="review-loading">
          {t("loadingQueue")}
        </div>
      ) : !card ? (
        <div className="sl-empty-box" data-testid="review-empty">
          {t("emptyQueue")}
        </div>
      ) : (
        <div className="sl-review-card" key={card.submission_id} data-testid="review-card">
          <div className="sl-review-meta">
            <div>
              <div className="sl-eyebrow">
                {card.borough} · {card.external_key} ·{" "}
                {tStructures(normalizeStructureKey(card.structure_type))}
              </div>
              <h3 className="sl-station-heading">
                {String(card.official_meta.stop_name || card.external_key)}
              </h3>
            </div>
            <div className="sl-route-row">
              {dayBadge && <span className="sl-day-bullet">{dayBadge}</span>}
              {routes.map((r) => (
                <MtaBullet key={r} route={r} />
              ))}
            </div>
          </div>

          <div className="sl-photo-grid">
            <figure className="sl-photo-frame">
              <figcaption>{t("primaryPhotoLabel")}</figcaption>
              <img
                src={card.photo_url}
                alt={t("primaryPhotoLabel")}
                onLoad={() => {
                  imageLoadedAtRef.current = performance.now();
                }}
                data-testid="review-primary-img"
              />
            </figure>

            {card.anchor_photo_url && (
              <figure className="sl-photo-frame">
                <figcaption>{t("anchorPhotoLabel")}</figcaption>
                <img
                  src={card.anchor_photo_url}
                  alt={t("anchorPhotoLabel")}
                  data-testid="review-anchor-img"
                />
              </figure>
            )}
          </div>

          <div className="sl-claim-summary">
            <div>
              <span className="sl-eyebrow">{t("claimedStateLabel")}</span>
              <div className="sl-code-chip" data-testid="review-claimed-summary">
                {formatLocalizedClaim(card)}
              </div>
            </div>
            {dotDesc && (
              <div>
                <span className="sl-eyebrow">{t("dotOfficialLabel")}</span>
                <div className="sl-code-chip">{dotDesc}</div>
              </div>
            )}
            {card.live_outage && (
              <div>
                <span className="sl-eyebrow">{t("mtaStatusLabel")}</span>
                <div className="sl-meta-tag">
                  {card.live_outage.is_out ? tMap("mtaOutTag") : tMap("mtaOkTag")}
                </div>
              </div>
            )}
            <div>
              <span className="sl-eyebrow">{t("capturedAtLabel")}</span>
              <div className="sl-meta-tag" data-testid="review-captured-at">
                {new Date(card.captured_at).toLocaleString("en-US", {
                  timeZone: "America/New_York",
                  dateStyle: "short",
                  timeStyle: "short"
                })}{" "}
                NYC
              </div>
            </div>
            {card.sweep_nyc && (
              <div>
                <span className="sl-eyebrow">{t("sweepStatusLabel")}</span>
                <div className="sl-meta-tag">
                  {card.sweep_nyc.swept_logged
                    ? `${tAsp("sweepLogged")}${
                        card.sweep_nyc.date_visited
                          ? ` (${new Date(card.sweep_nyc.date_visited).toLocaleString("en-US", {
                              timeZone: "America/New_York",
                              dateStyle: "short",
                              timeStyle: "short"
                            })})`
                          : ""
                      }`
                    : tAsp("sweepNone")}
                </div>
              </div>
            )}
          </div>

          <div className="sl-verdict-bar">
            <button
              type="button"
              className="sl-btn sl-btn-confirm"
              disabled={voting}
              onClick={() => handleVerdict("confirm")}
              data-testid="verdict-confirm-btn"
            >
              {t("verdictConfirm")}
            </button>
            <button
              type="button"
              className="sl-btn"
              disabled={voting}
              onClick={() => handleVerdict("reject_wrong_state")}
              data-testid="verdict-wrong-state-btn"
            >
              {t("verdictWrongState")}
            </button>
            <button
              type="button"
              className="sl-btn"
              disabled={voting}
              onClick={() => handleVerdict("reject_bad_photo")}
              data-testid="verdict-bad-photo-btn"
            >
              {t("verdictBadPhoto")}
            </button>
            <button
              type="button"
              className="sl-btn"
              disabled={voting}
              onClick={() => handleVerdict("reject_wrong_station")}
            >
              {t("verdictWrongStation")}
            </button>
            <button
              type="button"
              className="sl-btn sl-btn-danger"
              disabled={voting}
              onClick={() => handleVerdict("flag_pii")}
              data-testid="verdict-flag-pii-btn"
            >
              {t("verdictFlagPii")}
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
