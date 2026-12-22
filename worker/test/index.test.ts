import { afterEach, describe, expect, it, vi } from "vitest";
import worker from "../src/index";

describe("study-studio-wake worker", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("exports a fetch handler", () => {
    expect(typeof worker.fetch).toBe("function");
  });

  it("redirects HTML navigations to WAKE_URL on 530", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response("Origin down", { status: 530 }));
    const req = new Request("https://study.example.com/", {
      method: "GET",
      headers: { Accept: "text/html,application/xhtml+xml" },
    });
    const resp = await worker.fetch(req, { WAKE_URL: "https://wake.example.com/" });
    expect(resp.status).toBe(302);
    expect(resp.headers.get("Location")).toBe("https://wake.example.com/");
  });

  it("does not redirect /healthz on 530", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response("Origin down", { status: 530 }));
    const req = new Request("https://study.example.com/healthz", {
      method: "GET",
      headers: { Accept: "text/html" },
    });
    const resp = await worker.fetch(req, { WAKE_URL: "https://wake.example.com/" });
    expect(resp.status).toBe(530);
  });
});
