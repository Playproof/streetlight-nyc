"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { CheckSquare, RefreshCw } from "lucide-react";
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
  const tHud = useTranslations("hud");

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
      await loadNext();
    } finally {
      setVoting(false);
    }
  }

  if (!isAuthenticated) {
    return (
      <section
        className="rounded-xl border border-sl-border bg-sl-bg p-5 text-center space-y-1.5"
        data-testid="review-panel"
      >
        <h2 className="text-sm font-bold text-sl-ink">{t("title")}</h2>
        <p className="text-xs text-sl-muted">{tMap("signInRequired")}</p>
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
    <section className="space-y-3" data-testid="review-panel">
      <div className="space-y-2 pb-2.5 border-b border-sl-border">
        <div className="flex items-start justify-between gap-2">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-bold text-sl-ink">{t("title")}</h2>
              <span className="px-2 py-0.5 rounded-full border text-xs font-bold sl-badge-amber">
                {tHud("bountyVote")}
              </span>
            </div>
            <p className="text-xs text-sl-muted mt-0.5">{t("subtitle")}</p>
          </div>
          <button
            type="button"
            onClick={loadNext}
            disabled={loading}
            className="h-8 px-2.5 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt inline-flex items-center gap-1 text-xs font-semibold text-sl-ink disabled:opacity-45 shrink-0"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            <span>{t("refreshBtn")}</span>
          </button>
        </div>

        <div className="flex flex-wrap gap-1.5">
          <button
            type="button"
            className={`h-7 px-2.5 rounded-lg border text-xs font-semibold transition ${
              moduleFilter === "all"
                ? "bg-sl-ink text-sl-bg border-sl-ink"
                : "bg-sl-surface text-sl-muted border-sl-border hover:text-sl-ink"
            }`}
            onClick={() => setModuleFilter("all")}
            data-testid="review-filter-all"
          >
            {t("filterAll")}
          </button>
          <button
            type="button"
            className={`h-7 px-2.5 rounded-lg border text-xs font-semibold transition ${
              moduleFilter === "transit"
                ? "bg-sl-ink text-sl-bg border-sl-ink"
                : "bg-sl-surface text-sl-muted border-sl-border hover:text-sl-ink"
            }`}
            onClick={() => setModuleFilter("transit")}
            data-testid="review-filter-transit"
          >
            {t("filterTransit")}
          </button>
          <button
            type="button"
            className={`h-7 px-2.5 rounded-lg border text-xs font-semibold transition ${
              moduleFilter === "asp"
                ? "bg-sl-ink text-sl-bg border-sl-ink"
                : "bg-sl-surface text-sl-muted border-sl-border hover:text-sl-ink"
            }`}
            onClick={() => setModuleFilter("asp")}
            data-testid="review-filter-asp"
          >
            {t("filterAsp")}
          </button>
        </div>
      </div>

      {lastResult && (
        <div
          className="rounded-xl border px-3 py-2 text-xs font-semibold sl-badge-emerald"
          data-testid="vote-result-banner"
        >
          {t("lastVoteResult", {
            status: formatStatusKey(lastResult.statusKey),
            weight: lastResult.weight
          })}
        </div>
      )}

      {loading && !card ? (
        <div
          className="rounded-xl border border-sl-border bg-sl-bg p-6 text-center text-xs text-sl-muted"
          data-testid="review-loading"
        >
          {t("loadingQueue")}
        </div>
      ) : !card ? (
        <div
          className="rounded-xl border border-sl-border bg-sl-bg p-6 text-center text-xs text-sl-muted"
          data-testid="review-empty"
        >
          {t("emptyQueue")}
        </div>
      ) : (
        <div
          className="rounded-xl border border-sl-border bg-sl-bg p-3.5 space-y-3"
          key={card.submission_id}
          data-testid="review-card"
        >
          <div className="flex items-start justify-between gap-2 pb-2 border-b border-sl-border">
            <div className="min-w-0">
              <div className="text-xs font-semibold text-sl-muted">
                {card.borough} · {card.external_key} ·{" "}
                {tStructures(normalizeStructureKey(card.structure_type))}
              </div>
              <h3 className="text-sm font-bold text-sl-ink mt-0.5">
                {String(card.official_meta.stop_name || card.external_key)}
              </h3>
            </div>
            <div className="flex flex-wrap gap-1 shrink-0">
              {dayBadge && (
                <span className="px-2 py-0.5 rounded-full bg-sl-ink text-sl-bg text-xs font-extrabold">
                  {dayBadge}
                </span>
              )}
              {routes.map((r) => (
                <MtaBullet key={r} route={r} />
              ))}
            </div>
          </div>

          <div className={`grid gap-2.5 ${card.anchor_photo_url ? "grid-cols-1 sm:grid-cols-2" : "grid-cols-1"}`}>
            <figure className="rounded-lg border border-sl-border bg-sl-surface overflow-hidden">
              <figcaption className="px-2.5 py-1.5 text-xs font-bold text-sl-muted border-b border-sl-border">
                {t("primaryPhotoLabel")}
              </figcaption>
              <img
                src={card.photo_url}
                alt={t("primaryPhotoLabel")}
                className="w-full max-h-72 object-contain bg-[#0e1116]"
                onLoad={() => {
                  imageLoadedAtRef.current = performance.now();
                }}
                data-testid="review-primary-img"
              />
            </figure>

            {card.anchor_photo_url && (
              <figure className="rounded-lg border border-sl-border bg-sl-surface overflow-hidden">
                <figcaption className="px-2.5 py-1.5 text-xs font-bold text-sl-muted border-b border-sl-border">
                  {t("anchorPhotoLabel")}
                </figcaption>
                <img
                  src={card.anchor_photo_url}
                  alt={t("anchorPhotoLabel")}
                  className="w-full max-h-72 object-contain bg-[#0e1116]"
                  data-testid="review-anchor-img"
                />
              </figure>
            )}
          </div>

          <div className="space-y-2 text-xs">
            <div className="rounded-lg border px-2.5 py-2 sl-badge-amber">
              <div className="font-bold uppercase tracking-wider">{t("claimedStateLabel")}</div>
              <div className="font-semibold mt-0.5" data-testid="review-claimed-summary">
                {formatLocalizedClaim(card)}
              </div>
            </div>

            {dotDesc && (
              <div className="rounded-lg border border-sl-border bg-sl-surface px-2.5 py-2">
                <div className="font-bold uppercase tracking-wider text-sl-muted">
                  {t("dotOfficialLabel")}
                </div>
                <div className="font-mono text-sl-ink mt-0.5">{dotDesc}</div>
              </div>
            )}

            <div className="flex flex-wrap gap-2">
              {card.live_outage && (
                <div className="rounded-lg border border-sl-border bg-sl-surface px-2.5 py-1.5">
                  <span className="text-sl-muted font-semibold">{t("mtaStatusLabel")}: </span>
                  <span className="font-bold text-sl-ink">
                    {card.live_outage.is_out ? tMap("mtaOutTag") : tMap("mtaOkTag")}
                  </span>
                </div>
              )}

              <div
                className="rounded-lg border border-sl-border bg-sl-surface px-2.5 py-1.5"
                data-testid="review-captured-at"
              >
                <span className="text-sl-muted font-semibold">{t("capturedAtLabel")}: </span>
                <span className="font-mono font-semibold text-sl-ink">
                  {new Date(card.captured_at).toLocaleString("en-US", {
                    timeZone: "America/New_York",
                    dateStyle: "short",
                    timeStyle: "short"
                  })}{" "}
                  NYC
                </span>
              </div>

              {card.sweep_nyc && (
                <div className="rounded-lg border border-sl-border bg-sl-surface px-2.5 py-1.5">
                  <span className="text-sl-muted font-semibold">{t("sweepStatusLabel")}: </span>
                  <span className="font-semibold text-sl-ink">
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
                  </span>
                </div>
              )}
            </div>
          </div>

          <div className="flex flex-wrap gap-1.5 pt-1">
            <button
              type="button"
              className="h-8 px-3 rounded-lg inline-flex items-center gap-1.5 text-xs font-bold text-white transition hover:opacity-90 disabled:opacity-45"
              style={{ backgroundColor: "var(--sl-emerald)" }}
              disabled={voting}
              onClick={() => handleVerdict("confirm")}
              data-testid="verdict-confirm-btn"
            >
              <CheckSquare className="w-3.5 h-3.5" />
              <span>{t("verdictConfirm")}</span>
            </button>
            <button
              type="button"
              className="h-8 px-2.5 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt text-xs font-semibold text-sl-ink disabled:opacity-45"
              disabled={voting}
              onClick={() => handleVerdict("reject_wrong_state")}
              data-testid="verdict-wrong-state-btn"
            >
              {t("verdictWrongState")}
            </button>
            <button
              type="button"
              className="h-8 px-2.5 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt text-xs font-semibold text-sl-ink disabled:opacity-45"
              disabled={voting}
              onClick={() => handleVerdict("reject_bad_photo")}
              data-testid="verdict-bad-photo-btn"
            >
              {t("verdictBadPhoto")}
            </button>
            <button
              type="button"
              className="h-8 px-2.5 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt text-xs font-semibold text-sl-ink disabled:opacity-45"
              disabled={voting}
              onClick={() => handleVerdict("reject_wrong_station")}
            >
              {t("verdictWrongStation")}
            </button>
            <button
              type="button"
              className="h-8 px-2.5 rounded-lg text-xs font-bold text-white transition hover:opacity-90 disabled:opacity-45"
              style={{ backgroundColor: "var(--sl-red)" }}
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
