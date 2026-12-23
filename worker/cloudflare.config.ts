import { bindings, defineConfig, triggers } from "cf/config";
import * as entrypoint from "./src/index.ts" with { type: "cf-worker" };

// Set these environment variables before running `npm run deploy` / `cf deploy`:
//   CLOUDFLARE_ACCOUNT_ID=...      (optional if configured in `cf` CLI)
//   CLOUDFLARE_ZONE=example.com
//   WAKE_URL=https://wake.example.com/
//   APP_ROUTES='{"study.example.com":"study","app2.example.com":"app2"}'
//   WORKER_NAME=wake-hub-router    (optional)
declare const process: { readonly env?: Readonly<Record<string, string | undefined>> } | undefined;

function readEnv(name: string): string | undefined {
	return process?.env?.[name];
}

function loadAppRoutes(raw: string | undefined): Record<string, string> {
	const fallback: Record<string, string> = { "study.example.com": "study" };
	if (!raw || !raw.trim()) {
		return fallback;
	}
	const parsed: unknown = JSON.parse(raw);
	if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
		throw new Error("APP_ROUTES must be a JSON object mapping hostnames to app keys.");
	}
	const out: Record<string, string> = {};
	for (const [host, key] of Object.entries(parsed)) {
		if (typeof key !== "string" || !host.trim() || !key.trim()) {
			throw new Error(`Invalid APP_ROUTES entry: ${host}`);
		}
		out[host.trim().toLowerCase()] = key.trim().toLowerCase();
	}
	if (Object.keys(out).length === 0) {
		throw new Error("APP_ROUTES must contain at least one hostname -> app key mapping.");
	}
	return out;
}

const accountId = readEnv("CLOUDFLARE_ACCOUNT_ID")?.trim();
const zone = (readEnv("CLOUDFLARE_ZONE") || "example.com").trim();
const wakeUrl = (readEnv("WAKE_URL") || "https://wake.example.com/").trim();
const workerName = (readEnv("WORKER_NAME") || "wake-hub-router").trim();
const appRoutes = loadAppRoutes(readEnv("APP_ROUTES"));

export default defineConfig({
	...(accountId ? { accountId } : null),
	worker: {
		name: workerName,
		entrypoint,
		compatibilityDate: "2026-12-21",
		workersDev: false,
		env: {
			WAKE_URL: bindings.text(wakeUrl),
			APP_ROUTES: bindings.text(JSON.stringify(appRoutes)),
		},
		observability: {
			enabled: true,
			logs: { enabled: true },
			traces: { enabled: true },
		},
		triggers: Object.keys(appRoutes).map((hostname) =>
			triggers.fetch({
				pattern: `${hostname}/*`,
				zone,
			}),
		),
	},
});
