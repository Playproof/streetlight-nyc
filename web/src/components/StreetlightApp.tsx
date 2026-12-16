"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { usePathname, useRouter } from "next/navigation";
import {
  API_BASE,
  acquireLiveGps,
  apiFetch,
  fetchCurrentUser,
  fetchNearbyAssetsWithOfflineFallback,
  flushSubmissionOutbox,
  logoutSession,
  mintUndergroundSessionToken,
  requestMagicLink,
  verifyMagicLink,
  type OutboxErrorCode
} from "@/lib/api";
import {
  offlineDb,
  type ActiveBreadcrumb,
  type OutboxSubmission
} from "@/lib/offlineDb";
import type { AssetKind, NearbyAsset, UserProfile } from "@/lib/types";
import { CameraCaptureModal } from "./CameraCaptureModal";
import { MapCanvas } from "./MapCanvas";
import { MtaBullet } from "./MtaBullet";
import { SwipeQueuePanel } from "./SwipeQueuePanel";

const NYC_PRESETS = {
  astoria: { lat: 40.775036, lon: -73.912034 },
  barclays: { lat: 40.683905, lon: -73.978879 },
  unionsq: { lat: 40.73501, lon: -73.99015 }
};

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

export function StreetlightApp() {
  const locale = useLocale() as "en" | "es";
  const router = useRouter();
  const pathname = usePathname();

  const tHeader = useTranslations("header");
  const tStructures = useTranslations("structures");
  const tAuth = useTranslations("auth");
  const tBread = useTranslations("breadcrumb");
  const tMap = useTranslations("map");
  const tOutbox = useTranslations("outbox");

  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [isOnline, setIsOnline] = useState<boolean>(true);
  const [activeTab, setActiveTab] = useState<"map" | "review" | "outbox">("map");

  const [user, setUser] = useState<UserProfile | null>(null);
  const [showAuthDrawer, setShowAuthDrawer] = useState(false);
  const [emailInput, setEmailInput] = useState("");
  const [tokenInput, setTokenInput] = useState("");
  const [passkeyHandle, setPasskeyHandle] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);
  const [gpsErrorBanner, setGpsErrorBanner] = useState<string | null>(null);

  const [center, setCenter] = useState<{ lat: number; lon: number }>(NYC_PRESETS.astoria);
  const [gpsCoords, setGpsCoords] = useState<{
    lat: number;
    lon: number;
    accuracy: number;
  } | null>(null);
  const [kindFilter, setKindFilter] = useState<"all" | AssetKind>("all");
  const [assets, setAssets] = useState<NearbyAsset[]>([]);
  const [fromOfflineCache, setFromOfflineCache] = useState(false);
  const [selectedAsset, setSelectedAsset] = useState<NearbyAsset | null>(null);
  const [captureTarget, setCaptureTarget] = useState<NearbyAsset | null>(null);

  const [breadcrumb, setBreadcrumb] = useState<ActiveBreadcrumb | null>(null);
  const [nowTickMs, setNowTickMs] = useState<number>(() => Date.now());
  const [outboxItems, setOutboxItems] = useState<OutboxSubmission[]>([]);
  const [flushing, setFlushing] = useState(false);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
  }, [theme]);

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

  const loadAssets = useCallback(async (lat: number, lon: number) => {
    const { assets: loaded, fromCache } = await fetchNearbyAssetsWithOfflineFallback(
      lat,
      lon,
      1200
    );
    setAssets(loaded);
    setFromOfflineCache(fromCache);
  }, []);

  useEffect(() => {
    setIsOnline(typeof navigator !== "undefined" ? navigator.onLine : true);
    refreshUser();
    refreshLocalStores();
    acquireLiveGps().then((fix) => {
      if (fix) setGpsCoords(fix);
    });
    loadAssets(center.lat, center.lon);

    const timer = window.setInterval(() => setNowTickMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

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
      } finally {
        setFlushing(false);
      }
    };
    const handleOffline = () => {
      setIsOnline(false);
    };
    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);
    return () => {
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
    };
  }, [center.lat, center.lon, loadAssets, refreshLocalStores, refreshUser]);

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
    if (fix) {
      setGpsErrorBanner(null);
      setGpsCoords(fix);
      setCenter({ lat: fix.lat, lon: fix.lon });
    }
  }

  async function handleSendMagicLink(e: React.FormEvent) {
    e.preventDefault();
    setAuthBusy(true);
    setAuthError(null);
    try {
      const res = await requestMagicLink(emailInput, locale);
      if (res.dev_token) {
        setTokenInput(res.dev_token);
      }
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

  function formatOutboxError(code?: string | null): string | null {
    if (!code) return null;
    const valid: OutboxErrorCode[] = ["errPresign", "errUpload", "errSubmit", "errNetwork"];
    if (valid.includes(code as OutboxErrorCode)) {
      return tOutbox(code as OutboxErrorCode);
    }
    return tOutbox("errSubmit");
  }

  const filteredAssets = useMemo(() => {
    if (kindFilter === "all") return assets;
    return assets.filter((a) => a.kind === kindFilter);
  }, [assets, kindFilter]);

  const breadcrumbRemainingSec = breadcrumb
    ? Math.max(0, 600 - Math.floor((nowTickMs - breadcrumb.locked_at_ms) / 1000))
    : 0;

  return (
    <div className="sl-shell">
      <header className="sl-topbar">
        <div className="sl-topbar-rule" />
        <div className="sl-topbar-inner">
          <div className="sl-brand-block">
            <h1 className="sl-brand-title">{tHeader("brand")}</h1>
            <span className="sl-brand-sub">{tHeader("subtitle")}</span>
          </div>

          <div className="sl-header-controls">
            <span
              className={`sl-net-pill ${isOnline ? "sl-net-online" : "sl-net-offline"}`}
              data-testid="network-status-pill"
            >
              {isOnline ? tHeader("online") : tHeader("offline")}
            </span>

            <div
              className="sl-segmented"
              role="group"
              aria-label={tHeader("languageAria")}
            >
              <button
                type="button"
                className={`sl-seg-btn ${locale === "en" ? "sl-seg-active" : ""}`}
                onClick={() => switchLocale("en")}
                data-testid="locale-en-btn"
              >
                EN
              </button>
              <button
                type="button"
                className={`sl-seg-btn ${locale === "es" ? "sl-seg-active" : ""}`}
                onClick={() => switchLocale("es")}
                data-testid="locale-es-btn"
              >
                ES
              </button>
            </div>

            <button
              type="button"
              className="sl-btn sl-btn-compact"
              onClick={() => setTheme(theme === "light" ? "dark" : "light")}
              data-testid="theme-toggle-btn"
            >
              {theme === "light" ? tHeader("themeDark") : tHeader("themeLight")}
            </button>

            <a
              href={`${API_BASE}/export/verified.geojson`}
              target="_blank"
              rel="noreferrer"
              className="sl-btn sl-btn-compact"
              data-testid="geojson-export-link"
            >
              {tHeader("geojsonLink")}
            </a>

            {user ? (
              <div className="sl-user-strip" data-testid="user-profile-strip">
                <span className="sl-handle">{user.handle}</span>
                <span className="sl-meta-tag">
                  {tHeader("tierLabel", { tier: user.trust_tier })}
                </span>
                <span className="sl-points" data-testid="user-points-badge">
                  {tHeader("points", { pts: user.points_balance })}
                </span>
                {user.points_pending > 0 && (
                  <span className="sl-escrow">
                    {tHeader("pendingPoints", { pts: user.points_pending })}
                  </span>
                )}
                <button
                  type="button"
                  className="sl-btn sl-btn-compact"
                  onClick={async () => {
                    await logoutSession();
                    setUser(null);
                    await refreshLocalStores();
                  }}
                >
                  {tHeader("signOut")}
                </button>
              </div>
            ) : (
              <button
                type="button"
                className="sl-btn sl-btn-primary sl-btn-compact"
                onClick={() => setShowAuthDrawer(!showAuthDrawer)}
                data-testid="open-signin-btn"
              >
                {tHeader("signIn")}
              </button>
            )}
          </div>
        </div>

        <nav className="sl-nav-tabs">
          <button
            type="button"
            className={`sl-tab ${activeTab === "map" ? "sl-tab-active" : ""}`}
            onClick={() => setActiveTab("map")}
            data-testid="tab-map-btn"
          >
            {tHeader("navMap")}
          </button>
          <button
            type="button"
            className={`sl-tab ${activeTab === "review" ? "sl-tab-active" : ""}`}
            onClick={() => setActiveTab("review")}
            data-testid="tab-review-btn"
          >
            {tHeader("navReview")}
          </button>
          <button
            type="button"
            className={`sl-tab ${activeTab === "outbox" ? "sl-tab-active" : ""}`}
            onClick={() => setActiveTab("outbox")}
            data-testid="tab-outbox-btn"
          >
            {tHeader("navOutbox")} ({outboxItems.length})
          </button>
        </nav>
      </header>

      {gpsErrorBanner && <div className="sl-alert-box">{gpsErrorBanner}</div>}

      {breadcrumb && (
        <div className="sl-breadcrumb-bar" data-testid="active-breadcrumb-bar">
          <div>
            <strong>{tBread("bannerTitle")}</strong> ·{" "}
            {tBread("complexLabel", {
              id: breadcrumb.complex_id,
              name: breadcrumb.stop_name
            })}
          </div>
          <div className="sl-breadcrumb-right">
            <span className="sl-countdown">
              {breadcrumbRemainingSec > 0
                ? tBread("remainingLabel", { sec: breadcrumbRemainingSec })
                : tBread("expiredLabel")}
            </span>
            <button
              type="button"
              className="sl-btn sl-btn-compact"
              onClick={handleClearBreadcrumb}
            >
              {tBread("clearBtn")}
            </button>
          </div>
        </div>
      )}

      {showAuthDrawer && !user && (
        <section className="sl-auth-drawer" data-testid="auth-drawer">
          <div className="sl-auth-grid">
            <div>
              <h2>{tAuth("title")}</h2>
              <p className="sl-muted">{tAuth("notice")}</p>
              {authError && <div className="sl-alert-box">{authError}</div>}

              <form onSubmit={handleSendMagicLink} className="sl-inline-form">
                <input
                  type="email"
                  required
                  value={emailInput}
                  onChange={(e) => setEmailInput(e.target.value)}
                  placeholder={tAuth("emailPlaceholder")}
                  aria-label={tAuth("emailLabel")}
                  className="sl-input"
                  data-testid="magic-email-input"
                />
                <button
                  type="submit"
                  className="sl-btn sl-btn-primary"
                  disabled={authBusy}
                  data-testid="magic-send-btn"
                >
                  {authBusy ? tAuth("sending") : tAuth("sendLink")}
                </button>
              </form>

              <form onSubmit={handleVerifyToken} className="sl-inline-form">
                <input
                  type="text"
                  required
                  value={tokenInput}
                  onChange={(e) => setTokenInput(e.target.value)}
                  placeholder={tAuth("tokenPlaceholder")}
                  aria-label={tAuth("tokenLabel")}
                  className="sl-input"
                  data-testid="magic-token-input"
                />
                <button
                  type="submit"
                  className="sl-btn sl-btn-confirm"
                  disabled={authBusy || !tokenInput}
                  data-testid="magic-verify-btn"
                >
                  {tAuth("verifyToken")}
                </button>
              </form>
            </div>

            <div className="sl-passkey-col">
              <button
                type="button"
                className="sl-btn"
                disabled={authBusy}
                onClick={handlePasskeyRegister}
              >
                {tAuth("passkeyRegister")}
              </button>
              <div className="sl-inline-form">
                <input
                  type="text"
                  value={passkeyHandle}
                  onChange={(e) => setPasskeyHandle(e.target.value)}
                  placeholder={tAuth("handleHintPlaceholder")}
                  className="sl-input"
                />
                <button
                  type="button"
                  className="sl-btn"
                  disabled={authBusy || !passkeyHandle.trim()}
                  onClick={handlePasskeyLogin}
                >
                  {tAuth("passkeyLogin")}
                </button>
              </div>
            </div>
          </div>
        </section>
      )}

      <main className="sl-main">
        {activeTab === "map" && (
          <div className="sl-workspace-grid">
            <div className="sl-map-col">
              <div className="sl-toolbar">
                <div className="sl-btn-group">
                  <button
                    type="button"
                    className={`sl-btn sl-btn-compact ${kindFilter === "all" ? "sl-btn-active" : ""}`}
                    onClick={() => setKindFilter("all")}
                  >
                    {tMap("filterAll")}
                  </button>
                  <button
                    type="button"
                    className={`sl-btn sl-btn-compact ${
                      kindFilter === "subway_platform_barrier" ? "sl-btn-active" : ""
                    }`}
                    onClick={() => setKindFilter("subway_platform_barrier")}
                  >
                    {tMap("filterBarriers")}
                  </button>
                  <button
                    type="button"
                    className={`sl-btn sl-btn-compact ${
                      kindFilter === "elevator_escalator" ? "sl-btn-active" : ""
                    }`}
                    onClick={() => setKindFilter("elevator_escalator")}
                  >
                    {tMap("filterElevators")}
                  </button>
                  <button
                    type="button"
                    className={`sl-btn sl-btn-compact ${
                      kindFilter === "subway_entrance" ? "sl-btn-active" : ""
                    }`}
                    onClick={() => setKindFilter("subway_entrance")}
                  >
                    {tMap("filterEntrances")}
                  </button>
                </div>

                <div className="sl-btn-group">
                  <button
                    type="button"
                    className="sl-btn sl-btn-compact"
                    onClick={handleLocateMe}
                    data-testid="locate-me-btn"
                  >
                    {tMap("locateMe")}
                  </button>
                  <button
                    type="button"
                    className="sl-btn sl-btn-compact"
                    onClick={() => setCenter(NYC_PRESETS.astoria)}
                    data-testid="preset-astoria-btn"
                  >
                    {tMap("presetAstoria")}
                  </button>
                  <button
                    type="button"
                    className="sl-btn sl-btn-compact"
                    onClick={() => setCenter(NYC_PRESETS.barclays)}
                    data-testid="preset-barclays-btn"
                  >
                    {tMap("presetBarclays")}
                  </button>
                  <button
                    type="button"
                    className="sl-btn sl-btn-compact"
                    onClick={() => setCenter(NYC_PRESETS.unionsq)}
                    data-testid="preset-unionsq-btn"
                  >
                    {tMap("presetUnionSq")}
                  </button>
                </div>
              </div>

              {fromOfflineCache && (
                <div className="sl-cache-notice" data-testid="offline-cache-banner">
                  {tMap("cachedBanner", { count: assets.length })}
                </div>
              )}

              <MapCanvas
                center={center}
                assets={filteredAssets}
                selectedAssetId={selectedAsset?.asset_id ?? null}
                onSelectAsset={(a) => setSelectedAsset(a)}
              />
            </div>

            <aside className="sl-list-col" data-testid="asset-list">
              {filteredAssets.map((asset) => {
                const routes = Array.isArray(asset.official_meta.routes)
                  ? asset.official_meta.routes
                  : [];
                const kindLabel =
                  asset.kind === "subway_platform_barrier"
                    ? tMap("kindBarrier")
                    : asset.kind === "elevator_escalator"
                      ? tMap("kindElevator")
                      : tMap("kindEntrance");
                const localizedStructure = tStructures(
                  normalizeStructureKey(asset.structure_type)
                );

                return (
                  <article
                    key={asset.asset_id}
                    className={`sl-asset-card ${
                      selectedAsset?.asset_id === asset.asset_id ? "sl-asset-selected" : ""
                    }`}
                    onClick={() => setSelectedAsset(asset)}
                    data-testid={`asset-card-${asset.external_key}`}
                  >
                    <div className="sl-asset-top">
                      <div>
                        <div className="sl-eyebrow">
                          {asset.borough} · {kindLabel} ·{" "}
                          {tMap("distanceMeters", { m: Math.round(asset.distance_m) })}
                        </div>
                        <h3 className="sl-asset-title">
                          {asset.official_meta.stop_name || asset.external_key}
                        </h3>
                        <div className="sl-subline">
                          {asset.external_key}
                          {asset.official_meta.direction_label
                            ? ` — ${asset.official_meta.direction_label}`
                            : ""}
                          {asset.official_meta.serving_notes
                            ? ` — ${asset.official_meta.serving_notes}`
                            : ""}
                        </div>
                      </div>
                      <div className="sl-route-row">
                        {routes.map((r) => (
                          <MtaBullet key={r} route={r} />
                        ))}
                      </div>
                    </div>

                    <div className="sl-tag-row">
                      <span className="sl-meta-tag">
                        {tMap("structureLabel", { structure: localizedStructure })}
                      </span>
                      <span
                        className={`sl-meta-tag ${
                          asset.is_stale ? "sl-tag-stale" : "sl-tag-verified"
                        }`}
                      >
                        {asset.is_stale ? tMap("staleTag") : tMap("verifiedTag")}
                      </span>

                      {asset.live_outage && (
                        <span
                          className={`sl-meta-tag ${
                            asset.live_outage.is_out ? "sl-tag-outage" : "sl-tag-verified"
                          }`}
                        >
                          {asset.live_outage.is_out
                            ? tMap("mtaOutTag")
                            : tMap("mtaOkTag")}
                        </span>
                      )}

                      {asset.mta_discrepancy && (
                        <span className="sl-meta-tag sl-tag-outage">
                          {tMap("mtaDiscrepancyTag")}
                        </span>
                      )}
                    </div>

                    <div className="sl-asset-actions">
                      {asset.kind === "subway_entrance" && asset.complex_id && (
                        <button
                          type="button"
                          className="sl-btn"
                          onClick={(e) => {
                            e.stopPropagation();
                            handleLockEntranceBreadcrumb(asset);
                          }}
                          data-testid={`lock-entrance-${asset.external_key}`}
                        >
                          {tBread("startUndergroundBtn")}
                        </button>
                      )}

                      {user ? (
                        <button
                          type="button"
                          className="sl-btn sl-btn-primary"
                          onClick={(e) => {
                            e.stopPropagation();
                            setCaptureTarget(asset);
                          }}
                          data-testid={`capture-btn-${asset.external_key}`}
                        >
                          {tMap("captureBtn")}
                        </button>
                      ) : (
                        <span className="sl-muted-small">{tMap("signInRequired")}</span>
                      )}
                    </div>
                  </article>
                );
              })}
            </aside>
          </div>
        )}

        {activeTab === "review" && (
          <SwipeQueuePanel
            isAuthenticated={Boolean(user)}
            onVoteRecorded={() => {
              refreshUser();
              loadAssets(center.lat, center.lon);
            }}
          />
        )}

        {activeTab === "outbox" && (
          <section className="sl-panel" data-testid="outbox-panel">
            <div className="sl-panel-header">
              <div>
                <h2 className="sl-section-title">{tOutbox("title")}</h2>
                <p className="sl-muted">
                  {tOutbox("queuedCount", { count: outboxItems.length })}
                </p>
              </div>
              <button
                type="button"
                className="sl-btn sl-btn-primary"
                disabled={flushing || !isOnline || outboxItems.length === 0}
                onClick={handleManualFlush}
                data-testid="flush-outbox-btn"
              >
                {flushing ? tOutbox("syncing") : tOutbox("syncNow")}
              </button>
            </div>

            {outboxItems.length === 0 ? (
              <div className="sl-empty-box" data-testid="outbox-empty">
                {tOutbox("empty")}
              </div>
            ) : (
              <div className="sl-outbox-list">
                {outboxItems.map((item) => (
                  <div
                    key={item.local_id}
                    className="sl-outbox-item"
                    data-testid="outbox-row"
                  >
                    <div>
                      <strong>{item.asset_label}</strong>
                      <div className="sl-subline">
                        {tOutbox("outboxItemMeta", {
                          ts: item.captured_at,
                          kb: Math.max(1, Math.round(item.primary_webp.size / 1024))
                        })}
                      </div>
                      {item.last_error && (
                        <div className="sl-error-inline">
                          {formatOutboxError(item.last_error)}
                        </div>
                      )}
                    </div>
                    <div className="sl-outbox-right">
                      <span className="sl-meta-tag">
                        {item.sync_status === "syncing"
                          ? tOutbox("statusSyncing")
                          : item.sync_status === "failed"
                            ? tOutbox("statusFailed")
                            : tOutbox("statusPending")}
                      </span>
                      <button
                        type="button"
                        className="sl-btn sl-btn-compact"
                        onClick={async () => {
                          if (item.local_id) {
                            await offlineDb.outbox.delete(item.local_id);
                            await refreshLocalStores();
                          }
                        }}
                      >
                        {tOutbox("removeBtn")}
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        )}
      </main>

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
    </div>
  );
}
