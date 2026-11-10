"use client";

export interface TelemetryEvent {
  action: string;
  target?: string;
  details?: Record<string, any>;
  timestamp: string;
}

class TelemetryManager {
  private queue: TelemetryEvent[] = [];
  private flushTimer: ReturnType<typeof setTimeout> | null = null;
  private readonly FLUSH_INTERVAL_MS = 15000;
  private readonly MAX_BATCH_SIZE = 8;
  private lastActionKey: string = "";
  private lastActionTime: number = 0;
  private isAuthenticated: boolean = false;

  constructor() {
    if (typeof window !== "undefined") {
      // Flush on page unload or visibility change
      window.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "hidden") {
          this.flush(true);
        }
      });
      window.addEventListener("beforeunload", () => {
        this.flush(true);
      });
    }
  }

  public setAuthenticated(authenticated: boolean) {
    this.isAuthenticated = Boolean(authenticated);
    if (!this.isAuthenticated) {
      this.queue = [];
      if (this.flushTimer) {
        clearTimeout(this.flushTimer);
        this.flushTimer = null;
      }
    }
  }

  public track(action: string, target?: string, details?: Record<string, any>) {
    if (typeof window === "undefined" || !this.isAuthenticated) return;

    // Deduplicate identical consecutive actions within 1.5 seconds
    const actionKey = `${action}:${target ?? ""}`;
    const now = Date.now();
    if (actionKey === this.lastActionKey && now - this.lastActionTime < 1500) {
      return;
    }
    this.lastActionKey = actionKey;
    this.lastActionTime = now;

    const event: TelemetryEvent = {
      action,
      target: target ? String(target).substring(0, 100) : undefined,
      details,
      timestamp: new Date().toISOString()
    };

    this.queue.push(event);

    // If queue reaches batch ceiling, flush immediately
    if (this.queue.length >= this.MAX_BATCH_SIZE) {
      this.flush(false);
    } else if (!this.flushTimer) {
      // Schedule timed flush
      this.flushTimer = setTimeout(() => {
        this.flush(false);
      }, this.FLUSH_INTERVAL_MS);
    }
  }

  public flush(isBeacon = false) {
    if (this.flushTimer) {
      clearTimeout(this.flushTimer);
      this.flushTimer = null;
    }

    if (!this.isAuthenticated) {
      this.queue = [];
      return;
    }

    if (this.queue.length === 0) return;

    const batch = this.queue.splice(0, 20); // Flush up to 20 events per batch
    const payload = JSON.stringify({ events: batch });

    if (isBeacon && typeof navigator !== "undefined" && typeof navigator.sendBeacon === "function") {
      try {
        const blob = new Blob([payload], { type: "application/json" });
        navigator.sendBeacon("/api/telemetry/activity", blob);
        return;
      } catch (e) {
        // Fall through to fetch if beacon fails
      }
    }

    if (typeof fetch !== "undefined") {
      // Fire-and-forget async fetch
      fetch("/api/telemetry/activity", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: payload,
        keepalive: true
      }).catch((err) => {
        // Silently discard to prevent interrupting user experience
        console.debug("[Telemetry] Failed to deliver batch:", err);
      });
    }
  }
}

// Singleton client instance
let telemetryInstance: TelemetryManager | null = null;

export function getTelemetry(): TelemetryManager {
  if (!telemetryInstance) {
    telemetryInstance = new TelemetryManager();
  }
  return telemetryInstance;
}

export function setTelemetryAuthenticated(authenticated: boolean) {
  try {
    getTelemetry().setAuthenticated(authenticated);
  } catch (err) {
    // Fail-safe
  }
}

export function trackActivity(action: string, target?: string, details?: Record<string, any>) {
  try {
    getTelemetry().track(action, target, details);
  } catch (err) {
    // Fail-safe
  }
}
