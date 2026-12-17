"use client";

import React, { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { fetchTicketShieldDossier } from "@/lib/api";
import type { TicketShieldDossier } from "@/lib/types";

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
      className="sl-modal-backdrop sl-dossier-backdrop"
      role="dialog"
      aria-modal="true"
      data-testid="ticket-shield-modal"
    >
      <div className="sl-modal sl-dossier-sheet">
        <div className="sl-modal-header sl-no-print">
          <div>
            <div className="sl-eyebrow">{dossier?.dossier_id || "STREETLIGHT.NYC"}</div>
            <h2>{t("dossierTitle")}</h2>
          </div>
          <div className="sl-btn-group">
            {dossier && (
              <>
                <button
                  type="button"
                  className="sl-btn sl-btn-primary sl-btn-compact"
                  onClick={() => window.print()}
                  data-testid="dossier-print-btn"
                >
                  {t("dossierPrintBtn")}
                </button>
                <button
                  type="button"
                  className="sl-btn sl-btn-compact"
                  onClick={handleDownloadJson}
                  data-testid="dossier-download-btn"
                >
                  {t("dossierDownloadBtn")}
                </button>
              </>
            )}
            <button type="button" className="sl-btn sl-btn-compact" onClick={onClose}>
              {t("dossierCloseBtn")}
            </button>
          </div>
        </div>

        {loading && <div className="sl-empty-box">{t("dossierLoading")}</div>}
        {err && !loading && <div className="sl-alert-box">{t("dossierError")}</div>}

        {dossier && (
          <div className="sl-dossier-body" data-testid="ticket-shield-content">
            <div className="sl-dossier-banner">
              <div className="sl-dossier-rule" />
              <div className="sl-dossier-toprow">
                <div>
                  <div className="sl-eyebrow">STREETLIGHT.NYC · {dossier.license}</div>
                  <h3>{t("dossierTitle")}</h3>
                  <div className="sl-subline">{t("dossierSubtitle")}</div>
                </div>
                <div className="sl-dossier-id" data-testid="dossier-id">
                  {dossier.dossier_id}
                </div>
              </div>
            </div>

            <div className="sl-dossier-grid">
              <section className="sl-dossier-box">
                <div className="sl-step-title">{t("dossierOfficialHeading")}</div>
                <div className="sl-asset-title">
                  {dossier.asset.on_street} ({dossier.asset.side_of_street})
                </div>
                <div className="sl-subline">
                  {dossier.asset.from_street} – {dossier.asset.to_street} · {dossier.asset.borough}
                </div>
                <div className="sl-code-chip">
                  {t("dotOrderLabel", {
                    order: dossier.asset.dot_order_number || "—",
                    code: dossier.asset.dot_sign_code || "—"
                  })}
                </div>
                <p className="sl-dossier-desc">{dossier.asset.dot_sign_description}</p>
                <div className="sl-subline">
                  WGS84: {dossier.asset.lat.toFixed(6)}, {dossier.asset.lon.toFixed(6)}
                  {dossier.asset.cscl_physical_id
                    ? ` · CSCL #${dossier.asset.cscl_physical_id}`
                    : ""}
                </div>
              </section>

              <section className="sl-dossier-box">
                <div className="sl-step-title">{t("dossierObservedHeading")}</div>
                <div className="sl-tag-row">
                  <span className="sl-meta-tag sl-tag-outage" data-testid="dossier-discrepancy-badge">
                    {formatDiscrepancy(dossier.evidence.discrepancy_type)}
                  </span>
                </div>
                {dossier.evidence.observed_schedule_note && (
                  <p className="sl-dossier-desc">{dossier.evidence.observed_schedule_note}</p>
                )}
                <div className="sl-subline">
                  {t("dossierQuorum", {
                    voters: dossier.evidence.confirm_voters,
                    weight: dossier.evidence.confirm_weight.toFixed(2)
                  })}
                </div>
                <div className="sl-subline">
                  {t("dossierGpsProof", {
                    m:
                      dossier.evidence.gps_distance_to_pole_m != null
                        ? Math.round(dossier.evidence.gps_distance_to_pole_m)
                        : 0,
                    faces: dossier.evidence.faces_blurred,
                    plates: dossier.evidence.plates_blurred
                  })}
                </div>
                <div className="sl-subline">
                  {t("dossierServerReceived")}:{" "}
                  {dossier.evidence.server_received_at || dossier.evidence.uploaded_at}
                </div>
                <div className="sl-subline">
                  {t("dossierDeviceCaptured")}:{" "}
                  {dossier.evidence.device_captured_at || dossier.evidence.captured_at}
                </div>
                <div className="sl-subline">
                  {t("dossierVerifiedAt")}: {dossier.evidence.verified_at}
                </div>
              </section>
            </div>

            <div className="sl-photo-grid">
              <figure className="sl-photo-frame">
                <figcaption>{t("dossierPhotoPrimary")}</figcaption>
                <img
                  src={dossier.evidence.primary_photo_url}
                  alt={t("dossierPhotoPrimary")}
                  data-testid="dossier-primary-img"
                />
              </figure>
              {dossier.evidence.anchor_photo_url && (
                <figure className="sl-photo-frame">
                  <figcaption>{t("dossierPhotoAnchor")}</figcaption>
                  <img
                    src={dossier.evidence.anchor_photo_url}
                    alt={t("dossierPhotoAnchor")}
                    data-testid="dossier-anchor-img"
                  />
                </figure>
              )}
            </div>

            <div className="sl-dossier-footer">
              <div className="sl-eyebrow">{t("dossierHashLabel")}</div>
              <div className="sl-code-chip sl-hash-chip" data-testid="dossier-sha256">
                {dossier.integrity_sha256}
              </div>
              {dossier.attestation_hmac_sha256 && (
                <>
                  <div className="sl-eyebrow">{t("dossierAttestationLabel")}</div>
                  <div className="sl-code-chip sl-hash-chip">
                    {dossier.attestation_hmac_sha256}
                  </div>
                </>
              )}
              <p className="sl-muted-small">
                {locale === "es" ? dossier.legal_notice_es : dossier.legal_notice_en}
              </p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
