"use client";

import React from "react";

interface IconProps {
  className?: string;
}

export function StreetlightLogo({ className = "w-5 h-5" }: IconProps) {
  return (
    <svg viewBox="0 0 24 24" className={className} fill="none" aria-hidden="true">
      <path
        d="M5 21V6.5C5 4.6 6.5 3 8.5 3H15.5"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
      />
      <rect x="13" y="2" width="6" height="3.2" rx="1.2" fill="#F59E0B" />
      <path d="M16 5.5L21 15.5H11L16 5.5Z" fill="#F59E0B" fillOpacity="0.3" />
      <path d="M3 19.5H21" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <circle cx="16" cy="19.5" r="2" fill="#059669" />
    </svg>
  );
}

export function TransitTrainIcon({ className = "w-4 h-4" }: IconProps) {
  return (
    <svg viewBox="0 0 20 20" className={className} fill="none" aria-hidden="true">
      <rect x="4" y="2.5" width="12" height="12.5" rx="2.5" stroke="currentColor" strokeWidth="1.7" />
      <path d="M4 8.5H16" stroke="currentColor" strokeWidth="1.5" />
      <circle cx="7" cy="12" r="1" fill="currentColor" />
      <circle cx="13" cy="12" r="1" fill="currentColor" />
      <path d="M6.5 15L4.5 18M13.5 15L15.5 18" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}

export function CurbSignIcon({ className = "w-4 h-4" }: IconProps) {
  return (
    <svg viewBox="0 0 20 20" className={className} fill="none" aria-hidden="true">
      <path d="M3 15.5H17" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
      <path d="M5.5 15.5V4.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      <rect x="7.5" y="3.5" width="8.5" height="6" rx="1.2" stroke="currentColor" strokeWidth="1.5" />
      <path d="M9.5 6.5H14" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  );
}

export function BroomIcon({ className = "w-4 h-4" }: IconProps) {
  return (
    <svg viewBox="0 0 20 20" className={className} fill="none" aria-hidden="true">
      <path d="M13.5 2.5L9.5 9.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <path
        d="M5.5 9.5H13.5L15 15.5H4L5.5 9.5Z"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      <path
        d="M7.5 12.5V15.5M10 12.5V15.5M12 12.5V15.5"
        stroke="currentColor"
        strokeWidth="1.3"
        strokeLinecap="round"
      />
      <path d="M3 17.5H17" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

export function SignPoleIcon({ className = "w-4 h-4" }: IconProps) {
  return (
    <svg viewBox="0 0 20 20" className={className} fill="none" aria-hidden="true">
      <path d="M10 18V8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <rect x="4.5" y="2.5" width="11" height="7" rx="1.5" stroke="currentColor" strokeWidth="1.6" />
      <path d="M7 5.5H13M7 7.5H11" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  );
}

export function MissingSignIcon({ className = "w-4 h-4" }: IconProps) {
  return (
    <svg viewBox="0 0 20 20" className={className} fill="none" aria-hidden="true">
      <path d="M10 18V9.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M4.5 3.5L15.5 8.5M15.5 3.5L4.5 8.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
      <rect
        x="4"
        y="2.5"
        width="12"
        height="7"
        rx="1.3"
        stroke="currentColor"
        strokeWidth="1.4"
        strokeDasharray="2.5 2"
      />
    </svg>
  );
}

export function TicketShieldIcon({ className = "w-4 h-4" }: IconProps) {
  return (
    <svg viewBox="0 0 20 20" className={className} fill="none" aria-hidden="true">
      <path
        d="M10 2.2L16.5 4.8V9.6C16.5 13.7 13.8 16.9 10 18.2C6.2 16.9 3.5 13.7 3.5 9.6V4.8L10 2.2Z"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinejoin="round"
      />
      <path
        d="M7.3 10.1L9.2 12L13 8.1"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function RadarWaveIcon({ className = "w-4 h-4" }: IconProps) {
  return (
    <svg viewBox="0 0 20 20" className={className} fill="none" aria-hidden="true">
      <circle cx="10" cy="14" r="2" fill="currentColor" />
      <path d="M6.2 10.8A5.2 5.2 0 0 1 13.8 10.8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      <path d="M3.5 8A9 9 0 0 1 16.5 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}

export function BlockfaceIcon({ className = "w-4 h-4" }: IconProps) {
  return (
    <svg viewBox="0 0 20 20" className={className} fill="none" aria-hidden="true">
      <path d="M4 15L16 5" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
      <path d="M3 10.5L11.5 3.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeDasharray="2 2" />
      <circle cx="4" cy="15" r="2" fill="currentColor" />
      <circle cx="16" cy="5" r="2" fill="currentColor" />
    </svg>
  );
}

export function GhostBroomIcon({ className = "w-4 h-4" }: IconProps) {
  return (
    <svg viewBox="0 0 20 20" className={className} fill="none" aria-hidden="true">
      <path
        d="M10 2.5C6.7 2.5 4.5 5 4.5 8.5V16.5L7 14.8L10 16.5L13 14.8L15.5 16.5V8.5C15.5 5 13.3 2.5 10 2.5Z"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      <circle cx="8" cy="8.5" r="1" fill="currentColor" />
      <circle cx="12" cy="8.5" r="1" fill="currentColor" />
      <path d="M7.5 12H12.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}
