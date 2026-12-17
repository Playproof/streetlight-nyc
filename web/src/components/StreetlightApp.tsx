"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { usePathname, useRouter } from "next/navigation";
import { CheckSquare, Inbox, MapPin, X } from "lucide-react";
import {
  acquireLiveGps,
  apiFetch,
  fetchAspCalendarWithOfflineFallback,
  fetchCurrentUser,
  fetchNearbyAssetsWithOfflineFallback,
  flushSubmissionOutbox,
  logoutSession,
  mintUndergroundSessionToken,
  requestMagicLink,
  verifyMagicLink
} from "@/lib/api";
import { isInsideNyc } from "@/lib/geosearch";
import {
  offlineDb,
  type ActiveBreadcrumb,
  type OutboxSubmission
} from "@/lib/offlineDb";
import type {
  AspCalendarDay,
  AssetKind,
  NearbyAsset,
  SuiteApp,
  UserProfile
} from "@/lib/types";
import { AssetCard } from "./AssetCard";
import { AuthDrawer } from "./AuthDrawer";
import { CameraCaptureModal } from "./CameraCaptureModal";
import { HeaderBar } from "./HeaderBar";
import { MapCanvas } from "./MapCanvas";
import { OnboardingInlineBanner, OnboardingModal } from "./OnboardingModal";
import { OutboxPanel } from "./OutboxPanel";
import { SupportControl } from "./SupportControl";
import { SwipeQueuePanel } from "./SwipeQueuePanel";
import { TicketShieldModal } from "./TicketShieldModal";

const DEFAULT_CENTERS: Record<SuiteApp, { lat: number; lon: number }> = {
  transit: { lat: 40.775036, lon: -73.912034 }, // Astoria-Ditmars (Elevated)
  asp: { lat: 40.691054, lon: -73.99391 } // Clinton St (Brooklyn Heights)
};

const ONBOARDING_STORAGE_KEY = "streetlight_onboarding_dismissed_v1";

function b64UrlToBytes(b64url: string): Uint8Array {
  const padded = b64url.replace(/-/g, "+").replace(/_/g, "/");
  const bin = window.atob(padded + "===".slice((padded.length + 3) % 4));
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}

