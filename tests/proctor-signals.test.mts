import { test } from "node:test";
import assert from "node:assert/strict";
import { assessItems, Episode } from "../lib/proctor-signals.ts";

const box = (w: number, h: number) => ({ originX: 0, originY: 0, width: w, height: h, angle: 0 });
const detection = (name: string, score: number, w: number, h: number) =>
  ({ categories: [{ categoryName: name, score, index: 0, displayName: name }], keypoints: [], boundingBox: box(w, h) });

test("a small, moderately confident phone is detected", () => {
  // 30x40 px in a 512x384 frame is about 0.6% of the frame: a phone held up at arm's length.
  const items = assessItems([detection("cell phone", 0.5, 30, 40)], 512, 384);
  assert.equal(items.phone, true);
  assert.equal(items.phoneScore, 0.5);
});

test("tiny or weak phone detections are ignored", () => {
  assert.equal(assessItems([detection("cell phone", 0.3, 60, 60)], 512, 384).phone, false);
  assert.equal(assessItems([detection("cell phone", 0.9, 8, 8)], 512, 384).phone, false);
});

test("people are counted for the multiple-person check", () => {
  const items = assessItems([detection("person", 0.8, 200, 300), detection("person", 0.7, 120, 200)], 512, 384);
  assert.equal(items.people, 2);
});

test("phone is confirmed on the second of three 200 ms frames and reported once per episode", () => {
  const phone = new Episode({ confirm: 2, window: 3, clear: 8 });
  assert.equal(phone.observe(true, 0, 0.5), undefined);
  const confirmed = phone.observe(true, 200, 0.7);
  assert.deepEqual(confirmed, { since: 0, confidence: 0.7 });
  // Still in view for a while: no repeated reports.
  for (let t = 400; t < 10_000; t += 200) assert.equal(phone.observe(true, t), undefined);
  assert.equal(phone.active, true);
});

test("one missed frame does not stop confirmation", () => {
  const phone = new Episode({ confirm: 2, window: 3, clear: 8 });
  phone.observe(true, 0);
  phone.observe(false, 200);
  assert.ok(phone.observe(true, 400));
});

test("a phone shown again after it was put away is a new episode", () => {
  const phone = new Episode({ confirm: 2, window: 3, clear: 8 });
  phone.observe(true, 0);
  assert.ok(phone.observe(true, 200));
  for (let t = 400; t <= 400 + 8 * 200; t += 200) phone.observe(false, t);
  assert.equal(phone.active, false);
  phone.observe(true, 5000);
  assert.ok(phone.observe(true, 5200), "the second appearance must report again");
});

test("face absence is reported only after it lasts five seconds", () => {
  const missing = new Episode({ confirmMs: 5000, clear: 4 });
  for (let t = 0; t < 5000; t += 300) assert.equal(missing.observe(true, t), undefined);
  assert.deepEqual(missing.observe(true, 5100), { since: 0, confidence: undefined });
});
