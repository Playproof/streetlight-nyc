"use client";

import React, { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { Layers, LocateFixed, MapPin, Search, X } from "lucide-react";
import {
  CURATED_NYC_LOCATIONS,
  searchNycPlaces,
  type GeosearchResult
} from "@/lib/geosearch";
import type { AssetKind, NearbyAsset, SuiteApp } from "@/lib/types";
import { BlockfaceIcon, SignPoleIcon, TransitTrainIcon } from "./Icons";

interface MapCanvasProps {
  suiteApp: SuiteApp;
  theme: "light" | "dark";
  center: { lat: number; lon: number };
  userGps: { lat: number; lon: number; accuracy: number } | null;
  outsideNycBanner: boolean;
  assets: NearbyAsset[];
  kindFilter: "all" | AssetKind;
  selectedAssetId: string | null;
  fromOfflineCache: boolean;
  onKindFilterChange: (kind: "all" | AssetKind) => void;
  onSelectAsset: (asset: NearbyAsset) => void;
  onJumpToLocation: (coords: { lat: number; lon: number }) => void;
  onLocateMe: () => void;
  onDismissOutsideNyc: () => void;
}

const BLOCKFACE_SOURCE_ID = "sl-asp-blockfaces";
const BLOCKFACE_CASING_ID = "sl-asp-blockfaces-casing";
const BLOCKFACE_LAYER_ID = "sl-asp-blockfaces-line";

const STYLE_LIGHT = "https://tiles.openfreemap.org/styles/liberty";
const STYLE_DARK = "https://tiles.openfreemap.org/styles/dark";

function offlineStyleFor(theme: "light" | "dark"): maplibregl.StyleSpecification {
  return {
    version: 8,
    sources: {},
    layers: [
      {
        id: "sl-offline-bg",
        type: "background",
        paint: { "background-color": theme === "dark" ? "#131820" : "#EFECE6" }
      }
    ]
  };
}

function approxMeters(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const cosLat = Math.cos((lat1 * Math.PI) / 180);
  const dx = (lon2 - lon1) * 111_320 * cosLat;
  const dy = (lat2 - lat1) * 110_540;
  return Math.hypot(dx, dy);
}

/**
 * Compute MapLibre `line-offset` (+4.5 or -4.5 px) so opposite curbs sharing a
 * CSCL street centerline sit cleanly on their true geographic side (N/S/E/W).
 */
function computeCurbLineOffset(asset: NearbyAsset): number {
  const side = String(asset.official_meta.side_of_street || "").toUpperCase();
  const sideVec: Record<string, [number, number]> = {
    E: [1, 0],
    W: [-1, 0],
    N: [0, 1],
    S: [0, -1]
  };
  const sv = sideVec[side];
  const geom = asset.segment_geojson;
  if (!sv || !geom) return 0;

  let line: number[][] | undefined;
  if (geom.type === "MultiLineString") {
    line = geom.coordinates[0];
  } else if (geom.type === "LineString") {
    line = geom.coordinates;
  }
  if (!line || line.length < 2) return 0;

  const p0 = line[0];
  const p1 = line[line.length - 1];
  const cosLat = Math.cos((p0[1] * Math.PI) / 180);
  const dx = (p1[0] - p0[0]) * cosLat;
  const dy = p1[1] - p0[1];
  if (Math.hypot(dx, dy) < 1e-9) return 0;

  // MapLibre positive line-offset shifts to the RIGHT of line direction (dx, dy),
  // which in (East, North) coordinates has normal vector (dy, -dx).
  const dotRight = dy * sv[0] + -dx * sv[1];
  return dotRight >= 0 ? 4.5 : -4.5;
}

function curbColorFor(asset: NearbyAsset, theme: "light" | "dark"): string {
  if (asset.asp_live?.dsny_discrepancy || asset.asp_live?.dot_sign_discrepancy) {
    return theme === "dark" ? "#EF4444" : "#DC2626";
  }
  if (
    asset.asp_live?.phase === "window_active" ||
    asset.asp_live?.phase === "broom_passed_hold"
  ) {
    return "#F59E0B";
  }
  if (
    asset.asp_live?.phase === "post_window_audit" ||
    asset.asp_live?.sweep_nyc?.visited_today
  ) {
    return theme === "dark" ? "#3B82F6" : "#2563EB";
  }
  if (asset.asp_live?.phase === "suspended" || !asset.is_stale) {
    return theme === "dark" ? "#10B981" : "#059669";
  }
  return theme === "dark" ? "#94A3B8" : "#475569";
}

function buildBlockfaceFeatureCollection(
  assets: NearbyAsset[],
  selectedAssetId: string | null,
  theme: "light" | "dark"
) {
  const features = assets
    .filter((a) => a.kind === "asp_blockface" && a.segment_geojson)
    .map((a) => {
      const selected = a.asset_id === selectedAssetId;
      return {
        type: "Feature" as const,
        properties: {
          asset_id: a.asset_id,
          color: curbColorFor(a, theme),
          offset: computeCurbLineOffset(a),
          width: selected ? 8 : 5.5,
          casing_width: selected ? 14 : 0
        },
        geometry: a.segment_geojson!
      };
    });
  return {
    type: "FeatureCollection" as const,
    features
  };
}

function pinSvgMarkup(asset: NearbyAsset): string {
  if (asset.kind === "asp_sign_pole") {
    if (asset.asp_live?.dot_sign_discrepancy) {
      return `<svg viewBox="0 0 20 20" width="15" height="15" fill="none"><path d="M5 5L15 15M15 5L5 15" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg>`;
    }
    return `<svg viewBox="0 0 20 20" width="15" height="15" fill="none"><path d="M10 17V9" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><rect x="4.5" y="3" width="11" height="6.5" rx="1.2" stroke="currentColor" stroke-width="1.8"/></svg>`;
  }
  if (asset.kind === "elevator_escalator") {
    return `<svg viewBox="0 0 20 20" width="14" height="14" fill="none"><path d="M7 13L10 16L13 13M7 7L10 4L13 7" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  }
  return `<svg viewBox="0 0 20 20" width="14" height="14" fill="none"><circle cx="10" cy="10" r="4" fill="currentColor"/></svg>`;
}

export function MapCanvas({
  suiteApp,
  theme,
  center,
  userGps,
  outsideNycBanner,
  assets,
  kindFilter,
  selectedAssetId,
  fromOfflineCache,
  onKindFilterChange,
  onSelectAsset,
  onJumpToLocation,
  onLocateMe,
  onDismissOutsideNyc
}: MapCanvasProps) {
  const isAsp = suiteApp === "asp";
  const tMap = useTranslations("map");
  const tAsp = useTranslations("asp");

  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const markersRef = useRef<maplibregl.Marker[]>([]);
  const gpsMarkerRef = useRef<maplibregl.Marker | null>(null);
  const assetsRef = useRef<NearbyAsset[]>(assets);
  const selectedIdRef = useRef<string | null>(selectedAssetId);
  const themeRef = useRef<"light" | "dark">(theme);
  const centerRef = useRef(center);
  const onSelectRef = useRef(onSelectAsset);
  const styleAppliedRef = useRef<string>("");

  assetsRef.current = assets;
  selectedIdRef.current = selectedAssetId;
  themeRef.current = theme;
  centerRef.current = center;
  onSelectRef.current = onSelectAsset;

  const [pannedCenter, setPannedCenter] = useState<{ lat: number; lon: number } | null>(null);
  const [showLegend, setShowLegend] = useState(false);

  const [searchQuery, setSearchQuery] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchResults, setSearchResults] = useState<GeosearchResult[]>(
    () => CURATED_NYC_LOCATIONS[suiteApp]
  );

  useEffect(() => {
    setSearchResults(CURATED_NYC_LOCATIONS[suiteApp]);
    setSearchQuery("");
    setSearchOpen(false);
  }, [suiteApp]);

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      searchNycPlaces(searchQuery, suiteApp, controller.signal).then((items) => {
        if (!controller.signal.aborted) {
          setSearchResults(items);
        }
      });
    }, searchQuery.trim() ? 220 : 0);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [searchQuery, suiteApp]);

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const isOffline = typeof navigator !== "undefined" && !navigator.onLine;
    const desiredStyle = isOffline
      ? offlineStyleFor(themeRef.current)
      : themeRef.current === "dark"
        ? STYLE_DARK
        : STYLE_LIGHT;
    styleAppliedRef.current = isOffline ? `offline-${themeRef.current}` : themeRef.current;

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: desiredStyle,
      center: [center.lon, center.lat],
      zoom: 15.6,
      attributionControl: false
    });

    const attachBlockfaceLayer = () => {
      if (map.getSource(BLOCKFACE_SOURCE_ID)) return;
      map.addSource(BLOCKFACE_SOURCE_ID, {
        type: "geojson",
        data: buildBlockfaceFeatureCollection(
          assetsRef.current,
          selectedIdRef.current,
          themeRef.current
        )
      });

      map.addLayer({
        id: BLOCKFACE_CASING_ID,
        type: "line",
        source: BLOCKFACE_SOURCE_ID,
        layout: {
          "line-cap": "round",
          "line-join": "round"
        },
        paint: {
          "line-color": themeRef.current === "dark" ? "#F4F4F5" : "#111318",
          "line-width": ["get", "casing_width"],
          "line-offset": ["get", "offset"],
          "line-opacity": 0.22
        }
      });

      map.addLayer({
        id: BLOCKFACE_LAYER_ID,
        type: "line",
        source: BLOCKFACE_SOURCE_ID,
        layout: {
          "line-cap": "round",
          "line-join": "round"
        },
        paint: {
          "line-color": ["get", "color"],
          "line-width": ["get", "width"],
          "line-offset": ["get", "offset"],
          "line-opacity": 0.94
        }
      });

      map.on("click", BLOCKFACE_LAYER_ID, (ev) => {
        const aid = ev.features?.[0]?.properties?.asset_id;
        if (!aid) return;
        const match = assetsRef.current.find((a) => a.asset_id === String(aid));
        if (match) onSelectRef.current(match);
      });

      map.on("mouseenter", BLOCKFACE_LAYER_ID, () => {
        map.getCanvas().style.cursor = "pointer";
      });
      map.on("mouseleave", BLOCKFACE_LAYER_ID, () => {
        map.getCanvas().style.cursor = "";
      });
    };

    let fellBackOffline = isOffline;
    map.on("error", () => {
      if (!fellBackOffline && !map.isStyleLoaded()) {
        fellBackOffline = true;
        styleAppliedRef.current = `offline-${themeRef.current}`;
        map.setStyle(offlineStyleFor(themeRef.current));
      }
    });

    map.on("style.load", attachBlockfaceLayer);
    map.on("load", attachBlockfaceLayer);

    map.on("moveend", (ev) => {
      // Only prompt "Search this area" after user drag/zoom (not programmatic jumpTo)
      if (!ev.originalEvent) return;
      const mc = map.getCenter();
      const movedM = approxMeters(centerRef.current.lat, centerRef.current.lon, mc.lat, mc.lng);
      if (movedM > 120) {
        setPannedCenter({ lat: mc.lat, lon: mc.lng });
      }
    });

    mapRef.current = map;
    return () => {
      gpsMarkerRef.current?.remove();
      gpsMarkerRef.current = null;
      map.remove();
      mapRef.current = null;
    };
  }, []);

  // Swap OpenFreeMap Liberty <-> Dark smoothly when theme changes
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const isOffline = typeof navigator !== "undefined" && !navigator.onLine;
    const nextKey = isOffline ? `offline-${theme}` : theme;
    if (styleAppliedRef.current === nextKey) return;
    styleAppliedRef.current = nextKey;
    map.setStyle(
      isOffline ? offlineStyleFor(theme) : theme === "dark" ? STYLE_DARK : STYLE_LIGHT
    );
  }, [theme]);

  // Programmatic center update
  useEffect(() => {
    if (!mapRef.current) return;
    mapRef.current.jumpTo({ center: [center.lon, center.lat], zoom: 15.6 });
    setPannedCenter(null);
  }, [center.lat, center.lon]);

  // Live pulsing Cobalt GPS dot marker
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (!userGps) {
      gpsMarkerRef.current?.remove();
      gpsMarkerRef.current = null;
      return;
    }
    if (!gpsMarkerRef.current) {
      const wrap = document.createElement("div");
      wrap.className = "sl-gps-marker";
      wrap.innerHTML = `<span class="sl-gps-marker-ring"></span><span class="sl-gps-marker-core"></span>`;
      gpsMarkerRef.current = new maplibregl.Marker({ element: wrap })
        .setLngLat([userGps.lon, userGps.lat])
        .addTo(map);
    } else {
      gpsMarkerRef.current.setLngLat([userGps.lon, userGps.lat]);
    }
  }, [userGps]);

  // Update GeoJSON dual-side curb lines & custom SVG markers
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    const src = map.getSource(BLOCKFACE_SOURCE_ID) as maplibregl.GeoJSONSource | undefined;
    if (src) {
      src.setData(buildBlockfaceFeatureCollection(assets, selectedAssetId, theme));
    }

    for (const mk of markersRef.current) {
      mk.remove();
    }
    markersRef.current = [];

    for (const asset of assets) {
      if (asset.kind === "asp_blockface" && asset.segment_geojson) {
        // Render crisp compact schedule pill along blockface midpoint
        const badge = asset.asp_live?.dsny_discrepancy
          ? "GHOST"
          : String(asset.official_meta.day_badge || "ASP");
        const pill = document.createElement("button");
        pill.type = "button";
        pill.textContent = badge;
        pill.className =
          "px-2 py-0.5 rounded-full text-xs font-extrabold text-white border border-white shadow cursor-pointer transition-transform";
        pill.style.backgroundColor = curbColorFor(asset, theme);
        if (asset.asset_id === selectedAssetId) {
          pill.style.transform = "scale(1.14)";
        }
        pill.title = `${asset.official_meta.stop_name || asset.external_key}`;
        pill.onclick = () => onSelectAsset(asset);

        const mk = new maplibregl.Marker({ element: pill })
          .setLngLat([asset.lon, asset.lat])
          .addTo(map);
        markersRef.current.push(mk);
        continue;
      }

      const el = document.createElement("button");
      el.type = "button";
      el.className = "sl-pin-btn";
      if (asset.asset_id === selectedAssetId) {
        el.classList.add("sl-pin-active");
      }

      if (
        asset.live_outage?.is_out ||
        asset.mta_discrepancy ||
        asset.asp_live?.dot_sign_discrepancy ||
        asset.asp_live?.dsny_discrepancy
      ) {
        el.classList.add("sl-pin-red");
      } else if (!asset.is_stale) {
        el.classList.add("sl-pin-emerald");
      } else if (asset.kind === "subway_entrance") {
        el.classList.add("sl-pin-cobalt");
      } else {
        el.classList.add("sl-pin-amber");
      }

      el.innerHTML = pinSvgMarkup(asset);
      el.title = `${asset.official_meta.stop_name || asset.external_key}`;
      el.onclick = () => onSelectAsset(asset);

      const marker = new maplibregl.Marker({ element: el })
        .setLngLat([asset.lon, asset.lat])
        .addTo(map);
      markersRef.current.push(marker);
    }
  }, [assets, selectedAssetId, theme, onSelectAsset]);

  return (
    <div className="relative flex-1 min-h-[360px] lg:min-h-0 overflow-hidden bg-sl-bg">
      <div
        ref={containerRef}
        className="sl-map-canvas"
        data-testid="maplibre-canvas"
      />

      {/* Top Floating HUD: Search + Compact Filter Chips + Search This Area */}
      <div className="absolute top-3 left-3 right-3 z-20 flex flex-wrap items-start justify-between gap-2 pointer-events-none">
        <div className="pointer-events-auto flex flex-col gap-1.5 w-full max-w-[300px]">
          {/* Free NYC Planning Labs Geosearch Input */}
          <div className="relative">
            <div className="flex items-center gap-1.5 h-9 px-2.5 rounded-xl border border-sl-border bg-sl-surface shadow-sl-hud">
              <Search className="w-4 h-4 text-sl-muted shrink-0" />
              <input
                type="text"
                value={searchQuery}
                onFocus={() => setSearchOpen(true)}
                onChange={(e) => {
                  setSearchQuery(e.target.value);
                  setSearchOpen(true);
                }}
                placeholder={tMap("searchPlaceholder")}
                aria-label={tMap("searchPlaceholder")}
                className="w-full bg-transparent text-xs text-sl-ink placeholder:text-sl-muted outline-none"
                data-testid="nyc-search-input"
              />
              {(searchQuery || searchOpen) && (
                <button
                  type="button"
                  onClick={() => {
                    setSearchQuery("");
                    setSearchOpen(false);
                  }}
                  className="p-0.5 rounded text-sl-muted hover:text-sl-ink"
                  aria-label={tMap("clearSearchAria")}
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>

            {searchOpen && searchResults.length > 0 && (
              <div
                className="mt-1 rounded-xl border border-sl-border bg-sl-surface shadow-sl-hud overflow-hidden z-40"
                data-testid="nyc-search-results"
              >
                {searchResults.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      setSearchQuery(item.label);
                      setSearchOpen(false);
                      onJumpToLocation({ lat: item.lat, lon: item.lon });
                    }}
                    className="w-full text-left px-3 py-2 text-xs flex items-center justify-between gap-2 hover:bg-sl-surface-alt border-b border-sl-border last:border-b-0 text-sl-ink"
                  >
                    <span className="inline-flex items-center gap-2 min-w-0">
                      <MapPin className="w-3.5 h-3.5 text-sl-cobalt shrink-0" />
                      <span className="truncate font-medium">{item.label}</span>
                    </span>
                    <span className="text-xs font-bold text-sl-muted shrink-0">
                      {item.borough}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Compact Filter Pills */}
          <div className="inline-flex items-center flex-wrap gap-1 p-1 rounded-xl border border-sl-border bg-sl-surface shadow-sl-hud w-fit">
            {isAsp ? (
              <>
                <button
                  type="button"
                  onClick={() => onKindFilterChange("all")}
                  className={`h-7 px-2.5 rounded-lg inline-flex items-center gap-1 text-xs font-semibold transition ${
                    kindFilter === "all"
                      ? "bg-sl-ink text-sl-bg"
                      : "text-sl-muted hover:text-sl-ink"
                  }`}
                >
                  <span>{tMap("filterAspAll")}</span>
                </button>
                <button
                  type="button"
                  onClick={() => onKindFilterChange("asp_sign_pole")}
                  className={`h-7 px-2.5 rounded-lg inline-flex items-center gap-1 text-xs font-semibold transition ${
                    kindFilter === "asp_sign_pole"
                      ? "bg-sl-ink text-sl-bg"
                      : "text-sl-muted hover:text-sl-ink"
                  }`}
                  data-testid="filter-asp-signs"
                >
                  <SignPoleIcon className="w-3.5 h-3.5" />
                  <span>{tMap("filterAspSignsShort")}</span>
                </button>
                <button
                  type="button"
                  onClick={() => onKindFilterChange("asp_blockface")}
                  className={`h-7 px-2.5 rounded-lg inline-flex items-center gap-1 text-xs font-semibold transition ${
                    kindFilter === "asp_blockface"
                      ? "bg-sl-ink text-sl-bg"
                      : "text-sl-muted hover:text-sl-ink"
                  }`}
                  data-testid="filter-asp-blockfaces"
                >
                  <BlockfaceIcon className="w-3.5 h-3.5" />
                  <span>{tMap("filterAspBlockfacesShort")}</span>
                </button>
              </>
            ) : (
              <>
                <button
                  type="button"
                  onClick={() => onKindFilterChange("all")}
                  className={`h-7 px-2.5 rounded-lg text-xs font-semibold transition ${
                    kindFilter === "all"
                      ? "bg-sl-ink text-sl-bg"
                      : "text-sl-muted hover:text-sl-ink"
                  }`}
                >
                  {tMap("filterAll")}
                </button>
                <button
                  type="button"
                  onClick={() => onKindFilterChange("subway_platform_barrier")}
                  className={`h-7 px-2.5 rounded-lg inline-flex items-center gap-1 text-xs font-semibold transition ${
                    kindFilter === "subway_platform_barrier"
                      ? "bg-sl-ink text-sl-bg"
                      : "text-sl-muted hover:text-sl-ink"
                  }`}
                >
                  <TransitTrainIcon className="w-3.5 h-3.5" />
                  <span>{tMap("filterBarriers")}</span>
                </button>
                <button
                  type="button"
                  onClick={() => onKindFilterChange("elevator_escalator")}
                  className={`h-7 px-2.5 rounded-lg text-xs font-semibold transition ${
                    kindFilter === "elevator_escalator"
                      ? "bg-sl-ink text-sl-bg"
                      : "text-sl-muted hover:text-sl-ink"
                  }`}
                >
                  {tMap("filterElevators")}
                </button>
                <button
                  type="button"
                  onClick={() => onKindFilterChange("subway_entrance")}
                  className={`h-7 px-2.5 rounded-lg text-xs font-semibold transition ${
                    kindFilter === "subway_entrance"
                      ? "bg-sl-ink text-sl-bg"
                      : "text-sl-muted hover:text-sl-ink"
                  }`}
                >
                  {tMap("filterEntrances")}
                </button>
              </>
            )}
          </div>
        </div>

        {/* Dynamic Pan "Search This Area" Pill */}
        {pannedCenter && (
          <div className="pointer-events-auto">
            <button
              type="button"
              onClick={() => {
                onJumpToLocation(pannedCenter);
                setPannedCenter(null);
              }}
              className="h-8 px-3 rounded-full border border-sl-border bg-sl-surface text-sl-ink shadow-sl-hud inline-flex items-center gap-1.5 text-xs font-bold hover:opacity-90 transition"
              data-testid="search-area-btn"
            >
              <Search className="w-3.5 h-3.5 text-sl-cobalt" />
              <span>{tMap("searchThisArea")}</span>
            </button>
          </div>
        )}
      </div>

      {/* Offline Cache or Outside-NYC Graceful Fallback Pill */}
      <div className="absolute bottom-3 left-3 right-24 sm:right-auto sm:max-w-md z-20 space-y-1.5">
        {fromOfflineCache && (
          <div
            className="rounded-xl border px-3 py-1.5 text-xs font-semibold shadow-sl-hud sl-badge-amber"
            data-testid="offline-cache-banner"
          >
            {tMap("cachedBanner", { count: assets.length })}
          </div>
        )}

        {outsideNycBanner && (
          <div
            className="rounded-xl border border-sl-cobalt bg-sl-surface px-3 py-2 shadow-sl-hud flex items-center justify-between gap-2 text-xs"
            data-testid="outside-nyc-banner"
          >
            <span className="inline-flex items-center gap-2 text-sl-ink font-medium">
              <MapPin className="w-4 h-4 text-sl-cobalt shrink-0" />
              <span>{tMap("outsideNycFallback")}</span>
            </span>
            <button
              type="button"
              onClick={onDismissOutsideNyc}
              className="h-6 px-2 rounded-md bg-sl-surface-alt text-xs font-semibold text-sl-ink shrink-0"
            >
              {tMap("dismissBtn")}
            </button>
          </div>
        )}
      </div>

      {/* Bottom-Right Floating Locate Me + Legend Controls */}
      <div className="absolute bottom-3 right-3 z-20 flex flex-col items-end gap-2">
        {showLegend && (
          <div
            className="w-64 rounded-xl border border-sl-border bg-sl-surface p-3 shadow-sl-hud text-xs space-y-2"
            data-testid="map-legend-popover"
          >
            <div className="flex items-center justify-between font-bold text-sl-ink pb-1.5 border-b border-sl-border">
              <span>{tAsp("legendTitle")}</span>
              <button
                type="button"
                onClick={() => setShowLegend(false)}
                className="p-0.5 rounded text-sl-muted hover:text-sl-ink"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
            <div className="flex items-center gap-2 text-sl-ink">
              <span className="w-3.5 h-2 rounded-full inline-block bg-[#F59E0B] shrink-0" />
              <span>{tAsp("legendAmber")}</span>
            </div>
            <div className="flex items-center gap-2 text-sl-ink">
              <span className="w-3.5 h-2 rounded-full inline-block bg-[#059669] shrink-0" />
              <span>{tAsp("legendEmerald")}</span>
            </div>
            <div className="flex items-center gap-2 text-sl-ink">
              <span className="w-3.5 h-2 rounded-full inline-block bg-[#DC2626] shrink-0" />
              <span>{tAsp("legendRed")}</span>
            </div>
            <div className="flex items-center gap-2 text-sl-ink">
              <span className="w-3.5 h-2 rounded-full inline-block bg-[#2563EB] shrink-0" />
              <span>{tAsp("legendCobalt")}</span>
            </div>
            <div className="flex items-center gap-2 text-sl-ink">
              <span className="w-3 h-3 rounded-full inline-block border-2 border-white bg-[#2563EB] shrink-0" />
              <span>{tAsp("legendGps")}</span>
            </div>
          </div>
        )}

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={onLocateMe}
            title={tMap("locateMe")}
            aria-label={tMap("locateMe")}
            className="w-9 h-9 rounded-xl border border-sl-border bg-sl-surface text-sl-cobalt shadow-sl-hud inline-flex items-center justify-center hover:opacity-90 transition"
            data-testid="locate-me-btn"
          >
            <LocateFixed className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={() => setShowLegend(!showLegend)}
            title={tAsp("legendTitle")}
            aria-label={tAsp("legendTitle")}
            className={`w-9 h-9 rounded-xl border shadow-sl-hud inline-flex items-center justify-center transition ${
              showLegend
                ? "bg-sl-ink text-sl-bg border-sl-ink"
                : "bg-sl-surface text-sl-ink border-sl-border hover:opacity-90"
            }`}
            data-testid="map-legend-btn"
          >
            <Layers className="w-4 h-4" />
          </button>
        </div>
      </div>
    </div>
  );
}
