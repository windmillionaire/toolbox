import { describe, expect, it } from "vitest";
import worker from "../src/index";

describe("study-studio-wake worker", () => {
  it("exports a fetch handler", () => {
    expect(typeof worker.fetch).toBe("function");
  });
});
