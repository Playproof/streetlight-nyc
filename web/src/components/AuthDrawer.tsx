"use client";

import React from "react";
import { useTranslations } from "next-intl";
import { KeyRound, X } from "lucide-react";

interface AuthDrawerProps {
  emailInput: string;
  tokenInput: string;
  passkeyHandle: string;
  authBusy: boolean;
  authError: string | null;
  onEmailChange: (v: string) => void;
  onTokenChange: (v: string) => void;
  onPasskeyHandleChange: (v: string) => void;
  onSendMagicLink: (e: React.FormEvent) => void;
  onVerifyToken: (e: React.FormEvent) => void;
  onPasskeyRegister: () => void;
  onPasskeyLogin: () => void;
  onClose: () => void;
}

export function AuthDrawer({
  emailInput,
  tokenInput,
  passkeyHandle,
  authBusy,
  authError,
  onEmailChange,
  onTokenChange,
  onPasskeyHandleChange,
  onSendMagicLink,
  onVerifyToken,
  onPasskeyRegister,
  onPasskeyLogin,
  onClose
}: AuthDrawerProps) {
  const tAuth = useTranslations("auth");

  return (
    <section
      className="border-b border-sl-border bg-sl-surface px-4 py-3 sl-no-print"
      data-testid="auth-drawer"
    >
      <div className="max-w-5xl mx-auto">
        <div className="flex items-start justify-between gap-3 mb-2">
          <div>
            <h2 className="text-sm font-bold text-sl-ink">{tAuth("title")}</h2>
            <p className="text-xs text-sl-muted">{tAuth("notice")}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="w-7 h-7 rounded-lg border border-sl-border inline-flex items-center justify-center text-sl-muted hover:text-sl-ink"
            aria-label={tAuth("closeBtn")}
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {authError && (
          <div className="mb-2.5 rounded-lg border px-3 py-2 text-xs font-semibold sl-badge-red">
            {authError}
          </div>
        )}

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="space-y-2">
            <form onSubmit={onSendMagicLink} className="flex gap-2">
              <input
                type="email"
                required
                value={emailInput}
                onChange={(e) => onEmailChange(e.target.value)}
                placeholder={tAuth("emailPlaceholder")}
                aria-label={tAuth("emailLabel")}
                className="h-9 flex-1 rounded-lg border border-sl-border bg-sl-bg px-3 text-xs text-sl-ink outline-none focus:border-sl-border-strong"
                data-testid="magic-email-input"
              />
              <button
                type="submit"
                className="h-9 px-3 rounded-lg bg-sl-ink text-sl-bg text-xs font-bold hover:opacity-90 disabled:opacity-45 whitespace-nowrap"
                disabled={authBusy}
                data-testid="magic-send-btn"
              >
                {authBusy ? tAuth("sending") : tAuth("sendLink")}
              </button>
            </form>

            <form onSubmit={onVerifyToken} className="flex gap-2">
              <input
                type="text"
                required
                value={tokenInput}
                onChange={(e) => onTokenChange(e.target.value)}
                placeholder={tAuth("tokenPlaceholder")}
                aria-label={tAuth("tokenLabel")}
                className="h-9 flex-1 rounded-lg border border-sl-border bg-sl-bg px-3 text-xs text-sl-ink outline-none focus:border-sl-border-strong font-mono"
                data-testid="magic-token-input"
              />
              <button
                type="submit"
                className="h-9 px-3 rounded-lg text-white text-xs font-bold hover:opacity-90 disabled:opacity-45 whitespace-nowrap"
                style={{ backgroundColor: "var(--sl-emerald)" }}
                disabled={authBusy || !tokenInput}
                data-testid="magic-verify-btn"
              >
                {tAuth("verifyToken")}
              </button>
            </form>
          </div>

          <div className="flex flex-col justify-between gap-2 rounded-xl border border-sl-border bg-sl-bg p-2.5">
            <button
              type="button"
              className="h-9 px-3 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt text-xs font-semibold text-sl-ink inline-flex items-center justify-center gap-1.5 disabled:opacity-45"
              disabled={authBusy}
              onClick={onPasskeyRegister}
            >
              <KeyRound className="w-3.5 h-3.5" />
              <span>{tAuth("passkeyRegister")}</span>
            </button>
            <div className="flex gap-2">
              <input
                type="text"
                value={passkeyHandle}
                onChange={(e) => onPasskeyHandleChange(e.target.value)}
                placeholder={tAuth("handleHintPlaceholder")}
                className="h-9 flex-1 rounded-lg border border-sl-border bg-sl-surface px-3 text-xs text-sl-ink outline-none focus:border-sl-border-strong"
              />
              <button
                type="button"
                className="h-9 px-3 rounded-lg border border-sl-border bg-sl-surface hover:bg-sl-surface-alt text-xs font-semibold text-sl-ink disabled:opacity-45 whitespace-nowrap"
                disabled={authBusy || !passkeyHandle.trim()}
                onClick={onPasskeyLogin}
              >
                {tAuth("passkeyLogin")}
              </button>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
