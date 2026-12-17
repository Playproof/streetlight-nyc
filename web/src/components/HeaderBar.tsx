"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import {
  Calendar,
  ChevronDown,
  Download,
  HelpCircle,
  LogIn,
  LogOut,
  Moon,
  MoreHorizontal,
  Star,
  Sun,
  Wifi,
  WifiOff
} from "lucide-react";
import { API_BASE } from "@/lib/api";
import type { AspCalendarDay, SuiteApp, UserProfile } from "@/lib/types";
import { AspCalendarPopover } from "./AspCalendarPopover";
import { CurbSignIcon, StreetlightLogo, TransitTrainIcon } from "./Icons";
import { TierProgressPopover } from "./TierProgressPopover";

interface HeaderBarProps {
  suiteApp: SuiteApp;
  theme: "light" | "dark";
  isOnline: boolean;
  user: UserProfile | null;
  aspToday: AspCalendarDay | null;
  aspDays: AspCalendarDay[];
  aspCalendarFromCache: boolean;
  onSwitchLocale: (target: "en" | "es") => void;
  onToggleTheme: () => void;
  onOpenAuth: () => void;
  onSignOut: () => void;
  onOpenOnboarding: () => void;
}

export function HeaderBar({
  suiteApp,
  theme,
  isOnline,
  user,
  aspToday,
  aspDays,
  aspCalendarFromCache,
  onSwitchLocale,
  onToggleTheme,
  onOpenAuth,
  onSignOut,
  onOpenOnboarding
}: HeaderBarProps) {
  const locale = useLocale() as "en" | "es";
  const isAsp = suiteApp === "asp";
  const tHeader = useTranslations("header");
  const tAsp = useTranslations("asp");

  const [openMenu, setOpenMenu] = useState<"calendar" | "tier" | "overflow" | null>(null);

  const aspReason = aspToday
    ? locale === "es"
      ? aspToday.reason_es
      : aspToday.reason_en
    : null;

  return (
    <header className="relative z-30 border-b border-sl-border bg-sl-surface px-3 py-2 flex flex-wrap items-center justify-between gap-2 sl-no-print">
      {/* Left: Streetlight Mark + Suite Switcher */}
      <div className="flex items-center gap-2.5 min-w-0">
        <div className="flex items-center gap-2">
          <span className="w-8 h-8 rounded-lg bg-sl-ink text-sl-bg border border-sl-border inline-flex items-center justify-center shrink-0">
            <StreetlightLogo className="w-5 h-5" />
          </span>
          <div className="leading-tight">
            <h1 className="text-sm font-extrabold tracking-tight text-sl-ink whitespace-nowrap">
              {tHeader("brand")}
            </h1>
          </div>
        </div>

        <nav
          className="inline-flex items-center rounded-lg p-0.5 border border-sl-border bg-sl-surface-alt"
          aria-label={tHeader("suiteAria")}
        >
          <Link
            href={`/${locale}`}
            className={`h-7 px-2.5 rounded-md inline-flex items-center gap-1.5 text-xs font-semibold transition ${
              !isAsp
                ? "bg-sl-surface text-sl-ink border border-sl-border shadow-sm"
                : "text-sl-muted hover:text-sl-ink"
            }`}
            data-testid="suite-transit-link"
          >
            <TransitTrainIcon className="w-3.5 h-3.5" />
            <span>{tHeader("suiteTransit")}</span>
          </Link>
          <Link
            href={`/${locale}/asp`}
            className={`h-7 px-2.5 rounded-md inline-flex items-center gap-1.5 text-xs font-semibold transition ${
              isAsp
                ? "bg-sl-surface text-sl-ink border border-sl-border shadow-sm"
                : "text-sl-muted hover:text-sl-ink"
            }`}
            data-testid="suite-asp-link"
          >
            <CurbSignIcon className="w-3.5 h-3.5" />
            <span>{tHeader("suiteAsp")}</span>
          </Link>
        </nav>
      </div>

      {/* Right: ASP Status Pill, Network Pill, EN|ES, Help ?, Tier/Auth, Overflow */}
      <div className="flex items-center gap-1.5 flex-wrap">
        {isAsp && aspToday && (
          <div className="relative">
            <button
              type="button"
              onClick={() => setOpenMenu(openMenu === "calendar" ? null : "calendar")}
              className={`h-8 px-2.5 rounded-full border inline-flex items-center gap-1.5 text-xs font-semibold transition hover:opacity-90 ${
                aspToday.status === "IN_EFFECT" ? "sl-badge-amber" : "sl-badge-emerald"
              }`}
              data-testid="asp-status-banner"
            >
              <Calendar className="w-3.5 h-3.5 shrink-0" />
              <span className="truncate max-w-[180px] sm:max-w-none">
                {aspToday.status === "IN_EFFECT"
                  ? tAsp("bannerInEffect")
                  : aspToday.status === "SUSPENDED"
                    ? aspReason
                      ? `${tAsp("bannerSuspended")} · ${aspReason}`
                      : tAsp("bannerSuspended")
                    : tAsp("bannerNotInEffect")}
              </span>
              <span className="hidden xl:inline opacity-80">
                · {aspToday.meters_in_effect ? tAsp("metersActive") : tAsp("metersSuspended")}
              </span>
              <ChevronDown className="w-3.5 h-3.5 shrink-0" />
            </button>
            {openMenu === "calendar" && (
              <AspCalendarPopover
                days={aspDays}
                fromCache={aspCalendarFromCache}
                onClose={() => setOpenMenu(null)}
              />
            )}
          </div>
        )}

        <span
          className={`h-7 px-2 rounded-full border inline-flex items-center gap-1 text-xs font-bold ${
            isOnline ? "sl-badge-emerald" : "sl-badge-amber"
          }`}
          data-testid="network-status-pill"
        >
          {isOnline ? <Wifi className="w-3.5 h-3.5" /> : <WifiOff className="w-3.5 h-3.5" />}
          <span className="hidden sm:inline">
            {isOnline ? tHeader("online") : tHeader("offline")}
          </span>
          <span className="sm:hidden">
            {isOnline ? tHeader("online") : tHeader("offlineShort")}
          </span>
        </span>

        <div
          className="inline-flex rounded-lg border border-sl-border bg-sl-surface-alt p-0.5"
          role="group"
          aria-label={tHeader("languageAria")}
        >
          <button
            type="button"
            onClick={() => onSwitchLocale("en")}
            className={`h-7 px-2 rounded-md text-xs font-bold transition ${
              locale === "en" ? "bg-sl-ink text-sl-bg" : "text-sl-muted hover:text-sl-ink"
            }`}
            data-testid="locale-en-btn"
          >
            EN
          </button>
          <button
            type="button"
            onClick={() => onSwitchLocale("es")}
            className={`h-7 px-2 rounded-md text-xs font-bold transition ${
              locale === "es" ? "bg-sl-ink text-sl-bg" : "text-sl-muted hover:text-sl-ink"
            }`}
            data-testid="locale-es-btn"
          >
            ES
          </button>
        </div>

        <button
          type="button"
          onClick={() => {
            setOpenMenu(null);
            onOpenOnboarding();
          }}
          className="w-8 h-8 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt inline-flex items-center justify-center text-sl-ink transition"
          title={tHeader("howItWorksAria")}
          aria-label={tHeader("howItWorksAria")}
          data-testid="open-onboarding-btn"
        >
          <HelpCircle className="w-4 h-4" />
        </button>

        {user ? (
          <div className="relative">
            <button
              type="button"
              onClick={() => setOpenMenu(openMenu === "tier" ? null : "tier")}
              className="h-8 px-2.5 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt inline-flex items-center gap-1.5 text-xs font-bold text-sl-ink transition"
              data-testid="user-profile-strip"
            >
              <Star className="w-3.5 h-3.5 text-sl-amber shrink-0" />
              <span>{tHeader("tierShort", { tier: user.trust_tier })}</span>
              <span
                className="px-1.5 py-0.5 rounded text-xs font-bold sl-badge-amber"
                data-testid="user-points-badge"
              >
                {tHeader("points", { pts: user.points_balance })}
              </span>
              {user.points_pending > 0 && (
                <span className="text-xs font-semibold text-sl-muted">
                  {tHeader("pendingPoints", { pts: user.points_pending })}
                </span>
              )}
            </button>
            {openMenu === "tier" && (
              <TierProgressPopover
                user={user}
                onClose={() => setOpenMenu(null)}
                onSignOut={() => {
                  setOpenMenu(null);
                  onSignOut();
                }}
              />
            )}
          </div>
        ) : (
          <button
            type="button"
            onClick={() => {
              setOpenMenu(null);
              onOpenAuth();
            }}
            className="h-8 px-2.5 rounded-lg bg-sl-ink text-sl-bg hover:opacity-90 inline-flex items-center gap-1.5 text-xs font-bold transition"
            data-testid="open-signin-btn"
          >
            <LogIn className="w-3.5 h-3.5" />
            <span>{tHeader("signIn")}</span>
          </button>
        )}

        {/* Overflow menu for Theme, CC BY 4.0 GeoJSON, and Sign Out */}
        <div className="relative">
          <button
            type="button"
            onClick={() => setOpenMenu(openMenu === "overflow" ? null : "overflow")}
            className="w-8 h-8 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt inline-flex items-center justify-center text-sl-ink transition"
            aria-label={tHeader("moreMenuAria")}
            data-testid="overflow-menu-btn"
          >
            <MoreHorizontal className="w-4 h-4" />
          </button>

          {openMenu === "overflow" && (
            <div className="absolute right-0 mt-2 w-60 rounded-xl border border-sl-border bg-sl-surface p-2 shadow-sl-hud z-50 space-y-1">
              <button
                type="button"
                onClick={() => {
                  onToggleTheme();
                  setOpenMenu(null);
                }}
                className="w-full h-9 px-2.5 rounded-lg bg-sl-surface-alt hover:opacity-85 flex items-center gap-2 text-xs font-semibold text-sl-ink"
                data-testid="theme-toggle-btn"
              >
                {theme === "light" ? <Moon className="w-4 h-4" /> : <Sun className="w-4 h-4" />}
                <span>{theme === "light" ? tHeader("themeDark") : tHeader("themeLight")}</span>
              </button>

              <a
                href={`${API_BASE}/export/verified.geojson?module=${suiteApp}`}
                target="_blank"
                rel="noreferrer"
                onClick={() => setOpenMenu(null)}
                className="w-full h-9 px-2.5 rounded-lg bg-sl-surface-alt hover:opacity-85 flex items-center gap-2 text-xs font-semibold text-sl-ink"
                data-testid="geojson-export-link"
              >
                <Download className="w-4 h-4" />
                <span>{tHeader("geojsonLink")}</span>
              </a>

              {user && (
                <button
                  type="button"
                  onClick={() => {
                    setOpenMenu(null);
                    onSignOut();
                  }}
                  className="w-full h-9 px-2.5 rounded-lg bg-sl-surface-alt hover:opacity-85 flex items-center gap-2 text-xs font-semibold text-sl-red"
                >
                  <LogOut className="w-4 h-4" />
                  <span>{tHeader("signOut")}</span>
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
