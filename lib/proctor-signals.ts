import type { Detection } from "@mediapipe/tasks-vision";

export type FacePosition = "positioned" | "adjust" | "missing" | "multiple" | "turned";
export type SceneSignal = "face_missing" | "multiple_faces" | "head_turned" | "phone_visible" | "material_visible" | "identity_mismatch";
export type FaceBox = NonNullable<Detection["boundingBox"]>;

export function assessFaces(detections: Detection[], width: number): { position: FacePosition; boxes: FaceBox[] } {
  const faces = detections.flatMap((detection) => {
    const box = detection.boundingBox;
    return box && box.width >= width * 0.09 ? [{ box, points: detection.keypoints }] : [];
  });
  const boxes = faces.map(({ box }) => box);
  if (faces.length === 0) return { position: "missing", boxes };
  if (faces.length > 1) return { position: "multiple", boxes };

  const { box, points } = faces[0];
  const [rightEye, leftEye, nose] = points ?? [];
  if (rightEye && leftEye && nose) {
    const eyeDistance = Math.hypot(rightEye.x - leftEye.x, rightEye.y - leftEye.y);
    const midEyeX = (rightEye.x + leftEye.x) / 2;
    if (eyeDistance >= 0.035 && Math.abs(nose.x - midEyeX) / eyeDistance > 0.44) {
      return { position: "turned", boxes };
    }
  }
  const centered = box.width >= width * 0.13 && Math.abs((box.originX + box.width / 2) / width - 0.5) < 0.26;
  return { position: centered ? "positioned" : "adjust", boxes };
}

// A phone held at arm's length covers well under 1% of a 512 px frame, so it gets its own
// smaller size floor and a lower score. Multi-frame confirmation filters single-frame noise.
const PHONE_SCORE = 0.45;
const PHONE_AREA = 0.0025;
const ITEM_SCORE = 0.62;
const ITEM_AREA = 0.008;
const PERSON_SCORE = 0.5;
const PERSON_AREA = 0.02;

export function assessItems(detections: Detection[], width: number, height: number) {
  const frame = width * height;
  let phoneScore = 0;
  let rawPhoneScore = 0;
  let book = false;
  let people = 0;
  for (const detection of detections) {
    const box = detection.boundingBox;
    if (!box) continue;
    const area = box.width * box.height / frame;
    for (const category of detection.categories) {
      const name = category.categoryName.toLowerCase();
      if (name === "cell phone") rawPhoneScore = Math.max(rawPhoneScore, category.score);
      if (name === "cell phone" && category.score >= PHONE_SCORE && area >= PHONE_AREA) {
        phoneScore = Math.max(phoneScore, category.score);
      } else if (name === "book" && category.score >= ITEM_SCORE && area >= ITEM_AREA) {
        book = true;
      } else if (name === "person" && category.score >= PERSON_SCORE && area >= PERSON_AREA) {
        people++;
      }
    }
  }
  return { phone: phoneScore > 0, phoneScore, rawPhoneScore, book, people };
}

type EpisodeOptions = {
  /** Hits needed within the last `window` observations. */
  confirm?: number;
  window?: number;
  /** Alternatively, the condition must hold this long (misses shorter than `clear` are tolerated). */
  confirmMs?: number;
  /** Consecutive misses that end the episode and re-arm reporting. */
  clear: number;
};

/**
 * Turns a noisy per-frame condition into discrete episodes. `observe` returns a value exactly
 * once per episode, when the condition is confirmed; it returns nothing while the same episode
 * continues, and re-arms only after `clear` consecutive misses.
 */
export class Episode {
  private recent: boolean[] = [];
  private misses = 0;
  private since: number | null = null;
  private best = 0;
  private reported = false;
  active = false;
  private options: EpisodeOptions;

  constructor(options: EpisodeOptions) {
    this.options = options;
  }

  reset() {
    this.recent = [];
    this.misses = 0;
    this.since = null;
    this.best = 0;
    this.reported = false;
    this.active = false;
  }

  observe(hit: boolean, now: number, score = 0): { since: number; confidence?: number } | undefined {
    const { confirm, window, confirmMs, clear } = this.options;
    if (window) {
      this.recent.push(hit);
      if (this.recent.length > window) this.recent.shift();
    }
    if (hit) {
      this.misses = 0;
      if (this.since === null) this.since = now;
      this.best = Math.max(this.best, score);
    } else if (++this.misses >= clear) {
      this.recent = [];
      this.since = null;
      this.best = 0;
      this.reported = false;
      this.active = false;
      return;
    }
    if (this.since === null) return;
    const confirmed = confirmMs !== undefined
      ? now - this.since >= confirmMs
      : this.recent.filter(Boolean).length >= (confirm ?? 1);
    if (!confirmed) return;
    this.active = true;
    if (this.reported) return;
    this.reported = true;
    return { since: this.since, confidence: this.best || undefined };
  }
}

export function hasReadablePrint(text: string, confidence: number) {
  const words = text.match(/[A-Za-z]{3,}/g) ?? [];
  return confidence >= 75 && words.length >= 3 && words.reduce((total, word) => total + word.length, 0) >= 14;
}

export function isDeveloperToolsShortcut(event: Pick<KeyboardEvent, "key" | "code" | "metaKey" | "ctrlKey" | "altKey" | "shiftKey">) {
  if (event.key === "F12") return true;
  const inspectorKey = ["KeyI", "KeyJ", "KeyC", "KeyK"].includes(event.code);
  return inspectorKey && ((event.ctrlKey && event.shiftKey && !event.altKey) || (event.metaKey && event.altKey));
}
