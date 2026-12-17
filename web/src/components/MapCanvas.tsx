"use client";

import React, { useEffect, useRef } from "react";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import type { NearbyAsset } from "@/lib/types";

interface MapCanvasProps {
  center: { lat: number; lon: number };
  assets: NearbyAsset[];
  selectedAssetId: string | null;
  onSelectAsset: (asset: NearbyAsset) => void;
}

const BLOCKFACE_SOURCE_ID = "sl-asp-blockfaces";
const BLOCKFACE_LAYER_ID = "sl-asp-blockfaces-line";

const OFFLINE_VIGNELLI_STYLE: maplibregl.StyleSpecification = {
  version: 8,
  sources: {},
  layers: [
    {
      id: "sl-offline-bg",
      type: "background",
      paint: { "background-color": "#FAFAF9" }
    }
  ]
};

function buildBlockfaceFeatureCollection(assets: NearbyAsset[], selectedAssetId: string | null) {
  const features = assets
    .filter((a) => a.kind === "asp_blockface" && a.segment_geojson)
    .map((a) => {
      let color = "#0A0A0B";
      if (a.asp_live?.dsny_discrepancy) {
        color = "#EE352E";
      } else if (
        a.asp_live?.phase === "window_active" ||
        a.asp_live?.phase === "broom_passed_hold" ||
        a.asp_live?.phase === "post_window_audit"
      ) {
        color = "#FCCC0A";
      } else if (!a.is_stale) {
        color = "#00933C";
      }
      return {
        type: "Feature" as const,
        properties: {
          asset_id: a.asset_id,
          color,
          width: a.asset_id === selectedAssetId ? 8 : 5
        },
        geometry: a.segment_geojson!
      };
    });
  return {
    type: "FeatureCollection" as const,
    features
  };
}

export function MapCanvas({
  center,
  assets,
  selectedAssetId,
  onSelectAsset
}: MapCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const markersRef = useRef<maplibregl.Marker[]>([]);
  const assetsRef = useRef<NearbyAsset[]>(assets);
  const onSelectRef = useRef(onSelectAsset);
  assetsRef.current = assets;
  onSelectRef.current = onSelectAsset;

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const initialStyle =
      typeof navigator !== "undefined" && !navigator.onLine
        ? OFFLINE_VIGNELLI_STYLE
        : "https://tiles.openfreemap.org/styles/positron";

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: initialStyle,
      center: [center.lon, center.lat],
      zoom: 15.2,
      attributionControl: false
    });

    const attachBlockfaceLayer = () => {
      if (map.getSource(BLOCKFACE_SOURCE_ID)) return;
      map.addSource(BLOCKFACE_SOURCE_ID, {
        type: "geojson",
        data: buildBlockfaceFeatureCollection(assetsRef.current, null)
      });
      map.addLayer({
        id: BLOCKFACE_LAYER_ID,
        type: "line",
        source: BLOCKFACE_SOURCE_ID,
        layout: {
          "line-cap": "square",
          "line-join": "miter"
        },
        paint: {
          "line-color": ["get", "color"],
          "line-width": ["get", "width"],
          "line-opacity": 0.9
        }
      });
      map.on("click", BLOCKFACE_LAYER_ID, (ev) => {
        const aid = ev.features?.[0]?.properties?.asset_id;
        if (!aid) return;
        const match = assetsRef.current.find((a) => a.asset_id === String(aid));
        if (match) onSelectRef.current(match);
      });
    };

    let fellBackOffline = typeof navigator !== "undefined" && !navigator.onLine;
    map.on("error", () => {
      // Fall back to inline Vignelli canvas style offline so ASP GeoJSON blockface lines always render
      if (!fellBackOffline && !map.isStyleLoaded()) {
        fellBackOffline = true;
        map.setStyle(OFFLINE_VIGNELLI_STYLE);
      }
    });

    map.on("style.load", attachBlockfaceLayer);
    map.on("load", attachBlockfaceLayer);

    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (!mapRef.current) return;
    mapRef.current.jumpTo({ center: [center.lon, center.lat], zoom: 15.4 });
  }, [center.lat, center.lon]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    const src = map.getSource(BLOCKFACE_SOURCE_ID) as maplibregl.GeoJSONSource | undefined;
    if (src) {
      src.setData(buildBlockfaceFeatureCollection(assets, selectedAssetId));
    }

    for (const mk of markersRef.current) {
      mk.remove();
    }
    markersRef.current = [];

    for (const asset of assets) {
      const el = document.createElement("button");
      el.type = "button";
      el.className = "sl-map-pin";
      if (asset.asset_id === selectedAssetId) {
        el.classList.add("sl-map-pin-active");
      }
      if (
        asset.live_outage?.is_out ||
        asset.mta_discrepancy ||
        asset.asp_live?.dot_sign_discrepancy ||
        asset.asp_live?.dsny_discrepancy
      ) {
        el.classList.add("sl-map-pin-outage");
      } else if (!asset.is_stale) {
        el.classList.add("sl-map-pin-verified");
      } else if (asset.kind === "subway_entrance" || asset.kind === "asp_blockface") {
        el.classList.add("sl-map-pin-entrance");
      }

      el.title = `${asset.official_meta.stop_name || asset.external_key}`;
      el.onclick = () => onSelectAsset(asset);

      const marker = new maplibregl.Marker({ element: el })
        .setLngLat([asset.lon, asset.lat])
        .addTo(map);
      markersRef.current.push(marker);
    }
  }, [assets, selectedAssetId, onSelectAsset]);

  return (
    <div className="sl-map-wrapper">
      <div ref={containerRef} className="sl-map-canvas" data-testid="maplibre-canvas" />
    </div>
  );
}
