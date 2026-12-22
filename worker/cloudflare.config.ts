import { defineConfig, triggers } from "cf/config";
import * as entrypoint from "./src/index.ts" with { type: "cf-worker" };

export default defineConfig({
  accountId: "2a405822800573479632954ece3bd321",
  worker: {
    name: "study-studio-wake",
    entrypoint,
    compatibilityDate: "2026-12-21",
    workersDev: false,
    observability: {
      enabled: true,
      logs: { enabled: true },
      traces: { enabled: true },
    },
    triggers: [
      triggers.fetch({
        pattern: "study.cwright.esq/*",
        zone: "cwright.esq",
      }),
    ],
  },
});
