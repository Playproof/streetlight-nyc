"use client";

import React from "react";
import { useTranslations } from "next-intl";
import { Camera, CheckSquare, X } from "lucide-react";
import { StreetlightLogo, TicketShieldIcon } from "./Icons";

interface OnboardingModalProps {
  onClose: () => void;
}

export function OnboardingModal({ onClose }: OnboardingModalProps) {
  const t = useTranslations("onboarding");

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      data-testid="onboarding-modal"
    >
      <div className="w-full max-w-2xl rounded-2xl border border-sl-border bg-sl-surface p-5 space-y-4 shadow-sl-hud max-h-[90vh] overflow-y-auto">
        <div className="flex items-start justify-between gap-3">
          <div>
            <div className="inline-flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-sl-amber-ink mb-1">
              <StreetlightLogo className="w-4 h-4" />
              <span>STREETLIGHT.NYC</span>
            </div>
            <h2 className="text-lg font-bold text-sl-ink">{t("title")}</h2>
            <p className="text-xs text-sl-muted mt-0.5">{t("subtitle")}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="w-8 h-8 rounded-lg border border-sl-border inline-flex items-center justify-center text-sl-muted hover:text-sl-ink shrink-0"
            aria-label={t("startBtn")}
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div className="rounded-xl border border-sl-border bg-sl-bg p-3.5 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="w-9 h-9 rounded-lg border inline-flex items-center justify-center sl-badge-amber">
                <Camera className="w-4 h-4" />
              </span>
              <span className="px-2 py-0.5 rounded-full border text-xs font-bold sl-badge-amber">
                {t("step1Badge")}
              </span>
            </div>
            <div className="text-sm font-bold text-sl-ink">{t("step1Title")}</div>
            <p className="text-xs leading-relaxed text-sl-muted">{t("step1Body")}</p>
          </div>

          <div className="rounded-xl border border-sl-border bg-sl-bg p-3.5 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="w-9 h-9 rounded-lg border inline-flex items-center justify-center sl-badge-cobalt">
                <CheckSquare className="w-4 h-4" />
              </span>
              <span className="px-2 py-0.5 rounded-full border text-xs font-bold sl-badge-cobalt">
                {t("step2Badge")}
              </span>
            </div>
            <div className="text-sm font-bold text-sl-ink">{t("step2Title")}</div>
            <p className="text-xs leading-relaxed text-sl-muted">{t("step2Body")}</p>
          </div>

          <div className="rounded-xl border border-sl-border bg-sl-bg p-3.5 space-y-2">
            <div className="flex items-center justify-between gap-2">
              <span className="w-9 h-9 rounded-lg border inline-flex items-center justify-center sl-badge-emerald">
                <TicketShieldIcon className="w-4 h-4" />
              </span>
              <span className="px-2 py-0.5 rounded-full border text-xs font-bold sl-badge-emerald">
                {t("step3Badge")}
              </span>
            </div>
            <div className="text-sm font-bold text-sl-ink">{t("step3Title")}</div>
            <p className="text-xs leading-relaxed text-sl-muted">{t("step3Body")}</p>
          </div>
        </div>

        <div className="flex justify-end pt-1">
          <button
            type="button"
            onClick={onClose}
            className="h-9 px-5 rounded-lg bg-sl-ink text-sl-bg text-xs font-bold hover:opacity-90 transition"
            data-testid="onboarding-start-btn"
          >
            {t("startBtn")}
          </button>
        </div>
      </div>
    </div>
  );
}

interface OnboardingInlineBannerProps {
  onExpand: () => void;
  onDismiss: () => void;
}

export function OnboardingInlineBanner({ onExpand, onDismiss }: OnboardingInlineBannerProps) {
  const t = useTranslations("onboarding");

  return (
    <div
      className="rounded-xl border border-sl-border bg-sl-bg p-3 space-y-2"
      data-testid="onboarding-inline-banner"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="inline-flex items-center gap-1.5 text-xs font-bold text-sl-ink">
          <StreetlightLogo className="w-4 h-4" />
          <span>{t("title")}</span>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={onExpand}
            className="h-6 px-2 rounded-md border border-sl-border bg-sl-surface text-xs font-semibold text-sl-ink hover:opacity-85"
          >
            {t("expandGuideBtn")}
          </button>
          <button
            type="button"
            onClick={onDismiss}
            className="w-6 h-6 rounded-md inline-flex items-center justify-center text-sl-muted hover:text-sl-ink"
            aria-label={t("dismissBtn")}
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>
      <div className="grid grid-cols-3 gap-1.5 text-xs">
        <div className="rounded-lg bg-sl-surface border border-sl-border p-2">
          <div className="font-bold text-sl-ink truncate">{t("step1Short")}</div>
          <div className="text-sl-amber-ink font-semibold">{t("step1Badge")}</div>
        </div>
        <div className="rounded-lg bg-sl-surface border border-sl-border p-2">
          <div className="font-bold text-sl-ink truncate">{t("step2Short")}</div>
          <div className="text-sl-cobalt font-semibold">{t("step2Badge")}</div>
        </div>
        <div className="rounded-lg bg-sl-surface border border-sl-border p-2">
          <div className="font-bold text-sl-ink truncate">{t("step3Short")}</div>
          <div className="text-sl-emerald font-semibold">{t("step3Badge")}</div>
        </div>
      </div>
    </div>
  );
}
