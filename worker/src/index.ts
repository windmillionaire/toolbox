// Cloudflare Worker route on <STUDY_DOMAIN>/*
// Passes traffic through when the origin tunnel is online; redirects HTML navigations to WAKE_URL on 530.
interface WorkerEnv {
  WAKE_URL?: string;
}

export default {
  async fetch(request: Request, env: WorkerEnv): Promise<Response> {
    const url = new URL(request.url);
    const resp = await fetch(request);
    if (resp.status === 530 && url.pathname !== "/healthz") {
      const accept = request.headers.get("Accept") || "";
      const wakeUrl = (env.WAKE_URL || "").trim();
      if (wakeUrl && request.method === "GET" && accept.includes("text/html")) {
        console.log(JSON.stringify({ event: "redirect_to_wake", path: url.pathname, status: 530 }));
        return Response.redirect(wakeUrl, 302);
      }
    }
    return resp;
  },
} satisfies ExportedHandler<WorkerEnv>;
