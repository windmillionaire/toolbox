// Cloudflare Worker routes on configured app hostnames (e.g. study.example.com/*, app2.example.com/*)
// Passes traffic through when the origin tunnel is online; redirects HTML GETs on 530 to WAKE_URL?next=<appKey>.
export interface WorkerEnv {
	WAKE_URL?: string;
	APP_ROUTES?: string;
}

function parseAppRoutes(raw: string | undefined): Record<string, string> {
	if (!raw) {
		return {};
	}
	try {
		const parsed: unknown = JSON.parse(raw);
		if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
			return {};
		}
		const normalized: Record<string, string> = {};
		for (const [host, key] of Object.entries(parsed)) {
			if (typeof key === "string" && host.trim() && key.trim()) {
				normalized[host.trim().toLowerCase()] = key.trim().toLowerCase();
			}
		}
		return normalized;
	} catch {
		return {};
	}
}

export default {
	async fetch(request: Request, env: WorkerEnv): Promise<Response> {
		const url = new URL(request.url);
		const resp = await fetch(request);
		if (resp.status === 530 && url.pathname !== "/healthz") {
			const accept = request.headers.get("Accept") || "";
			const wakeUrl = (env.WAKE_URL || "").trim();
			if (wakeUrl && request.method === "GET" && accept.includes("text/html")) {
				const routes = parseAppRoutes(env.APP_ROUTES);
				const appKey = routes[url.hostname.toLowerCase()];
				const target = new URL(wakeUrl);
				if (appKey) {
					target.searchParams.set("next", appKey);
				}
				console.log(
					JSON.stringify({
						event: "redirect_to_wake",
						host: url.hostname,
						app_key: appKey || null,
						path: url.pathname,
						status: 530,
					}),
				);
				return Response.redirect(target.toString(), 302);
			}
		}
		return resp;
	},
} satisfies ExportedHandler<WorkerEnv>;
