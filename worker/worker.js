// Cloudflare Worker route on study.cwright.esq/*
// Passes traffic through when devbox tunnel is online; redirects HTML navigations to wake.cwright.esq on 530.
export default {
  async fetch(request) {
    const url = new URL(request.url);
    const resp = await fetch(request);
    if (resp.status === 530 && url.pathname !== "/healthz") {
      const accept = request.headers.get("Accept") || "";
      if (request.method === "GET" && accept.includes("text/html")) {
        return Response.redirect("https://wake.cwright.esq/", 302);
      }
    }
    return resp;
  },
};
