import type { SuiteApp } from "./types";

export interface GeosearchResult {
  id: string;
  label: string;
  borough: string;
  lat: number;
  lon: number;
  isOfflineFallback?: boolean;
}

export const NYC_BOUNDS = {
  minLat: 40.47,
  maxLat: 40.92,
  minLon: -74.26,
  maxLon: -73.68
};

export function isInsideNyc(lat: number, lon: number): boolean {
  return (
    lat >= NYC_BOUNDS.minLat &&
    lat <= NYC_BOUNDS.maxLat &&
    lon >= NYC_BOUNDS.minLon &&
    lon <= NYC_BOUNDS.maxLon
  );
}

export const CURATED_NYC_LOCATIONS: Record<SuiteApp, GeosearchResult[]> = {
  asp: [
    {
      id: "curated-clinton",
      label: "Clinton St & State St, Brooklyn Heights",
      borough: "Bk",
      lat: 40.691054,
      lon: -73.99391,
      isOfflineFallback: true
    },
    {
      id: "curated-sterling",
      label: "Sterling St & Bedford Ave, Prospect Lefferts",
      borough: "Bk",
      lat: 40.662534,
      lon: -73.960413,
      isOfflineFallback: true
    },
    {
      id: "curated-eighth",
      label: "8 Ave & W 14 St, West Village",
      borough: "M",
      lat: 40.737792,
      lon: -74.004558,
      isOfflineFallback: true
    },
    {
      id: "curated-astoria-curb",
      label: "31 St & Ditmars Blvd, Astoria",
      borough: "Q",
      lat: 40.775048,
      lon: -73.911903,
      isOfflineFallback: true
    }
  ],
  transit: [
    {
      id: "curated-astoria",
      label: "Astoria-Ditmars Blvd (N/W · Elevated)",
      borough: "Q",
      lat: 40.775036,
      lon: -73.912034,
      isOfflineFallback: true
    },
    {
      id: "curated-barclays",
      label: "Atlantic Av-Barclays Ctr (Subway)",
      borough: "Bk",
      lat: 40.683905,
      lon: -73.978879,
      isOfflineFallback: true
    },
    {
      id: "curated-unionsq",
      label: "14 St-Union Sq (Subway)",
      borough: "M",
      lat: 40.73501,
      lon: -73.99015,
      isOfflineFallback: true
    }
  ]
};

const BOROUGH_SHORT: Record<string, string> = {
  Manhattan: "M",
  Bronx: "Bx",
  Brooklyn: "Bk",
  Queens: "Q",
  "Staten Island": "SI"
};

export async function searchNycPlaces(
  query: string,
  suiteApp: SuiteApp,
  signal?: AbortSignal
): Promise<GeosearchResult[]> {
  const trimmed = query.trim();
  const curated = CURATED_NYC_LOCATIONS[suiteApp];

  if (!trimmed) {
    return curated;
  }

  const lower = trimmed.toLowerCase();
  const localMatches = curated.filter((c) => c.label.toLowerCase().includes(lower));

  if (typeof navigator !== "undefined" && !navigator.onLine) {
    return localMatches.length > 0 ? localMatches : curated;
  }

  try {
    const url = `https://geosearch.planninglabs.nyc/v2/autocomplete?text=${encodeURIComponent(trimmed)}&size=5`;
    const res = await fetch(url, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal
    });
    if (!res.ok) {
      return localMatches;
    }
    const data = (await res.json()) as {
      features?: Array<{
        geometry?: { coordinates?: [number, number] };
        properties?: { id?: string; label?: string; borough?: string; name?: string };
      }>;
    };
    const features = Array.isArray(data.features) ? data.features : [];
    const mapped: GeosearchResult[] = [];
    for (let i = 0; i < features.length; i++) {
      const f = features[i];
      const coords = f.geometry?.coordinates;
      if (!coords || coords.length < 2) continue;
      const lon = Number(coords[0]);
      const lat = Number(coords[1]);
      if (!Number.isFinite(lat) || !Number.isFinite(lon)) continue;
      const rawBoro = f.properties?.borough || "";
      mapped.push({
        id: f.properties?.id || `geo-${i}-${lat.toFixed(4)}`,
        label: f.properties?.label || f.properties?.name || trimmed,
        borough: BOROUGH_SHORT[rawBoro] || rawBoro || "NYC",
        lat,
        lon
      });
    }
    return mapped.length > 0 ? mapped : localMatches;
  } catch {
    return localMatches;
  }
}
