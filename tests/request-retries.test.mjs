import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../components/types.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
});
const { requestWhenReady, RequestError } = await import(
  "data:text/javascript;base64," + Buffer.from(outputText).toString("base64")
);

function busy(starting = false, status = 503) {
  const headers = { "Retry-After": "4" };
  if (starting) headers["X-ProofLoop-Starting"] = "1";
  return Response.json({ detail: "Busy" }, { status, headers });
}

for (const starting of [true, false]) {
  test(`abort cancels a pending ${starting ? "startup" : "capacity"} timer`, async (t) => {
    const controller = new AbortController();
    const scheduled = Promise.withResolvers();
    const fetch = t.mock.method(globalThis, "fetch", async () => busy(starting));
    t.mock.method(globalThis, "setTimeout", () => {
      scheduled.resolve();
      return 123;
    });
    const clear = t.mock.method(globalThis, "clearTimeout", () => {});
    const result = requestWhenReady("/sessions/abc", { signal: controller.signal });
    await scheduled.promise;
    controller.abort();
    await assert.rejects(result, { name: "AbortError" });
    assert.deepEqual(clear.mock.calls[0].arguments, [123]);
    assert.equal(fetch.mock.callCount(), 1);
  });
}

for (const [path, options, starting] of [
  ["/sessions", { method: "POST" }, true],
  ["/sessions/abc", {}, false],
  ["/sessions/abc/prompt", { method: "POST", data: { request_id: "abc" } }, false],
  ["/sessions/abc/run", { method: "POST", data: { request_id: "abc", revision_id: "revision", stage: "build" } }, false],
  ["/sessions/abc/submit?final=true", { method: "POST", data: { request_id: "abc" } }, false],
]) {
  test(`honors Retry-After with jitter for ${path}`, async (t) => {
    t.mock.method(Math, "random", () => 0.5);
    const fetch = t.mock.method(globalThis, "fetch", async () => Response.json("ok"));
    fetch.mock.mockImplementationOnce(async () => busy(starting));
    const timer = t.mock.method(globalThis, "setTimeout", (callback) => queueMicrotask(callback));
    assert.equal(await requestWhenReady(path, options), "ok");
    assert.equal(timer.mock.calls[0].arguments[1], 4500);
    assert.equal(fetch.mock.callCount(), 2);
    assert.equal(fetch.mock.calls[0].arguments[1].body, fetch.mock.calls[1].arguments[1].body);
  });
}

test("leaves rate limits and ambiguous writes to the caller", async (t) => {
  for (const [path, options, status] of [
    ["/sessions", { method: "POST", data: { request_id: "abc" } }, 503],
    ["/sessions/abc/submit", { method: "POST" }, 503],
    ["/sessions/abc", {}, 429],
  ]) {
    const fetch = t.mock.method(globalThis, "fetch", async () => busy(false, status));
    await assert.rejects(requestWhenReady(path, options),
      (error) => error instanceof RequestError && error.status === status && error.retryAfter === 4);
    assert.equal(fetch.mock.callCount(), 1);
    fetch.mock.restore();
  }
});

test("short AI cooldown retries reuse the original ID and stop after three waits", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => busy(false, 429));
  const wait = t.mock.method(globalThis, "setTimeout", (callback) => queueMicrotask(callback));
  const options = {method: "POST", data: {request_id: "original"}};
  await assert.rejects(requestWhenReady("/sessions/abc/prompt", options), {status: 429});
  assert.equal(wait.mock.callCount(), 3);
  assert.equal(fetch.mock.callCount(), 4);
  assert.ok(fetch.mock.calls.every(c => JSON.parse(c.arguments[1].body).request_id === "original"));
  await assert.rejects(requestWhenReady("/sessions/abc/prompt", {...options, retryUntil: performance.now() + 1000}), {status: 429});
  assert.equal(wait.mock.callCount(), 3);
});
