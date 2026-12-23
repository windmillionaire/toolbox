import { afterEach, describe, expect, it, vi } from "vitest";
import worker from "../src/index";

describe("wake-hub router worker", () => {
	afterEach(() => {
		vi.restoreAllMocks();
	});

	it("exports a fetch handler", () => {
		expect(typeof worker.fetch).toBe("function");
	});

	it("redirects HTML navigations on 530 with ?next=<appKey>", async () => {
		vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
			new Response("Origin down", { status: 530 }),
		);
		const req = new Request("https://app2.example.com/dashboard", {
			method: "GET",
			headers: { Accept: "text/html,application/xhtml+xml" },
		});
		const resp = await worker.fetch(req, {
			WAKE_URL: "https://wake.example.com/",
			APP_ROUTES: JSON.stringify({
				"study.example.com": "study",
				"app2.example.com": "app2",
			}),
		});
		expect(resp.status).toBe(302);
		expect(resp.headers.get("Location")).toBe("https://wake.example.com/?next=app2");
	});

	it("redirects to WAKE_URL without ?next when hostname is unmapped", async () => {
		vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
			new Response("Origin down", { status: 530 }),
		);
		const req = new Request("https://other.example.com/", {
			method: "GET",
			headers: { Accept: "text/html" },
		});
		const resp = await worker.fetch(req, {
			WAKE_URL: "https://wake.example.com/",
			APP_ROUTES: JSON.stringify({ "study.example.com": "study" }),
		});
		expect(resp.status).toBe(302);
		expect(resp.headers.get("Location")).toBe("https://wake.example.com/");
	});

	it("does not redirect /healthz on 530", async () => {
		vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
			new Response("Origin down", { status: 530 }),
		);
		const req = new Request("https://study.example.com/healthz", {
			method: "GET",
			headers: { Accept: "text/html" },
		});
		const resp = await worker.fetch(req, {
			WAKE_URL: "https://wake.example.com/",
			APP_ROUTES: JSON.stringify({ "study.example.com": "study" }),
		});
		expect(resp.status).toBe(530);
	});

	it("does not redirect JSON API requests on 530", async () => {
		vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
			new Response("Origin down", { status: 530 }),
		);
		const req = new Request("https://study.example.com/api/topics", {
			method: "GET",
			headers: { Accept: "application/json" },
		});
		const resp = await worker.fetch(req, {
			WAKE_URL: "https://wake.example.com/",
			APP_ROUTES: JSON.stringify({ "study.example.com": "study" }),
		});
		expect(resp.status).toBe(530);
	});

	it("passes through 200 responses untouched", async () => {
		vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response("ok", { status: 200 }));
		const req = new Request("https://study.example.com/", {
			method: "GET",
			headers: { Accept: "text/html" },
		});
		const resp = await worker.fetch(req, {
			WAKE_URL: "https://wake.example.com/",
			APP_ROUTES: JSON.stringify({ "study.example.com": "study" }),
		});
		expect(resp.status).toBe(200);
		expect(await resp.text()).toBe("ok");
	});
});
