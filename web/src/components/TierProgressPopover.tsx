"use client";

import React from "react";
import { useTranslations } from "next-intl";
import { LogOut, X } from "lucide-react";
import type { UserProfile } from "@/lib/types";

interface TierProgressPopoverProps {
  user: UserProfile;
  onClose: () => void;
  onSignOut: () => void;
}

export function TierProgressPopover({
  user,
  onClose,
  onSignOut
}: TierProgressPopoverProps) {
  const tHud = useTranslations("hud");
  const tHeader = useTranslations("header");

  const capturesTarget = 5;
  const capturesPct = Math.min(100, Math.round((user.accepted_captures / capturesTarget) * 100));

  const canaryAcc =
    user.canary_total > 0
      ? Math.round((user.canary_correct / user.canary_total) * 100)
      : null;

  const totalResolved = user.accepted_captures + user.rejected_captures;
  const rejectionRate =
    totalResolved > 0 ? Math.round((user.rejected_captures / totalResolved) * 100) : 0;

  const tierName =
    user.trust_tier >= 3
      ? tHud("tier3Title")
      : user.trust_tier === 2
        ? tHud("tier2Title")
        : tHud("tier1Title");

  return (
    <div
      className="absolute right-0 mt-2 w-80 max-w-[92vw] rounded-xl border border-sl-border bg-sl-surface p-3.5 shadow-sl-hud z-50"
      data-testid="tier-progress-popover"
    >
      <div className="flex items-start justify-between gap-2 pb-2.5 mb-2.5 border-b border-sl-border">
        <div className="min-w-0">
          <div className="text-xs font-bold text-sl-ink">{tHud("title")}</div>
          <div className="text-xs text-sl-muted truncate">
            {user.handle} · {tierName} ({user.vote_weight.toFixed(2)}x)
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="w-6 h-6 rounded-md inline-flex items-center justify-center text-sl-muted hover:text-sl-ink hover:bg-sl-surface-alt shrink-0"
          aria-label={tHud("closeBtn")}
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>

      <div className="space-y-2.5 text-xs">
        <div>
          <div className="flex justify-between font-semibold mb-1">
            <span>{tHud("progressCaptures")}</span>
            <span>
              {user.accepted_captures} / {capturesTarget}
            </span>
          </div>
          <div className="h-2 rounded-full overflow-hidden bg-sl-surface-alt">
            <div
              className="h-full rounded-full transition-all"
              style={{ width: `${capturesPct}%`, backgroundColor: "var(--sl-amber)" }}
            />
          </div>
        </div>

        <div>
          <div className="flex justify-between font-semibold mb-1">
            <span>{tHud("progressCanaries")}</span>
            <span className={canaryAcc !== null && canaryAcc < 80 ? "text-sl-red" : "text-sl-emerald"}>
              {canaryAcc !== null
                ? `${canaryAcc}% (${user.canary_correct}/${user.canary_total})`
                : tHud("canaryPending")}
            </span>
          </div>
          <div className="h-2 rounded-full overflow-hidden bg-sl-surface-alt">
            <div
              className="h-full rounded-full transition-all"
              style={{
                width: `${canaryAcc ?? 0}%`,
                backgroundColor:
                  canaryAcc !== null && canaryAcc < 80 ? "var(--sl-red)" : "var(--sl-emerald)"
              }}
            />
          </div>
        </div>

        <div className="flex justify-between items-center px-2.5 py-1.5 rounded-lg bg-sl-surface-alt">
          <span className="font-medium text-sl-ink">{tHud("progressRejection")}</span>
          <span
            className={`font-bold ${rejectionRate >= 20 ? "text-sl-red" : "text-sl-emerald"}`}
          >
            {rejectionRate}%
          </span>
        </div>

        <div className="pt-1">
          <div className="text-xs font-bold uppercase tracking-wider text-sl-muted mb-1.5">
            {tHud("tier2UnlocksLabel")}
          </div>
          <div className="flex flex-wrap gap-1.5">
            <span className="px-2 py-0.5 rounded-md border text-xs font-semibold sl-badge-amber">
              {tHud("unlockRadar")}
            </span>
            <span className="px-2 py-0.5 rounded-md border text-xs font-semibold sl-badge-cobalt">
              {tHud("unlockWeight")}
            </span>
            <span className="px-2 py-0.5 rounded-md border text-xs font-semibold sl-badge-emerald">
              {tHud("unlockQuorum")}
            </span>
          </div>
        </div>

        <p className="text-xs leading-relaxed text-sl-muted pt-2 border-t border-sl-border">
          {tHud("bountyExplainer")}
        </p>

        <div className="pt-1 flex justify-end">
          <button
            type="button"
            onClick={onSignOut}
            className="h-7 px-2.5 rounded-lg border border-sl-border bg-sl-surface-alt hover:opacity-85 inline-flex items-center gap-1.5 text-xs font-semibold text-sl-ink"
            data-testid="popover-signout-btn"
          >
            <LogOut className="w-3.5 h-3.5" />
            <span>{tHeader("signOut")}</span>
          </button>
        </div>
      </div>
    </div>
  );
}
