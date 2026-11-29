import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../lib/api";

afterEach(() => vi.unstubAllGlobals());

describe("api client", () => {
  it("sends the bearer token and tenant selector", async () => {
    const fetchMock = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await api("/tenant", { token: "t", tenantId: "abc" });
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(init.headers).toEqual({ Authorization: "Bearer t", "X-Tenant-Id": "abc" });
  });

  it("surfaces problem+json detail", async () => {
    vi.stubGlobal("fetch", async () => new Response('{"detail":"nope"}', { status: 403 }));
    await expect(api("/members")).rejects.toMatchObject({ status: 403, message: "nope" });
  });

  it("reports an unreachable API", async () => {
    vi.stubGlobal("fetch", async () => {
      throw new TypeError("failed");
    });
    await expect(api("/me")).rejects.toMatchObject({ status: 0 });
  });

  it("handles 204", async () => {
    vi.stubGlobal("fetch", async () => new Response(null, { status: 204 }));
    await expect(api("/members/1", { method: "DELETE" })).resolves.toBeUndefined();
  });
});
