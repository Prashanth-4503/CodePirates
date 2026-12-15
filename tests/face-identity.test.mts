import { test } from "node:test";
import assert from "node:assert/strict";
import { faceDistance, idHasText, idPortrait, nameMatches } from "../lib/face-identity.ts";

const face = (width: number) => ({ descriptor: new Float32Array(128), yaw: 0, box: { x: 0, y: 0, width, height: width } });

test("a selfie without a card is not accepted as an ID", () => {
  assert.equal(idHasText(""), false);
  assert.equal(idHasText("  | ) ~ "), false);
  assert.equal(idHasText("GOVERNMENT OF INDIA  Name ANA LEARNER  DOB 01/01/2000"), true);
});

test("the ID portrait is the smaller face when the candidate is also in view", () => {
  const live = face(220);
  const card = face(60);
  assert.equal(idPortrait([live, card]), card);
  assert.equal(idPortrait([]), undefined);
});

test("names match on at least two words, ignoring case and punctuation", () => {
  assert.equal(nameMatches("Ana Maria Learner", "ANA LEARNER\nDOB 01-01-2000"), true);
  assert.equal(nameMatches("Ana Learner", "ANA SMITH"), false);
  assert.equal(nameMatches("Prashanth", "Name: PRASHANTH"), true);
});

test("face distance is Euclidean", () => {
  assert.equal(faceDistance([0, 3], [4, 0]), 5);
});
