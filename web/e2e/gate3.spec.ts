import { expect, test, type Page } from "@playwright/test";
import enMessages from "../src/messages/en.json";
import esMessages from "../src/messages/es.json";

const API_BASE = "http://localhost:8000/api/v1";

function collectLeafKeys(obj: Record<string, unknown>, prefix = ""): string[] {
  const keys: string[] = [];
  for (const [k, v] of Object.entries(obj)) {
    const next = prefix ? `${prefix}.${k}` : k;
    if (v && typeof v === "object" && !Array.isArray(v)) {
      keys.push(...collectLeafKeys(v as Record<string, unknown>, next));
    } else {
      expect(typeof v).toBe("string");
      expect(String(v).trim().length).toBeGreaterThan(0);
      keys.push(next);
    }
  }
  return keys.sort();
}

async function signInViaUi(page: Page, email: string): Promise<void> {
  await page.getByTestId("open-signin-btn").click();
  await page.getByTestId("magic-email-input").fill(email);
  await page.getByTestId("magic-send-btn").click();
  await expect(page.getByTestId("magic-token-input")).not.toHaveValue("");
  await page.getByTestId("magic-verify-btn").click();
  await expect(page.getByTestId("user-profile-strip")).toBeVisible();
}

test.describe("Gate 3 — Streetlight.nyc Bilingual Offline-First PWA E2E", () => {
  test("1. EN <-> ES bilingual translation parity & live locale toggle with zero missing keys", async ({
    page
  }) => {
    const enKeys = collectLeafKeys(enMessages);
    const esKeys = collectLeafKeys(esMessages);
    expect(enKeys).toEqual(esKeys);

    const consoleErrors: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error" && msg.text().includes("MISSING_MESSAGE")) {
        consoleErrors.push(msg.text());
      }
    });

    await page.goto("/en");
    await expect(page.getByTestId("tab-map-btn")).toHaveText("Field Map");
    await expect(page.getByTestId("tab-review-btn")).toHaveText("Verify Queue");

    // Toggle to Spanish
    await page.getByTestId("locale-es-btn").click();
    await page.waitForURL("**/es");
    await expect(page.getByTestId("tab-map-btn")).toHaveText("Mapa de Campo");
    await expect(page.getByTestId("tab-review-btn")).toHaveText("Cola de Verificación");

    // Toggle back to English
    await page.getByTestId("locale-en-btn").click();
    await page.waitForURL("**/en");
    await expect(page.getByTestId("tab-map-btn")).toHaveText("Field Map");

    // Verify new Evolved Signage HUD controls (3-step Onboarding, Legend, NYC Geosearch)
    await page.getByTestId("open-onboarding-btn").click();
    await expect(page.getByTestId("onboarding-modal")).toBeVisible();
    await page.getByTestId("onboarding-start-btn").click();
    await expect(page.getByTestId("onboarding-modal")).toBeHidden();

    await page.getByTestId("map-legend-btn").click();
    await expect(page.getByTestId("map-legend-popover")).toBeVisible();
    await page.getByTestId("map-legend-btn").click();

    await page.getByTestId("nyc-search-input").click();
    await expect(page.getByTestId("nyc-search-results")).toBeVisible();

    await page.getByTestId("donate-fab-desktop").click();
    await expect(page.getByTestId("support-modal")).toBeVisible();
    await page.getByTestId("support-modal").getByRole("button").first().click();
    await expect(page.getByTestId("support-modal")).toBeHidden();

    expect(consoleErrors).toEqual([]);
  });

  test("2. Offline camera capture queues into IndexedDB and auto-syncs on network reconnect, then peer review promotes to CC BY 4.0 GeoJSON", async ({
    browser
  }) => {
    const runNonce = Date.now();

    // Context 1: Field Contributor at Astoria-Ditmars Blvd (Elevated)
    const fieldContext = await browser.newContext({
      permissions: ["camera", "geolocation"],
      geolocation: { latitude: 40.775036, longitude: -73.912034, accuracy: 7 }
    });
    const fieldPage = await fieldContext.newPage();
    await fieldPage.goto("/en");

    // Sign in pseudonymously while online & wait for Astoria assets to cache into Dexie IndexedDB
    await signInViaUi(fieldPage, `field-${runNonce}@nyc.example`);
    const targetCard = fieldPage.getByTestId("asset-card-station:1:southbound");
    await expect(targetCard).toBeVisible();

    // Go OFFLINE (simulating zero cell signal on subway)
    await fieldContext.setOffline(true);
    await expect(fieldPage.getByTestId("network-status-pill")).toContainText("OFFLINE");

    // Open Live In-App Camera on station:1:southbound while OFFLINE
    await fieldPage.getByTestId("capture-btn-station:1:southbound").click();
    await expect(fieldPage.getByTestId("camera-modal")).toBeVisible();
    await expect(fieldPage.getByTestId("live-camera-video")).toBeVisible();

    // Capture frame through WebP/EXIF-stripping Web Worker
    const shutterBtn = fieldPage.getByTestId("shutter-primary-btn");
    await expect(shutterBtn).toBeEnabled();
    await shutterBtn.click();
    await expect(fieldPage.getByTestId("primary-webp-ready")).toBeVisible();

    // Queue submission while OFFLINE -> verify IndexedDB Outbox holds 1 pending item
    await fieldPage.getByTestId("submit-capture-btn").click();
    await expect(fieldPage.getByTestId("camera-modal")).toBeHidden();
    await expect(fieldPage.getByTestId("tab-outbox-btn")).toContainText("(1)");

    await fieldPage.getByTestId("tab-outbox-btn").click();
    await expect(fieldPage.getByTestId("outbox-row")).toHaveCount(1);

    // Reconnect network -> auto-flush drains IndexedDB outbox to FastAPI + S3!
    await fieldContext.setOffline(false);
    await expect(fieldPage.getByTestId("network-status-pill")).toContainText("ONLINE");
    await expect(fieldPage.getByTestId("outbox-empty")).toBeVisible({ timeout: 15_000 });
    await expect(fieldPage.getByTestId("tab-outbox-btn")).toContainText("(0)");
    await expect(fieldPage.getByTestId("user-profile-strip")).toContainText("+10 ESCROW");

    // Step 3: Complete peer-review quorum in the Armchair Swipe Queue (4 Tier-1 reviewers = 4 * 0.75 = 3.00 >= 2.50 & >= 3 confirmations for a 0-pt new submitter!)
    for (let i = 0; i < 4; i++) {
      const revCtx = await browser.newContext();
      const revPage = await revCtx.newPage();
      await revPage.goto("/en");
      await signInViaUi(revPage, `reviewer-${runNonce}-${i}@nyc.example`);
      await revPage.getByTestId("tab-review-btn").click();

      // Visually inspect each served card (passing opaque dark-frame canaries with 'reject_bad_photo' and clear cards with 'confirm')
      for (let step = 0; step < 8; step++) {
        const cardLoc = revPage.getByTestId("review-card");
        const emptyLoc = revPage.getByTestId("review-empty");
        await expect(cardLoc.or(emptyLoc)).toBeVisible();
        if (await emptyLoc.isVisible()) break;

        const cardText = (await cardLoc.textContent()) || "";
        const imgLoc = revPage.getByTestId("review-primary-img");
        await expect(imgLoc).toBeVisible();
        const isLowResBadPhoto = await imgLoc.evaluate(async (img: HTMLImageElement) => {
          if (!img.complete || img.naturalWidth === 0) {
            await new Promise((resolve) => {
              img.addEventListener("load", () => resolve(true), { once: true });
              img.addEventListener("error", () => resolve(false), { once: true });
            });
          }
          return img.naturalWidth > 0 && img.naturalWidth < 400;
        });

        // Wait >= 850ms AFTER image load completes so server & client <600ms bot fast-tap guards pass
        await revPage.waitForTimeout(850);
        if (isLowResBadPhoto) {
          await revPage.getByTestId("verdict-bad-photo-btn").click();
        } else {
          await revPage.getByTestId("verdict-confirm-btn").click();
        }
        await expect(revPage.getByTestId("vote-result-banner")).toBeVisible();

        if (cardText.includes("station:1:southbound") && !isLowResBadPhoto) {
          break;
        }
      }
      await revCtx.close();
    }

    // Verify verified ground truth now appears on the public CC BY 4.0 GeoJSON API!
    const geoRes = await fieldPage.request.get(`${API_BASE}/export/verified.geojson`);
    expect(geoRes.status()).toBe(200);
    expect(geoRes.headers()["x-data-license"]).toBe("CC-BY-4.0");
    const geojson = await geoRes.json();
    expect(geojson.type).toBe("FeatureCollection");

    const verifiedFeature = geojson.features.find(
      (f: { properties: { external_key: string } }) =>
        f.properties.external_key === "station:1:southbound"
    );
    expect(verifiedFeature).toBeTruthy();
    expect(verifiedFeature.properties.station_id).toBe(1);
    expect(verifiedFeature.properties.gtfs_stop_id).toBe("R01");
    expect(verifiedFeature.properties.license).toBe("CC-BY-4.0");
    expect(verifiedFeature.properties.verified_photo_url).toContain("/api/v1/media/verified/");

    const photoRes = await fieldPage.request.get(
      verifiedFeature.properties.verified_photo_url
    );
    expect(photoRes.status()).toBe(200);
    expect(photoRes.headers()["content-type"]).toBe("image/webp");

    await fieldContext.close();
  });

  test("3. App 02 Curb & ASP: Suite Switcher, Offline DOT Calendar Banner, 2-Shot Ticket Shield Quorum & Printable DOF Dossier", async ({
    browser
  }) => {
    const runNonce = Date.now();

    // Context 1: Driver on Clinton St (Brooklyn Heights — matches S-406941 pole)
    const driverCtx = await browser.newContext({
      permissions: ["camera", "geolocation"],
      geolocation: { latitude: 40.691054, longitude: -73.99391, accuracy: 6 }
    });
    const page = await driverCtx.newPage();

    // Navigate from Transit -> Curb & ASP via the Vignelli Suite Switcher
    await page.goto("/en");
    await page.getByTestId("suite-asp-link").click();
    await page.waitForURL("**/en/asp");

    // Verify bilingual toggle & 14-day ASP calendar popover work on /asp route
    await expect(page.getByTestId("asp-status-banner")).toBeVisible();
    await page.getByTestId("asp-status-banner").click();
    await expect(page.getByTestId("asp-calendar-popover")).toBeVisible();
    await page.getByTestId("asp-status-banner").click();

    await page.getByTestId("locale-es-btn").click();
    await page.waitForURL("**/es/asp");
    await expect(page.getByTestId("tab-map-btn")).toHaveText("Mapa de Campo");
    await page.getByTestId("locale-en-btn").click();
    await page.waitForURL("**/en/asp");

    // Sign in pseudonymously, check Tier 2 progression popover, and locate S-406941 sign pole on Clinton St
    await signInViaUi(page, `asp-driver-${runNonce}@nyc.example`);
    await page.getByTestId("user-profile-strip").click();
    await expect(page.getByTestId("tier-progress-popover")).toBeVisible();
    await page.getByTestId("user-profile-strip").click();

    const signCard = page.locator('[data-testid^="asset-card-sign:S-406941:"]').first();
    await expect(signCard).toBeVisible();
    await expect(page.getByTestId("asset-card-blockface:41021:E")).toBeVisible();

    // Go OFFLINE -> verify cached ASP banner & 2-shot Ticket Shield capture queue in IndexedDB
    await driverCtx.setOffline(true);
    await expect(page.getByTestId("network-status-pill")).toContainText("OFFLINE");
    await expect(page.getByTestId("asp-status-banner")).toBeVisible();

    await signCard.locator('[data-testid^="capture-btn-sign:S-406941:"]').click();
    await expect(page.getByTestId("camera-modal")).toBeVisible();

    // Ticket Shield requires BOTH Shot 1 (tight sign) & Shot 2 (wide pole + corner context)
    await expect(page.getByTestId("shutter-primary-btn")).toBeEnabled();
    await page.getByTestId("shutter-primary-btn").click();
    await expect(page.getByTestId("primary-webp-ready")).toBeVisible();
    await expect(page.getByTestId("submit-capture-btn")).toBeDisabled();

    // Pause so Chromium's synthetic fake-camera pattern rotates to a distinct Shot 2 frame (passes dHash anti-copy guard)
    await page.waitForTimeout(2300);
    await page.getByTestId("shutter-anchor-btn").click();
    await expect(page.getByTestId("anchor-webp-ready")).toBeVisible();
    await page.getByTestId("asp-sign-claim-missing_sign").click();
    await page.getByTestId("asp-sign-note-input").fill("Broom sign sheared off Clinton St pole");

    await expect(page.getByTestId("submit-capture-btn")).toBeEnabled();
    await page.getByTestId("submit-capture-btn").click();
    await expect(page.getByTestId("camera-modal")).toBeHidden();
    await expect(page.getByTestId("tab-outbox-btn")).toContainText("(1)");

    // Reconnect -> outbox auto-flushes both shots through YuNet face + YOLOv9 plate scrubber
    await driverCtx.setOffline(false);
    await expect(page.getByTestId("network-status-pill")).toContainText("ONLINE");
    await expect(page.getByTestId("tab-outbox-btn")).toContainText("(0)", { timeout: 15_000 });

    // Complete 4 Tier-1 peer reviews in Verify Queue filtered to 02 · Curb & ASP
    for (let i = 0; i < 4; i++) {
      const revCtx = await browser.newContext();
      const revPage = await revCtx.newPage();
      await revPage.goto("/en/asp");
      await signInViaUi(revPage, `asp-rev-${runNonce}-${i}@nyc.example`);
      await revPage.getByTestId("tab-review-btn").click();
      await revPage.getByTestId("review-filter-asp").click();

      for (let step = 0; step < 8; step++) {
        const cardLoc = revPage.getByTestId("review-card");
        const emptyLoc = revPage.getByTestId("review-empty");
        await expect(cardLoc.or(emptyLoc)).toBeVisible();
        if (await emptyLoc.isVisible()) break;

        const cardText = (await cardLoc.textContent()) || "";
        const imgLoc = revPage.getByTestId("review-primary-img");
        await expect(imgLoc).toBeVisible();
        const isLowResBadPhoto = await imgLoc.evaluate(async (img: HTMLImageElement) => {
          if (!img.complete || img.naturalWidth === 0) {
            await new Promise((resolve) => {
              img.addEventListener("load", () => resolve(true), { once: true });
              img.addEventListener("error", () => resolve(false), { once: true });
            });
          }
          return img.naturalWidth > 0 && img.naturalWidth < 400;
        });

        await revPage.waitForTimeout(850);
        if (isLowResBadPhoto) {
          await revPage.getByTestId("verdict-bad-photo-btn").click();
        } else {
          await revPage.getByTestId("verdict-confirm-btn").click();
        }
        await expect(revPage.getByTestId("vote-result-banner")).toBeVisible();
        if (cardText.includes("S-406941") && !isLowResBadPhoto) {
          break;
        }
      }
      await revCtx.close();
    }

    // Reload /en/asp -> Ticket Shield Dossier button is now unlocked on S-406941!
    await page.reload();
    const shieldBtn = page.locator('[data-testid^="ticket-shield-btn-sign:S-406941:"]').first();
    await expect(shieldBtn).toBeVisible({ timeout: 10_000 });
    await shieldBtn.click();

    await expect(page.getByTestId("ticket-shield-modal")).toBeVisible();
    await expect(page.getByTestId("ticket-shield-content")).toBeVisible();
    await expect(page.getByTestId("dossier-sha256")).toContainText(/[a-f0-9]{64}/);
    await expect(page.getByTestId("dossier-primary-img")).toBeVisible();
    await expect(page.getByTestId("dossier-anchor-img")).toBeVisible();

    // Confirm verified ASP sign discrepancy appears on CC BY 4.0 GeoJSON feed
    const geoRes = await page.request.get(`${API_BASE}/export/verified.geojson?module=asp`);
    expect(geoRes.status()).toBe(200);
    const geo = await geoRes.json();
    const poleFeat = geo.features.find(
      (f: { properties: { dot_order_number?: string } }) =>
        f.properties.dot_order_number === "S-406941"
    );
    expect(poleFeat).toBeTruthy();
    expect(poleFeat.properties.dot_sign_discrepancy).toBe(true);
    expect(poleFeat.properties.verified_anchor_photo_url).toContain("?shot=anchor");

    await driverCtx.close();
  });
});
