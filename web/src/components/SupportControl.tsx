"use client";

import React, { useState } from "react";
import { useTranslations } from "next-intl";
import { ExternalLink, Heart, ShieldCheck, Sparkles, X } from "lucide-react";

interface SupportControlProps {
  donateUrl?: string;
}

export function SupportControl({ donateUrl = "" }: SupportControlProps) {
  const t = useTranslations("support");
  const [open, setOpen] = useState(false);

  const trimmed = donateUrl.trim();
  const safeDonateUrl = /^https:\/\//i.test(trimmed) ? trimmed : "";

  return (
    <>
      {/* Desktop Floating Action Button (bottom-right) */}
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="hidden lg:inline-flex fixed bottom-4 right-4 z-30 h-9 px-3.5 rounded-full border border-amber-500/45 bg-sl-surface text-sl-ink shadow-sl-hud hover:border-sl-amber hover:shadow-lg transition items-center gap-2 text-xs font-bold sl-no-print"
        data-testid="donate-fab-desktop"
      >
        <Heart className="w-3.5 h-3.5 text-sl-amber fill-current shrink-0" />
        <span>{t("fabLabel")}</span>
      </button>

      {/* Mobile Full-Width Bottom Bar Button */}
      <div className="flex lg:hidden shrink-0 border-t border-sl-border bg-sl-surface px-3 pt-2 pb-[max(0.5rem,env(safe-area-inset-bottom))] sl-no-print">
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="w-full h-9 px-3 rounded-lg border border-amber-500/40 bg-amber-500/10 text-sl-ink hover:bg-amber-500/15 transition inline-flex items-center justify-between gap-2 text-xs font-bold"
          data-testid="donate-bar-mobile"
        >
          <span className="inline-flex items-center gap-2 min-w-0">
            <Heart className="w-3.5 h-3.5 text-sl-amber fill-current shrink-0" />
            <span className="truncate">{t("mobileBarLabel")}</span>
          </span>
          <span className="px-2 py-0.5 rounded-full bg-sl-surface border border-sl-border text-sl-muted font-semibold shrink-0">
            {t("openCivicTag")}
          </span>
        </button>
      </div>

      {/* Bilingual Support Streetlight.nyc Modal */}
      {open && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 sl-no-print"
          role="dialog"
          aria-modal="true"
          aria-labelledby="support-modal-title"
          data-testid="support-modal"
          onClick={(e) => {
            if (e.target === e.currentTarget) setOpen(false);
          }}
        >
          <div className="w-full max-w-md rounded-2xl border border-sl-border bg-sl-surface text-sl-ink shadow-2xl overflow-hidden">
            <div className="flex items-start justify-between gap-3 px-4 py-3.5 border-b border-sl-border bg-sl-surface-alt">
              <div className="flex items-center gap-2.5 min-w-0">
                <span className="w-8 h-8 rounded-xl bg-amber-500/15 border border-amber-500/35 inline-flex items-center justify-center shrink-0">
                  <Heart className="w-4 h-4 text-sl-amber fill-current" />
                </span>
                <div className="min-w-0">
                  <h2
                    id="support-modal-title"
                    className="text-sm font-extrabold tracking-tight text-sl-ink"
                  >
                    {t("modalTitle")}
                  </h2>
                  <p className="text-xs text-sl-muted leading-snug">{t("modalSubtitle")}</p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setOpen(false)}
                aria-label={t("closeBtn")}
                className="w-7 h-7 rounded-lg border border-sl-border bg-sl-surface text-sl-muted hover:text-sl-ink inline-flex items-center justify-center shrink-0"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-4 space-y-3.5">
              <p className="text-xs text-sl-ink leading-relaxed">{t("modalBody")}</p>

              <div className="flex flex-wrap gap-1.5">
                <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full border border-sl-border bg-sl-surface-alt text-xs font-semibold text-sl-ink">
                  <Sparkles className="w-3 h-3 text-sl-amber shrink-0" />
                  {t("pillOpenData")}
                </span>
                <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full border border-sl-border bg-sl-surface-alt text-xs font-semibold text-sl-ink">
                  {t("pillZeroAds")}
                </span>
                <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full border border-sl-border bg-sl-surface-alt text-xs font-semibold text-sl-ink">
                  <ShieldCheck className="w-3 h-3 text-sl-emerald shrink-0" />
                  {t("pillPrivacy")}
                </span>
              </div>

              {safeDonateUrl ? (
                <a
                  href={safeDonateUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="w-full h-10 px-4 rounded-xl bg-sl-ink text-sl-bg hover:opacity-90 transition inline-flex items-center justify-center gap-2 text-xs font-bold"
                  data-testid="support-checkout-link"
                >
                  <Heart className="w-3.5 h-3.5 text-sl-amber fill-current shrink-0" />
                  <span>{t("ctaDonate")}</span>
                  <ExternalLink className="w-3.5 h-3.5 shrink-0" />
                </a>
              ) : (
                <div className="space-y-2">
                  <div className="rounded-xl border border-amber-500/35 bg-amber-500/10 px-3 py-2.5 text-xs text-sl-ink leading-relaxed">
                    {t("ctaPending")}
                  </div>
                  <a
                    href="https://github.com/Playproof/streetlight-nyc"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="w-full h-9 px-3 rounded-lg border border-sl-border bg-sl-surface-alt text-sl-ink hover:opacity-90 transition inline-flex items-center justify-center gap-1.5 text-xs font-bold"
                  >
                    <span>{t("ctaGithub")}</span>
                    <ExternalLink className="w-3.5 h-3.5 shrink-0" />
                  </a>
                </div>
              )}

              <p className="text-xs text-sl-muted leading-snug">{t("disclaimer")}</p>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
