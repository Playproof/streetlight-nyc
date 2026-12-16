"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { fetchNextReviewCard, submitPeerVote } from "@/lib/api";
import type { ReviewCard } from "@/lib/types";
import { MtaBullet } from "./MtaBullet";

interface SwipeQueuePanelProps {
  isAuthenticated: boolean;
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
    s === "Embankment"
  ) {
    return s;
  }
  return "Subway";
}

export function SwipeQueuePanel({
  isAuthenticated,
  onVoteRecorded
}: SwipeQueuePanelProps) {
  const t = useTranslations("review");
  const tMap = useTranslations("map");
  const tCam = useTranslations("camera");
  const tStructures = useTranslations("structures");
  const tStatuses = useTranslations("statuses");

  const [card, setCard] = useState<ReviewCard | null>(null);
  const [loading, setLoading] = useState(true);
  const [voting, setVoting] = useState(false);
  const [lastResult, setLastResult] = useState<{ statusKey: string; weight: string } | null>(
    null
  );
  const imageLoadedAtRef = useRef<number>(0);

  const loadNext = useCallback(async () => {
    if (!isAuthenticated) return;
    setLoading(true);
    try {
      const next = await fetchNextReviewCard();
      setCard(next);
      imageLoadedAtRef.current = performance.now();
    } catch {
      setCard(null);
    } finally {
      setLoading(false);
    }
  }, [isAuthenticated]);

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

  return (
    <section className="sl-panel" data-testid="review-panel">
      <div className="sl-panel-header">
        <div>
          <h2 className="sl-section-title">{t("title")}</h2>
          <p className="sl-muted">{t("subtitle")}</p>
        </div>
        <button type="button" className="sl-btn" onClick={loadNext} disabled={loading}>
          {t("refreshBtn")}
        </button>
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
        <div className="sl-review-card" data-testid="review-card">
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
            {card.live_outage && (
              <div>
                <span className="sl-eyebrow">{t("mtaStatusLabel")}</span>
                <div className="sl-meta-tag">
                  {card.live_outage.is_out ? tMap("mtaOutTag") : tMap("mtaOkTag")}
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