function bufToB64Url(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  let bin = "";
  for (let i = 0; i < bytes.byteLength; i++) bin += String.fromCharCode(bytes[i]);
  return window
    .btoa(bin)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

interface StreetlightAppProps {
  suiteApp?: SuiteApp;
  donateUrl?: string;
}

export function StreetlightApp({
  suiteApp = "transit",
  donateUrl = ""
}: StreetlightAppProps) {
  const locale = useLocale() as "en" | "es";
  const router = useRouter();
  const pathname = usePathname();
  const isAsp = suiteApp === "asp";

  const tHeader = useTranslations("header");
  const tAuth = useTranslations("auth");
  const tBread = useTranslations("breadcrumb");
  const tMap = useTranslations("map");

  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [isOnline, setIsOnline] = useState<boolean>(true);
  const [activeTab, setActiveTab] = useState<"map" | "review" | "outbox">("map");
  const [mobileSheet, setMobileSheet] = useState<"peek" | "half" | "full">("half");

  const [user, setUser] = useState<UserProfile | null>(null);
  const [showAuthDrawer, setShowAuthDrawer] = useState(false);
  const [emailInput, setEmailInput] = useState("");
  const [tokenInput, setTokenInput] = useState("");
  const [passkeyHandle, setPasskeyHandle] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);
  const [gpsErrorBanner, setGpsErrorBanner] = useState<string | null>(null);

  const [showOnboardingModal, setShowOnboardingModal] = useState(false);
  const [showOnboardingInline, setShowOnboardingInline] = useState(false);

  const [center, setCenter] = useState<{ lat: number; lon: number }>(DEFAULT_CENTERS[suiteApp]);
  const [gpsCoords, setGpsCoords] = useState<{
    lat: number;
    lon: number;
    accuracy: number;
  } | null>(null);
  const [outsideNycBanner, setOutsideNycBanner] = useState(false);

  const [kindFilter, setKindFilter] = useState<"all" | AssetKind>("all");
  const [assets, setAssets] = useState<NearbyAsset[]>([]);
  const [fromOfflineCache, setFromOfflineCache] = useState(false);
  const [selectedAsset, setSelectedAsset] = useState<NearbyAsset | null>(null);
  const [captureTarget, setCaptureTarget] = useState<NearbyAsset | null>(null);
  const [ticketShieldAssetId, setTicketShieldAssetId] = useState<string | null>(null);

  const [aspToday, setAspToday] = useState<AspCalendarDay | null>(null);
  const [aspDays, setAspDays] = useState<AspCalendarDay[]>([]);
  const [aspCalendarFromCache, setAspCalendarFromCache] = useState(false);

  const [breadcrumb, setBreadcrumb] = useState<ActiveBreadcrumb | null>(null);
  const [nowTickMs, setNowTickMs] = useState<number>(() => Date.now());
  const [outboxItems, setOutboxItems] = useState<OutboxSubmission[]>([]);
  const [flushing, setFlushing] = useState(false);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
  }, [theme]);

  // First-visit inline 3-step game-loop banner (non-blocking)
  useEffect(() => {
    try {
      const dismissed = window.localStorage.getItem(ONBOARDING_STORAGE_KEY);
      if (!dismissed) {
        setShowOnboardingInline(true);
      }
    } catch {
      // Ignore storage errors in private browsing
    }
  }, []);

  const dismissOnboarding = useCallback(() => {
    setShowOnboardingInline(false);
    setShowOnboardingModal(false);
    try {
      window.localStorage.setItem(ONBOARDING_STORAGE_KEY, "1");
    } catch {
      // Ignore storage errors
    }
  }, []);

  const refreshLocalStores = useCallback(async () => {
    const [bc, ob] = await Promise.all([
      offlineDb.breadcrumbs.get("active"),
      offlineDb.outbox.orderBy("local_id").toArray()
    ]);
    setBreadcrumb(bc ?? null);
    setOutboxItems(ob);
  }, []);

  const refreshUser = useCallback(async () => {
    const u = await fetchCurrentUser();
    if (u) setUser(u);
  }, []);

  const loadAssets = useCallback(
    async (lat: number, lon: number) => {
      const { assets: loaded, fromCache } = await fetchNearbyAssetsWithOfflineFallback(
        lat,
        lon,
        1200,
        suiteApp
      );
      setAssets(loaded);
      setFromOfflineCache(fromCache);
    },
    [suiteApp]
  );

  const loadAspCalendar = useCallback(async () => {
    if (!isAsp) return;
    const { today, days, fromCache } = await fetchAspCalendarWithOfflineFallback(14);
    setAspToday(today);
    setAspDays(days);
    setAspCalendarFromCache(fromCache);
  }, [isAsp]);

  // Initial mount: auth, offline stores, live GPS auto-centering inside NYC, and ASP calendar
  useEffect(() => {
    setIsOnline(typeof navigator !== "undefined" ? navigator.onLine : true);
    refreshUser();
    refreshLocalStores();
    loadAspCalendar();

    acquireLiveGps().then((fix) => {
      if (!fix) return;
      setGpsCoords(fix);
      if (isInsideNyc(fix.lat, fix.lon)) {
        setOutsideNycBanner(false);
        setCenter((prev) =>
          Math.abs(prev.lat - fix.lat) < 0.00005 && Math.abs(prev.lon - fix.lon) < 0.00005
            ? prev
            : { lat: fix.lat, lon: fix.lon }
        );
      } else {
        setOutsideNycBanner(true);
      }
    });

    const timer = window.setInterval(() => setNowTickMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [loadAspCalendar, refreshLocalStores, refreshUser]);

  useEffect(() => {
    loadAssets(center.lat, center.lon);
  }, [center.lat, center.lon, loadAssets]);

  useEffect(() => {
    const handleOnline = async () => {
      setIsOnline(true);
      setFlushing(true);
      try {
        await flushSubmissionOutbox(false);
        await refreshLocalStores();
        await refreshUser();
        await loadAssets(center.lat, center.lon);
        await loadAspCalendar();
      } finally {
        setFlushing(false);
      }
    };
    const handleOffline = () => setIsOnline(false);

    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);
    return () => {
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
    };
  }, [center.lat, center.lon, loadAssets, loadAspCalendar, refreshLocalStores, refreshUser]);

  function switchLocale(targetLocale: "en" | "es") {
    if (targetLocale === locale) return;
    const segments = (pathname || "/").split("/").filter(Boolean);
    if (segments[0] === "en" || segments[0] === "es") {
      segments[0] = targetLocale;
    } else {
      segments.unshift(targetLocale);
    }
    router.push(`/${segments.join("/")}`);
  }

  async function handleLocateMe() {
    const fix = await acquireLiveGps();
    if (!fix) {
      setGpsErrorBanner(tBread("gpsRequiredForLock"));
      return;
    }
    setGpsErrorBanner(null);
    setGpsCoords(fix);
    if (isInsideNyc(fix.lat, fix.lon)) {
      setOutsideNycBanner(false);
      setCenter({ lat: fix.lat, lon: fix.lon });
    } else {
      setOutsideNycBanner(true);
    }
  }

  async function handleSendMagicLink(e: React.FormEvent) {
    e.preventDefault();
    setAuthBusy(true);
    setAuthError(null);
    try {
      const res = await requestMagicLink(emailInput, locale);
      if (res.dev_token) setTokenInput(res.dev_token);
    } catch {
      setAuthError(tAuth("errorAuth"));
    } finally {
      setAuthBusy(false);
    }
  }

  async function handleVerifyToken(e: React.FormEvent) {
    e.preventDefault();
    setAuthBusy(true);
    setAuthError(null);
    try {
      const res = await verifyMagicLink(tokenInput);
      setUser(res.user);
      setShowAuthDrawer(false);
      setTokenInput("");
    } catch {
      setAuthError(tAuth("errorAuth"));
    } finally {
      setAuthBusy(false);
    }
  }

  async function handlePasskeyRegister() {
    setAuthBusy(true);
    setAuthError(null);
    try {
      const optRes = await apiFetch(
        `/auth/passkey/register/options?preferred_locale=${locale}`,
        { method: "POST" }
      );
      if (!optRes.ok) throw new Error("PASSKEY_OPTS_ERR");
      const { options } = await optRes.json();
      const challengeStr: string = options.challenge;
      const pubKey: PublicKeyCredentialCreationOptions = {
        ...options,
        challenge: b64UrlToBytes(options.challenge) as BufferSource,
        user: {
          ...options.user,
          id: b64UrlToBytes(options.user.id) as BufferSource
        }
      };
      const cred = (await navigator.credentials.create({
        publicKey: pubKey
      })) as PublicKeyCredential | null;
      if (!cred) throw new Error("PASSKEY_CANCELLED");
      const attResp = cred.response as AuthenticatorAttestationResponse;
      const verRes = await apiFetch("/auth/passkey/register/verify", {
        method: "POST",
        body: JSON.stringify({
          challenge: challengeStr,
          credential: {
            id: cred.id,
            rawId: bufToB64Url(cred.rawId),
            type: cred.type,
            response: {
              attestationObject: bufToB64Url(attResp.attestationObject),
              clientDataJSON: bufToB64Url(attResp.clientDataJSON)
            }
          }
        })
      });
      if (!verRes.ok) throw new Error("PASSKEY_VERIFY_ERR");
      const data = await verRes.json();
      setUser(data.user);
      setShowAuthDrawer(false);
    } catch {
      setAuthError(tAuth("errorAuth"));
    } finally {
      setAuthBusy(false);
    }
  }

  async function handlePasskeyLogin() {
    if (!passkeyHandle.trim()) return;
    setAuthBusy(true);
    setAuthError(null);
    try {
      const optRes = await apiFetch("/auth/passkey/login/options", {
        method: "POST",
        body: JSON.stringify({ handle: passkeyHandle.trim() })
      });
      if (!optRes.ok) throw new Error("PASSKEY_LOGIN_OPTS_ERR");
      const { options } = await optRes.json();
      const challengeStr: string = options.challenge;
      const pubKey: PublicKeyCredentialRequestOptions = {
        ...options,
        challenge: b64UrlToBytes(options.challenge) as BufferSource,
        allowCredentials: (options.allowCredentials || []).map(
          (c: { id: string; type: PublicKeyCredentialType }) => ({
            ...c,
            id: b64UrlToBytes(c.id) as BufferSource
          })
        )
      };
      const cred = (await navigator.credentials.get({
        publicKey: pubKey
      })) as PublicKeyCredential | null;
      if (!cred) throw new Error("PASSKEY_LOGIN_CANCELLED");
      const assertResp = cred.response as AuthenticatorAssertionResponse;
      const verRes = await apiFetch("/auth/passkey/login/verify", {
        method: "POST",
        body: JSON.stringify({
          challenge: challengeStr,
          credential: {
            id: cred.id,
            rawId: bufToB64Url(cred.rawId),
            type: cred.type,
            response: {
              authenticatorData: bufToB64Url(assertResp.authenticatorData),
              clientDataJSON: bufToB64Url(assertResp.clientDataJSON),
              signature: bufToB64Url(assertResp.signature),
              userHandle: assertResp.userHandle
                ? bufToB64Url(assertResp.userHandle)
                : null
            }
          }
        })
      });
      if (!verRes.ok) throw new Error("PASSKEY_LOGIN_VERIFY_ERR");
      const data = await verRes.json();
      setUser(data.user);
      setShowAuthDrawer(false);
    } catch {
      setAuthError(tAuth("errorAuth"));
    } finally {
      setAuthBusy(false);
    }
  }

  async function handleLockEntranceBreadcrumb(entrance: NearbyAsset) {
    if (!entrance.complex_id) return;
    const fix = gpsCoords || (await acquireLiveGps());
    if (!fix) {
      setGpsErrorBanner(tBread("gpsRequiredForLock"));
      return;
    }
    setGpsErrorBanner(null);
    setGpsCoords(fix);

    let serverToken: string | null = null;
    if (isOnline && user) {
      serverToken = await mintUndergroundSessionToken({
        complex_id: entrance.complex_id,
        entrance_anchor_id: entrance.asset_id,
        lat: fix.lat,
        lon: fix.lon,
        gps_accuracy_m: fix.accuracy
      });
    }

    const record: ActiveBreadcrumb = {
      id: "active",
      entrance_anchor_id: entrance.asset_id,
      complex_id: entrance.complex_id,
      stop_name: String(entrance.official_meta.stop_name || entrance.external_key),
      locked_at_ms: Date.now(),
      capture_token: serverToken
    };
    await offlineDb.breadcrumbs.put(record);
    setBreadcrumb(record);
  }

  async function handleClearBreadcrumb() {
    await offlineDb.breadcrumbs.delete("active");
    setBreadcrumb(null);
  }

  async function handleManualFlush() {
    setFlushing(true);
    try {
      await flushSubmissionOutbox(true);
      await refreshLocalStores();
      await refreshUser();
      await loadAssets(center.lat, center.lon);
    } finally {
      setFlushing(false);
    }
  }

  const filteredAssets = useMemo(() => {
    if (kindFilter === "all") return assets;
    return assets.filter((a) => a.kind === kindFilter);
  }, [assets, kindFilter]);

  const liveNycGps = useMemo(() => {
    if (!gpsCoords) return null;
    return isInsideNyc(gpsCoords.lat, gpsCoords.lon) ? gpsCoords : null;
  }, [gpsCoords]);

  const breadcrumbRemainingSec = breadcrumb
    ? Math.max(0, 600 - Math.floor((nowTickMs - breadcrumb.locked_at_ms) / 1000))
    : 0;

  const mobileSheetHeightClass =
    mobileSheet === "peek"
      ? "max-h-[160px]"
      : mobileSheet === "full"
        ? "max-h-[76vh]"
        : "max-h-[46vh]";

  return (
    <div className="min-h-screen lg:h-screen flex flex-col bg-sl-bg text-sl-ink">
      <HeaderBar
        suiteApp={suiteApp}
        theme={theme}
        isOnline={isOnline}
        user={user}
        aspToday={aspToday}
        aspDays={aspDays}
        aspCalendarFromCache={aspCalendarFromCache}
        onSwitchLocale={switchLocale}
        onToggleTheme={() => setTheme(theme === "light" ? "dark" : "light")}
        onOpenAuth={() => setShowAuthDrawer(!showAuthDrawer)}
        onSignOut={async () => {
          await logoutSession();
          setUser(null);
          await refreshLocalStores();
        }}
        onOpenOnboarding={() => setShowOnboardingModal(true)}
      />

      {gpsErrorBanner && (
        <div className="px-4 py-2 border-b text-xs font-semibold flex items-center justify-between gap-2 sl-badge-red sl-no-print">
          <span>{gpsErrorBanner}</span>
          <button
            type="button"
            onClick={() => setGpsErrorBanner(null)}
            className="p-0.5 rounded hover:opacity-75"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {!isAsp && breadcrumb && (
        <div
          className="px-4 py-2 border-b border-sl-amber flex flex-wrap items-center justify-between gap-2 text-xs font-semibold sl-badge-amber sl-no-print"
          data-testid="active-breadcrumb-bar"
        >
          <div>
            <strong>{tBread("bannerTitle")}</strong> ·{" "}
            {tBread("complexLabel", {
              id: breadcrumb.complex_id,
              name: breadcrumb.stop_name
            })}
          </div>
          <div className="flex items-center gap-2">
            <span className="font-mono font-bold">
              {breadcrumbRemainingSec > 0
                ? tBread("remainingLabel", { sec: breadcrumbRemainingSec })
                : tBread("expiredLabel")}
            </span>
            <button
              type="button"
              onClick={handleClearBreadcrumb}
              className="h-7 px-2.5 rounded-lg border border-sl-border bg-sl-surface text-sl-ink text-xs font-semibold"
            >
              {tBread("clearBtn")}
            </button>
          </div>
        </div>
      )}

      {showAuthDrawer && !user && (
        <AuthDrawer
          emailInput={emailInput}
          tokenInput={tokenInput}
          passkeyHandle={passkeyHandle}
          authBusy={authBusy}
          authError={authError}
          onEmailChange={setEmailInput}
          onTokenChange={setTokenInput}
          onPasskeyHandleChange={setPasskeyHandle}
          onSendMagicLink={handleSendMagicLink}
          onVerifyToken={handleVerifyToken}
          onPasskeyRegister={handlePasskeyRegister}
          onPasskeyLogin={handlePasskeyLogin}
          onClose={() => setShowAuthDrawer(false)}
        />
      )}

      {/* Map-First Full-Bleed Workspace: Desktop 1.35fr / 1fr Split, Mobile Map + Peekable Sheet */}
      <main className="flex-1 min-h-0 flex flex-col lg:grid lg:grid-cols-[1.35fr_1fr] overflow-hidden sl-no-print">
        <MapCanvas
          suiteApp={suiteApp}
          theme={theme}
          center={center}
          userGps={liveNycGps}
          outsideNycBanner={outsideNycBanner}
          assets={filteredAssets}
          kindFilter={kindFilter}
          selectedAssetId={selectedAsset?.asset_id ?? null}
          fromOfflineCache={fromOfflineCache}
          onKindFilterChange={setKindFilter}
          onSelectAsset={(a) => {
            setSelectedAsset(a);
            setActiveTab("map");
            if (mobileSheet === "peek") setMobileSheet("half");
          }}
          onJumpToLocation={(coords) => {
            setOutsideNycBanner(false);
            setCenter(coords);
          }}
          onLocateMe={handleLocateMe}
          onDismissOutsideNyc={() => setOutsideNycBanner(false)}
        />

        {/* Contextual Side Rail (Desktop) / Peekable Sheet (Mobile) */}
        <aside
          className={`flex flex-col border-t lg:border-t-0 lg:border-l border-sl-border bg-sl-surface min-h-0 transition-all lg:max-h-none ${mobileSheetHeightClass}`}
        >
          {/* Mobile Peek / Half / Full Controls */}
          <div className="flex lg:hidden items-center justify-between px-3 py-1.5 border-b border-sl-border shrink-0">
            <div className="w-8 h-1 rounded-full bg-sl-ink opacity-25" />
            <div className="flex items-center gap-1">
              {(["peek", "half", "full"] as const).map((mode) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setMobileSheet(mode)}
                  className={`h-6 px-2 rounded text-xs font-semibold ${
                    mobileSheet === mode ? "bg-sl-ink text-sl-bg" : "text-sl-muted"
                  }`}
                >
                  {mode === "peek"
                    ? tMap("sheetPeek")
                    : mode === "half"
                      ? tMap("sheetHalf")
                      : tMap("sheetFull")}
                </button>
              ))}
            </div>
          </div>

          {/* Compact 3-Tab Rail Switcher */}
          <nav className="grid grid-cols-3 gap-1 p-1.5 border-b border-sl-border bg-sl-surface-alt shrink-0">
            <button
              type="button"
              onClick={() => {
                if (activeTab !== "map") {
                  loadAssets(center.lat, center.lon);
                }
                setActiveTab("map");
              }}
              className={`h-8 rounded-lg inline-flex items-center justify-center gap-1.5 text-xs font-semibold transition ${
                activeTab === "map"
                  ? "bg-sl-surface text-sl-ink border border-sl-border shadow-sm"
                  : "text-sl-muted hover:text-sl-ink"
              }`}
              data-testid="tab-map-btn"
            >
              <MapPin className="w-3.5 h-3.5 shrink-0" />
              <span className="truncate">{tHeader("navMap")}</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("review")}
              className={`h-8 rounded-lg inline-flex items-center justify-center gap-1.5 text-xs font-semibold transition ${
                activeTab === "review"
                  ? "bg-sl-surface text-sl-ink border border-sl-border shadow-sm"
                  : "text-sl-muted hover:text-sl-ink"
              }`}
              data-testid="tab-review-btn"
            >
              <CheckSquare className="w-3.5 h-3.5 shrink-0" />
              <span className="truncate">{tHeader("navReview")}</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("outbox")}
              className={`h-8 rounded-lg inline-flex items-center justify-center gap-1.5 text-xs font-semibold transition ${
                activeTab === "outbox"
                  ? "bg-sl-surface text-sl-ink border border-sl-border shadow-sm"
                  : "text-sl-muted hover:text-sl-ink"
              }`}
              data-testid="tab-outbox-btn"
            >
              <Inbox className="w-3.5 h-3.5 shrink-0" />
              <span className="truncate">
                {tHeader("navOutbox")} ({outboxItems.length})
              </span>
            </button>
          </nav>

          {/* Rail Content */}
          <div className="flex-1 overflow-y-auto sl-scroll-thin p-3 lg:pb-16 space-y-2.5">
            {activeTab === "map" && (
              <>
                {showOnboardingInline && (
                  <OnboardingInlineBanner
                    onExpand={() => setShowOnboardingModal(true)}
                    onDismiss={dismissOnboarding}
                  />
                )}

                <div className="flex items-center justify-between px-0.5">
                  <span className="text-xs font-bold uppercase tracking-wider text-sl-muted">
                    {isAsp ? tMap("nearbyAspHeading") : tMap("nearbyTransitHeading")} (
                    {filteredAssets.length})
                  </span>
                </div>

                <div className="space-y-2" data-testid="asset-list">
                  {filteredAssets.length === 0 ? (
                    <div className="rounded-xl border border-sl-border bg-sl-bg p-5 text-center text-xs text-sl-muted">
                      {tMap("emptyNearby")}
                    </div>
                  ) : (
                    filteredAssets.map((asset) => (
                      <AssetCard
                        key={asset.asset_id}
                        asset={asset}
                        selected={selectedAsset?.asset_id === asset.asset_id}
                        isSignedIn={Boolean(user)}
                        onSelect={() => setSelectedAsset(asset)}
                        onCapture={() => setCaptureTarget(asset)}
                        onOpenTicketShield={() => setTicketShieldAssetId(asset.asset_id)}
                        onLockEntrance={() => handleLockEntranceBreadcrumb(asset)}
                        onOpenSignIn={() => setShowAuthDrawer(true)}
                      />
                    ))
                  )}
                </div>
              </>
            )}

            {activeTab === "review" && (
              <SwipeQueuePanel
                isAuthenticated={Boolean(user)}
                defaultModule={isAsp ? "asp" : "all"}
                onVoteRecorded={() => {
                  refreshUser();
                }}
              />
            )}

            {activeTab === "outbox" && (
              <OutboxPanel
                items={outboxItems}
                isOnline={isOnline}
                flushing={flushing}
                onManualFlush={handleManualFlush}
                onDiscard={async (localId) => {
                  await offlineDb.outbox.delete(localId);
                  await refreshLocalStores();
                }}
              />
            )}
          </div>
        </aside>
      </main>

      <SupportControl donateUrl={donateUrl} />

      {showOnboardingModal && <OnboardingModal onClose={dismissOnboarding} />}

      {captureTarget && (
        <CameraCaptureModal
          asset={captureTarget}
          coords={gpsCoords}
          breadcrumb={breadcrumb}
          onUpdateCoords={(fix) => setGpsCoords(fix)}
          onClose={() => setCaptureTarget(null)}
          onQueuedAndSynced={async () => {
            await refreshLocalStores();
            await refreshUser();
            await loadAssets(center.lat, center.lon);
          }}
        />
      )}

      {ticketShieldAssetId && (
        <TicketShieldModal
          assetId={ticketShieldAssetId}
          onClose={() => setTicketShieldAssetId(null)}
        />
      )}
    </div>
  );
}
