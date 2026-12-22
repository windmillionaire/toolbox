import { bindings, defineConfig, triggers } from "cf/config";
import * as entrypoint from "./src/index.ts" with { type: "cf-worker" };

// Set these environment variables before running `npm run deploy` / `cf deploy`:
//   CLOUDFLARE_ACCOUNT_ID=...      (optional if configured in `cf` CLI)
//   STUDY_DOMAIN=study.example.com
//   CLOUDFLARE_ZONE=example.com
//   WAKE_URL=https://wake.example.com/
const nodeEnv =
  (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env ?? {};
const accountId = nodeEnv.CLOUDFLARE_ACCOUNT_ID?.trim();
const studyDomain = (nodeEnv.STUDY_DOMAIN || "study.example.com").trim();
const zone = (nodeEnv.CLOUDFLARE_ZONE || "example.com").trim();
const wakeUrl = (nodeEnv.WAKE_URL || "https://wake.example.com/").trim();
const workerName = (nodeEnv.WORKER_NAME || "study-studio-wake").trim();

export default defineConfig({
  ...(accountId ? { accountId } : {}),
  worker: {
    name: workerName,
    entrypoint,
    compatibilityDate: "2026-12-21",
    workersDev: false,
    env: {
      WAKE_URL: bindings.text(wakeUrl),
    },
    observability: {
      enabled: true,
      logs: { enabled: true },
      traces: { enabled: true },
    },
    triggers: [
      triggers.fetch({
        pattern: `${studyDomain}/*`,
        zone,
      }),
    ],
  },
});
