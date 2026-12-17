import { defineConfig, devices } from "@playwright/test";
import path from "path";

const repoRoot = path.resolve(__dirname, "..");
const isWin = process.platform === "win32";
const defaultPyExe = isWin
  ? path.join(repoRoot, "backend", ".venv", "Scripts", "python.exe")
  : path.join(repoRoot, "backend", ".venv", "bin", "python");
const pyExe = process.env.PLAYWRIGHT_PYTHON || defaultPyExe;
const npmCmd = isWin ? "npm.cmd" : "npm";

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  fullyParallel: false,
  workers: 1,
  reporter: "list",
  use: {
    baseURL: "http://localhost:3000",
    trace: "retain-on-failure",
    permissions: ["camera", "geolocation"],
    geolocation: { latitude: 40.775036, longitude: -73.912034, accuracy: 8 },
    launchOptions: {
      args: [
        "--use-fake-ui-for-media-stream",
        "--use-fake-device-for-media-stream"
      ]
    }
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] }
    }
  ],
  webServer: [
    {
      command: `"${pyExe}" -m uvicorn app.main:app --host 0.0.0.0 --port 8000`,
      cwd: path.join(repoRoot, "backend"),
      url: "http://localhost:8000/healthz",
      reuseExistingServer: false,
      timeout: 30_000,
      env: {
        ENV: "development",
        ALLOW_DEV_MAGIC_TOKEN: "true",
        DATABASE_URL: "postgresql://streetlight:streetlight@127.0.0.1:5432/streetlight",
        MTA_OUTAGE_FEED_URL: "fixture",
        SWEEP_NYC_FEED_URL: "fixture",
        S3_ENDPOINT_URL: "http://127.0.0.1:9000",
        S3_PRESIGN_PUBLIC_ENDPOINT: "http://127.0.0.1:9000",
        S3_PUBLIC_URL: "http://localhost:8000/api/v1/media/verified"
      }
    },
    {
      command: `${npmCmd} run start`,
      cwd: __dirname,
      url: "http://localhost:3000/en",
      reuseExistingServer: false,
      timeout: 30_000,
      env: {
        NEXT_PUBLIC_API_BASE_URL: "http://localhost:8000/api/v1"
      }
    }
  ]
});
