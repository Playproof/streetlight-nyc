"use client";

import React from "react";
import { useLocale, useTranslations } from "next-intl";
import { Inbox, X } from "lucide-react";
import type { AspCalendarDay } from "@/lib/types";

interface AspCalendarPopoverProps {
  days: AspCalendarDay[];
  fromCache: boolean;
  onClose: () => void;
}

export function AspCalendarPopover({ days, fromCache, onClose }: AspCalendarPopoverProps) {
  const locale = useLocale() as "en" | "es";
  const tAsp = useTranslations("asp");

  return (
    <div
      className="absolute right-0 mt-2 w-80 max-w-[92vw] rounded-xl border border-sl-border bg-sl-surface p-3 shadow-sl-hud z-50"
      data-testid="asp-calendar-popover"
    >
      <div className="flex items-center justify-between gap-2 pb-2 mb-2 border-b border-sl-border">
        <span className="text-xs font-bold text-sl-ink">{tAsp("calendarTitle")}</span>
        <button
          type="button"
          onClick={onClose}
          className="w-6 h-6 rounded-md inline-flex items-center justify-center text-sl-muted hover:text-sl-ink hover:bg-sl-surface-alt"
          aria-label={tAsp("dossierCloseBtn")}
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>

      <div className="space-y-1.5 max-h-64 overflow-y-auto sl-scroll-thin pr-0.5">
        {days.slice(0, 10).map((d) => {
          const reason = locale === "es" ? d.reason_es : d.reason_en;
          const isSuspended = d.status !== "IN_EFFECT";
          return (
            <div
              key={d.date}
              className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-sl-surface-alt text-xs"
            >
              <div className="min-w-0">
                <div className="font-semibold text-sl-ink">{d.date}</div>
                <div className="text-sl-muted truncate">
                  {reason ||
                    (d.meters_in_effect ? tAsp("metersActive") : tAsp("metersSuspended"))}
                </div>
              </div>
              <span
                className={`px-2 py-0.5 rounded-full text-xs font-semibold border whitespace-nowrap shrink-0 ${
                  isSuspended ? "sl-badge-emerald" : "sl-badge-amber"
                }`}
              >
                {isSuspended ? tAsp("calendarSuspended") : tAsp("calendarInEffect")}
              </span>
            </div>
          );
        })}
      </div>

      <div className="mt-2.5 pt-2 border-t border-sl-border flex items-center justify-between gap-2 text-xs text-sl-muted">
        <span className="inline-flex items-center gap-1.5">
          <Inbox className="w-3.5 h-3.5" />
          <span>{fromCache ? tAsp("calendarOfflineNote") : tAsp("calendarSourceLabel")}</span>
        </span>
      </div>
    </div>
  );
}
