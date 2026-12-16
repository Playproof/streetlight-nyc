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

export function MapCanvas({
  center,
  assets,
  selectedAssetId,
  onSelectAsset
}: MapCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const markersRef = useRef<maplibregl.Marker[]>([]);

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: "https://tiles.openfreemap.org/styles/positron",
      center: [center.lon, center.lat],
      zoom: 15.2,
      attributionControl: false
    });

    map.on("error", () => {
      // Suppress vector tile network errors while offline underground
    });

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
      if (asset.live_outage?.is_out || asset.mta_discrepancy) {
        el.classList.add("sl-map-pin-outage");
      } else if (!asset.is_stale) {
        el.classList.add("sl-map-pin-verified");
      } else if (asset.kind === "subway_entrance") {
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
