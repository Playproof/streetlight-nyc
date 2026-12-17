"use client";

import React from "react";
import { useTranslations } from "next-intl";
import { Inbox, RefreshCw, Trash2 } from "lucide-react";
import type { OutboxErrorCode } from "@/lib/api";
import type { OutboxSubmission } from "@/lib/offlineDb";

interface OutboxPanelProps {
  items: OutboxSubmission[];
  isOnline: boolean;
  flushing: boolean;
  onManualFlush: () => void;
  onDiscard: (localId: number) => void;
}

export function OutboxPanel({
  items,
  isOnline,
  flushing,
  onManualFlush,
  onDiscard
}: OutboxPanelProps) {
  const tOutbox = useTranslations("outbox");

  function formatOutboxError(code?: string | null): string | null {
    if (!code) return null;
    const valid: OutboxErrorCode[] = ["errPresign", "errUpload", "errSubmit", "errNetwork"];
    if (valid.includes(code as OutboxErrorCode)) {
      return tOutbox(code as OutboxErrorCode);
    }
    return tOutbox("errSubmit");
  }

  return (
    <section className="space-y-3" data-testid="outbox-panel">
      <div className="flex items-start justify-between gap-2 pb-2 border-b border-sl-border">
        <div>
          <h2 className="text-sm font-bold text-sl-ink">{tOutbox("title")}</h2>
          <p className="text-xs text-sl-muted">
            {tOutbox("queuedCount", { count: items.length })}
          </p>
        </div>
        <button
          type="button"
          className="h-8 px-3 rounded-lg bg-sl-ink text-sl-bg text-xs font-bold inline-flex items-center gap-1.5 hover:opacity-90 disabled:opacity-40 shrink-0"
          disabled={flushing || !isOnline || items.length === 0}
          onClick={onManualFlush}
          data-testid="flush-outbox-btn"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${flushing ? "animate-spin" : ""}`} />
          <span>{flushing ? tOutbox("syncing") : tOutbox("syncNow")}</span>
        </button>
      </div>

      {items.length === 0 ? (
        <div
          className="rounded-xl border border-sl-border bg-sl-bg p-6 text-center space-y-2"
          data-testid="outbox-empty"
        >
          <div className="w-9 h-9 rounded-full mx-auto bg-sl-surface border border-sl-border inline-flex items-center justify-center text-sl-muted">
            <Inbox className="w-4 h-4" />
          </div>
          <p className="text-xs text-sl-muted">{tOutbox("empty")}</p>
        </div>
      ) : (
        <div className="space-y-2">
          {items.map((item) => (
            <div
              key={item.local_id}
              className="rounded-xl border border-sl-border bg-sl-bg p-3 flex items-start justify-between gap-2.5"
              data-testid="outbox-row"
            >
              <div className="min-w-0">
                <div className="text-xs font-bold text-sl-ink truncate">{item.asset_label}</div>
                <div className="text-xs text-sl-muted font-mono mt-0.5">
                  {tOutbox("outboxItemMeta", {
                    ts: item.captured_at,
                    kb: Math.max(1, Math.round(item.primary_webp.size / 1024))
                  })}
                </div>
                {item.last_error && (
                  <div className="text-xs font-semibold text-sl-red mt-1">
                    {formatOutboxError(item.last_error)}
                  </div>
                )}
              </div>

              <div className="flex flex-col items-end gap-1.5 shrink-0">
                <span
                  className={`px-2 py-0.5 rounded-full border text-xs font-semibold ${
                    item.sync_status === "failed" ? "sl-badge-red" : "sl-badge-amber"
                  }`}
                >
                  {item.sync_status === "syncing"
                    ? tOutbox("statusSyncing")
                    : item.sync_status === "failed"
                      ? tOutbox("statusFailed")
                      : tOutbox("statusPending")}
                </span>
                <button
                  type="button"
                  onClick={() => item.local_id !== undefined && onDiscard(item.local_id)}
                  className="inline-flex items-center gap-1 text-xs font-semibold text-sl-muted hover:text-sl-red"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  <span>{tOutbox("removeBtn")}</span>
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
