"use client";

import React, { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { Download, Printer, X } from "lucide-react";
import { fetchTicketShieldDossier } from "@/lib/api";
import type { TicketShieldDossier } from "@/lib/types";
import { MissingSignIcon } from "./Icons";

interface TicketShieldModalProps {
  assetId: string;
  onClose: () => void;
}

export function TicketShieldModal({ assetId, onClose }: TicketShieldModalProps) {
  const locale = useLocale() as "en" | "es";
  const t = useTranslations("asp");
  const tCam = useTranslations("camera");

  const [dossier, setDossier] = useState<TicketShieldDossier | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setErr(false);
    fetchTicketShieldDossier(assetId)
      .then((data) => {
        if (active) setDossier(data);
      })
      .catch(() => {
        if (active) setErr(true);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [assetId]);

  function formatDiscrepancy(code: string): string {
    const map: Record<string, string> = {
      matches_dot: tCam("aspSignMatchesDot"),
      missing_sign: tCam("aspSignMissing"),
      twisted_arrow: tCam("aspSignTwisted"),
      obscured_unreadable: tCam("aspSignObscured"),
      conflicting_signs: tCam("aspSignConflicting"),
      temp_paper_override: tCam("aspSignTempPaper")
    };
    return map[code] || code;
  }

  function handleDownloadJson() {
    if (!dossier) return;
    const blob = new Blob([JSON.stringify(dossier, null, 2)], {
      type: "application/json"
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${dossier.dossier_id.toLowerCase()}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-sm sl-dossier-backdrop"
      role="dialog"
      aria-modal="true"
      data-testid="ticket-shield-modal"
    >
      <div className="w-full max-w-3xl rounded-2xl border border-sl-border bg-sl-surface text-sl-ink p-5 space-y-4 max-h-[92vh] overflow-y-auto shadow-sl-hud sl-dossier-sheet">
        <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-sl-border sl-no-print">
          <div>
            <div className="text-xs font-mono font-bold text-sl-red">
              {dossier?.dossier_id || "STREETLIGHT.NYC"}
            </div>
            <h2 className="text-base font-bold text-sl-ink">{t("dossierTitle")}</h2>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {dossier && (
              <>
                <button
                  type="button"
                  className="h-8 px-3 rounded-lg bg-sl-ink text-sl-bg inline-flex items-center gap-1.5 text-xs font-bold hover:opacity-90"
                  onClick={() => window.print()}
                  data-testid="dossier-print-btn"
                >
                  <Printer className="w-3.5 h-3.5" />
                  <span>{t("dossierPrintBtn")}</span>
                </button>
                <button
                  type="button"
                  className="h-8 px-3 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt inline-flex items-center gap-1.5 text-xs font-semibold text-sl-ink"
                  onClick={handleDownloadJson}
                  data-testid="dossier-download-btn"
                >
                  <Download className="w-3.5 h-3.5" />
                  <span>{t("dossierDownloadBtn")}</span>
                </button>
              </>
            )}
            <button
              type="button"
              className="h-8 px-2.5 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt inline-flex items-center gap-1 text-xs font-semibold text-sl-ink"
              onClick={onClose}
            >
              <X className="w-3.5 h-3.5" />
              <span>{t("dossierCloseBtn")}</span>
            </button>
          </div>
        </div>

        {loading && (
          <div className="rounded-xl border border-sl-border bg-sl-bg p-6 text-center text-xs text-sl-muted">
            {t("dossierLoading")}
          </div>
        )}
        {err && !loading && (
          <div className="rounded-xl border px-3 py-2 text-xs font-semibold sl-badge-red">
            {t("dossierError")}
          </div>
        )}

        {dossier && (
          <div className="space-y-4" data-testid="ticket-shield-content">
            <div className="rounded-xl border-2 border-sl-border-strong bg-sl-bg p-3.5">
              <div className="h-1 bg-sl-ink rounded-full mb-2.5" />
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="text-xs font-bold uppercase tracking-wider text-sl-muted">
                    STREETLIGHT.NYC · {dossier.license}
                  </div>
                  <h3 className="text-base font-bold text-sl-ink">{t("dossierTitle")}</h3>
                  <div className="text-xs text-sl-muted">{t("dossierSubtitle")}</div>
                </div>
                <div
                  className="font-mono font-extrabold text-sm px-2.5 py-1 rounded-lg border-2 border-sl-border-strong bg-sl-surface"
                  data-testid="dossier-id"
                >
                  {dossier.dossier_id}
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              <section className="rounded-xl border border-sl-border bg-sl-bg p-3.5 space-y-1.5">
                <div className="font-bold uppercase tracking-wider text-sl-muted">
                  {t("dossierOfficialHeading")}
                </div>
                <div className="text-sm font-bold text-sl-ink">
                  {dossier.asset.on_street} ({dossier.asset.side_of_street})
                </div>
                <div className="text-sl-muted">
                  {dossier.asset.from_street} – {dossier.asset.to_street} · {dossier.asset.borough}
                </div>
                <div className="font-mono px-2 py-1 rounded-md border border-sl-border bg-sl-surface text-sl-ink">
                  {t("dotOrderLabel", {
                    order: dossier.asset.dot_order_number || "—",
                    code: dossier.asset.dot_sign_code || "—"
                  })}
                </div>
                <p className="leading-snug text-sl-ink">{dossier.asset.dot_sign_description}</p>
                <div className="font-mono text-sl-muted">
                  WGS84: {dossier.asset.lat.toFixed(6)}, {dossier.asset.lon.toFixed(6)}
                  {dossier.asset.cscl_physical_id
                    ? ` · CSCL #${dossier.asset.cscl_physical_id}`
                    : ""}
                </div>
              </section>

              <section className="rounded-xl border border-sl-border bg-sl-bg p-3.5 space-y-1.5">
                <div className="font-bold uppercase tracking-wider text-sl-muted">
                  {t("dossierObservedHeading")}
                </div>
                <div>
                  <span
                    className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full border text-xs font-bold sl-badge-red"
                    data-testid="dossier-discrepancy-badge"
                  >
                    <MissingSignIcon className="w-3.5 h-3.5" />
                    <span>{formatDiscrepancy(dossier.evidence.discrepancy_type)}</span>
                  </span>
                </div>
                {dossier.evidence.observed_schedule_note && (
                  <p className="leading-snug text-sl-ink font-medium">
                    {dossier.evidence.observed_schedule_note}
                  </p>
                )}
                <div className="text-sl-ink font-medium">
                  {t("dossierQuorum", {
                    voters: dossier.evidence.confirm_voters,
                    weight: dossier.evidence.confirm_weight.toFixed(2)
                  })}
                </div>
                <div className="text-sl-emerald font-semibold">
                  {t("dossierGpsProof", {
                    m:
                      dossier.evidence.gps_distance_to_pole_m != null
                        ? Math.round(dossier.evidence.gps_distance_to_pole_m)
                        : 0,
                    faces: dossier.evidence.faces_blurred,
                    plates: dossier.evidence.plates_blurred
                  })}
                </div>
                <div className="font-mono text-sl-muted">
                  {t("dossierServerReceived")}:{" "}
                  {dossier.evidence.server_received_at || dossier.evidence.uploaded_at}
                </div>
                <div className="font-mono text-sl-muted">
                  {t("dossierDeviceCaptured")}:{" "}
                  {dossier.evidence.device_captured_at || dossier.evidence.captured_at}
                </div>
                <div className="font-mono text-sl-muted">
                  {t("dossierVerifiedAt")}: {dossier.evidence.verified_at}
                </div>
              </section>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <figure className="rounded-xl border border-sl-border bg-sl-surface overflow-hidden">
                <figcaption className="px-2.5 py-1.5 text-xs font-bold text-sl-muted border-b border-sl-border">
                  {t("dossierPhotoPrimary")}
                </figcaption>
                <img
                  src={dossier.evidence.primary_photo_url}
                  alt={t("dossierPhotoPrimary")}
                  className="w-full max-h-72 object-contain bg-[#0e1116]"
                  data-testid="dossier-primary-img"
                />
              </figure>
              {dossier.evidence.anchor_photo_url && (
                <figure className="rounded-xl border border-sl-border bg-sl-surface overflow-hidden">
                  <figcaption className="px-2.5 py-1.5 text-xs font-bold text-sl-muted border-b border-sl-border">
                    {t("dossierPhotoAnchor")}
                  </figcaption>
                  <img
                    src={dossier.evidence.anchor_photo_url}
                    alt={t("dossierPhotoAnchor")}
                    className="w-full max-h-72 object-contain bg-[#0e1116]"
                    data-testid="dossier-anchor-img"
                  />
                </figure>
              )}
            </div>

            <div className="rounded-xl border border-sl-border bg-sl-bg p-3.5 space-y-2 text-xs">
              <div>
                <div className="font-bold uppercase tracking-wider text-sl-muted">
                  {t("dossierHashLabel")}
                </div>
                <div
                  className="font-mono break-all px-2 py-1 mt-1 rounded-md border border-sl-border bg-sl-surface text-sl-ink"
                  data-testid="dossier-sha256"
                >
                  {dossier.integrity_sha256}
                </div>
              </div>
              {dossier.attestation_hmac_sha256 && (
                <div>
                  <div className="font-bold uppercase tracking-wider text-sl-muted">
                    {t("dossierAttestationLabel")}
                  </div>
                  <div className="font-mono break-all px-2 py-1 mt-1 rounded-md border border-sl-border bg-sl-surface text-sl-ink">
                    {dossier.attestation_hmac_sha256}
                  </div>
                </div>
              )}
              <p className="text-sl-muted leading-relaxed pt-1 border-t border-sl-border">
                {locale === "es" ? dossier.legal_notice_es : dossier.legal_notice_en}
              </p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
