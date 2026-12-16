"use client";

import React from "react";
import { useTranslations } from "next-intl";

const MTA_COLORS: Record<string, { bg: string; fg: string }> = {
  "1": { bg: "#EE352E", fg: "#FFFFFF" },
  "2": { bg: "#EE352E", fg: "#FFFFFF" },
  "3": { bg: "#EE352E", fg: "#FFFFFF" },
  "4": { bg: "#00933C", fg: "#FFFFFF" },
  "5": { bg: "#00933C", fg: "#FFFFFF" },
  "6": { bg: "#00933C", fg: "#FFFFFF" },
  "7": { bg: "#B933AD", fg: "#FFFFFF" },
  A: { bg: "#0039A6", fg: "#FFFFFF" },
  C: { bg: "#0039A6", fg: "#FFFFFF" },
  E: { bg: "#0039A6", fg: "#FFFFFF" },
  SIR: { bg: "#0039A6", fg: "#FFFFFF" },
  B: { bg: "#FF6319", fg: "#FFFFFF" },
  D: { bg: "#FF6319", fg: "#FFFFFF" },
  F: { bg: "#FF6319", fg: "#FFFFFF" },
  M: { bg: "#FF6319", fg: "#FFFFFF" },
  G: { bg: "#6CBE45", fg: "#FFFFFF" },
  J: { bg: "#996633", fg: "#FFFFFF" },
  Z: { bg: "#996633", fg: "#FFFFFF" },
  L: { bg: "#A7A9AC", fg: "#0A0A0B" },
  N: { bg: "#FCCC0A", fg: "#0A0A0B" },
  Q: { bg: "#FCCC0A", fg: "#0A0A0B" },
  R: { bg: "#FCCC0A", fg: "#0A0A0B" },
  W: { bg: "#FCCC0A", fg: "#0A0A0B" },
  S: { bg: "#808183", fg: "#FFFFFF" }
};

export function MtaBullet({ route }: { route: string }) {
  const tMap = useTranslations("map");
  const key = route.trim().toUpperCase();
  const palette = MTA_COLORS[key] || { bg: "#0A0A0B", fg: "#FAFAF9" };
  return (
    <span
      className="mta-bullet"
      style={{
        backgroundColor: palette.bg,
        color: palette.fg
      }}
      aria-label={tMap("routeAria", { route: key })}
    >
      {key}
    </span>
  );
}
