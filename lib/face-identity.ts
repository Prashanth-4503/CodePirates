/**
 * Face identity checks that run entirely in the candidate's browser.
 *
 * Face images are reduced to 128-number embeddings; two photos of the same person are a short
 * Euclidean distance apart. Only the distance and a pass/review outcome leave the browser.
 * The thresholds follow the model's published operating point (0.6 = same person) with a
 * stricter value for automatic acceptance so that borderline matches go to a human reviewer.
 */
type FaceApi = typeof import("@vladmandic/face-api");
type Input = HTMLCanvasElement | HTMLVideoElement;

const MODELS = "/proctor/faces";
/** At or below: accepted automatically. */
export const MATCH_DISTANCE = 0.5;
/** Above: a different person. Between the two values a reviewer decides. */
export const MISMATCH_DISTANCE = 0.6;

let loading: Promise<FaceApi> | null = null;

export function loadFaceApi(): Promise<FaceApi> {
  loading ??= (async () => {
    const faceapi = await import("@vladmandic/face-api");
    // face-api re-exports TensorFlow.js with partial typings.
    const tf = faceapi.tf as unknown as { setBackend(name: string): Promise<boolean>; ready(): Promise<void> };
    const gpu = await tf.setBackend("webgl").catch(() => false);
    if (!gpu) await tf.setBackend("cpu");
    await tf.ready();
    await Promise.all([
      faceapi.nets.tinyFaceDetector.loadFromUri(MODELS),
      faceapi.nets.faceLandmark68TinyNet.loadFromUri(MODELS),
      faceapi.nets.faceRecognitionNet.loadFromUri(MODELS),
    ]);
    return faceapi;
  })().catch((error) => {
    loading = null;
    throw error;
  });
  return loading;
}

let detailedLoading: Promise<void> | null = null;

/** The ID photo face is small, so it uses the slower but more sensitive SSD detector. */
async function loadDetailedDetector(faceapi: FaceApi) {
  detailedLoading ??= faceapi.nets.ssdMobilenetv1.loadFromUri(MODELS).catch((error) => {
    detailedLoading = null;
    throw error;
  });
  await detailedLoading;
}

export type FaceBoxArea = { x: number; y: number; width: number; height: number };
export type DetectedFace = { descriptor: Float32Array; yaw: number; box: FaceBoxArea };
export type FaceReading = { count: number; descriptor?: Float32Array; yaw?: number; box?: FaceBoxArea };

/** Detects every face with its embedding. */
export async function readFaces(input: Input, { detailed = false } = {}): Promise<DetectedFace[]> {
  const faceapi = await loadFaceApi();
  let options: InstanceType<FaceApi["TinyFaceDetectorOptions"]> | InstanceType<FaceApi["SsdMobilenetv1Options"]>;
  if (detailed) {
    await loadDetailedDetector(faceapi);
    options = new faceapi.SsdMobilenetv1Options({ minConfidence: 0.4, maxResults: 4 });
  } else {
    options = new faceapi.TinyFaceDetectorOptions({ inputSize: 320, scoreThreshold: 0.5 });
  }
  const results = await faceapi.detectAllFaces(input, options).withFaceLandmarks(true).withFaceDescriptors();
  return results.map((face) => ({
    descriptor: face.descriptor,
    yaw: yawOf(face.landmarks.positions),
    box: face.detection.box,
  }));
}

/** Returns the embedding only when exactly one face is present. */
export async function readFace(input: Input, options: { detailed?: boolean } = {}): Promise<FaceReading> {
  const faces = await readFaces(input, options);
  return faces.length === 1 ? { count: 1, ...faces[0] } : { count: faces.length };
}

/**
 * Picks the ID card's portrait. When the candidate holds the card up to the camera their own
 * face is also in view and is always the larger one, so the live face can never stand in for
 * the ID photo.
 */
export function idPortrait(faces: DetectedFace[]) {
  if (!faces.length) return undefined;
  return faces.reduce((small, face) => face.box.width * face.box.height < small.box.width * small.box.height ? face : small);
}

/** Signed head turn estimate: negative when the nose is left of the eye midline, positive right. */
function yawOf(points: { x: number; y: number }[]) {
  // 68-point layout: 36-41 right eye, 42-47 left eye, 30 nose tip.
  const mean = (from: number, to: number) => {
    let x = 0;
    for (let i = from; i <= to; i++) x += points[i].x;
    return x / (to - from + 1);
  };
  const right = mean(36, 41);
  const left = mean(42, 47);
  const span = Math.abs(left - right) || 1;
  return (points[30].x - (left + right) / 2) / span;
}

export function faceDistance(a: ArrayLike<number>, b: ArrayLike<number>) {
  let sum = 0;
  for (let i = 0; i < a.length; i++) sum += (a[i] - b[i]) ** 2;
  return Math.sqrt(sum);
}

export type Liveness = { passed: boolean; steps: string[] };

/**
 * A short active liveness challenge: the candidate turns their head one way and then the other.
 * A printed photo or a still image on a phone cannot follow the instructions.
 */
export async function livenessChallenge(video: HTMLVideoElement, prompt: (instruction: string) => void,
                                        signal?: AbortSignal): Promise<Liveness> {
  const order: ("left" | "right")[] = Math.random() < 0.5 ? ["left", "right"] : ["right", "left"];
  const steps: string[] = [];
  let reference: Float32Array | undefined;
  for (const direction of order) {
    prompt(`Slowly turn your head to your ${direction}, then back to the screen.`);
    const deadline = Date.now() + 7000;
    let done = false;
    while (Date.now() < deadline && !signal?.aborted) {
      const face = await readFace(video);
      if (face.count === 1 && face.descriptor) {
        // The same person must stay in view through the whole challenge.
        if (!reference) reference = face.descriptor;
        else if (faceDistance(reference, face.descriptor) > MISMATCH_DISTANCE) {
          return { passed: false, steps: [...steps, "person changed during the check"] };
        }
        // The camera image is mirrored relative to the candidate.
        const turned = direction === "left" ? (face.yaw ?? 0) > 0.28 : (face.yaw ?? 0) < -0.28;
        if (turned) { done = true; break; }
      }
      await new Promise((resolve) => setTimeout(resolve, 120));
    }
    if (!done) return { passed: false, steps: [...steps, `no ${direction} turn`] };
    steps.push(direction);
  }
  prompt("");
  return { passed: true, steps };
}

/** Name tokens printed on an ID compared with the registered name. */
export function nameMatches(registered: string, printed: string) {
  const words = (text: string) => text.toLowerCase().normalize("NFKD").replace(/[^a-z\s]/g, " ")
    .split(/\s+/).filter((word) => word.length >= 2);
  const expected = words(registered);
  if (!expected.length) return false;
  const seen = new Set(words(printed));
  const found = expected.filter((word) => seen.has(word)).length;
  return found >= Math.min(2, expected.length);
}

/** Government IDs carry several printed words (name, document type, dates); a face alone has none. */
export function idHasText(printed: string) {
  const words = printed.match(/[A-Za-z]{3,}/g) ?? [];
  return words.length >= 3;
}
