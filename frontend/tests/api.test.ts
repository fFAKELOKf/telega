import { afterEach, beforeEach, expect, it, vi } from "vitest";

beforeEach(() => vi.resetModules());
afterEach(() => vi.unstubAllGlobals());

it("renews an expired local session and repeats the original request", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ ok: true }))
    .mockResolvedValueOnce(
      Response.json({ detail: "Обновите локальную сессию." }, { status: 401 }),
    )
    .mockResolvedValueOnce(Response.json({ ok: true }))
    .mockResolvedValueOnce(Response.json({ saved: true }));
  vi.stubGlobal("fetch", fetch);
  const { request } = await import("../src/api");

  await expect(
    request("/media/7/save", { method: "POST", body: { sample: 123 } }),
  ).resolves.toEqual({ saved: true });
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([
    "/api/local",
    "/api/media/7/save",
    "/api/local",
    "/api/media/7/save",
  ]);
  expect(fetch.mock.calls[3][1]).toBe(fetch.mock.calls[1][1]);
  expect(fetch.mock.calls[3][1]).toMatchObject({
    method: "POST",
    headers: { "X-TMB-Request": "1" },
    body: '{"sample":123}',
  });
});

it("displays the invalid fields in a 422 response", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(Response.json({ ok: true }))
      .mockResolvedValueOnce(
        Response.json(
          {
            detail: "Проверьте значения полей.",
            errors: [{ field: "body.cache_mb" }, { field: "body.limit" }],
          },
          { status: 422 },
        ),
      ),
  );
  const { request } = await import("../src/api");
  await expect(request("/settings")).rejects.toMatchObject({
    status: 422,
    message: "Проверьте значения полей. (cache_mb, limit)",
  });
});

it("omits empty filters and keeps zero, false, and Russian text", async () => {
  const { params } = await import("../src/api");
  const query = params({
    q: "Кадр 1",
    offset: 0,
    local: false,
    blank: "",
    unset: undefined,
    absent: null,
  });
  expect(Object.fromEntries(new URLSearchParams(query))).toEqual({
    q: "Кадр 1",
    offset: "0",
    local: "false",
  });
  expect(params({ blank: "" })).toBe("");
});
