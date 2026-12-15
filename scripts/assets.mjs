import { createHash } from "node:crypto";
import { cp, mkdir, readFile, writeFile } from "node:fs/promises";
import { setTimeout as delay } from "node:timers/promises";

await mkdir("public/monaco", { recursive: true });
await cp("node_modules/monaco-editor/min/vs", "public/monaco/vs", {
  recursive: true,
});

const proctorAssets = "public/proctor";
const models = [
  {
    file: "face.tflite",
    path: "face_detector/blaze_face_short_range/float16/1/blaze_face_short_range.tflite",
    sha256: "b4578f35940bf5a1a655214a1cce5cab13eba73c1297cd78e1a04c2380b0152f",
  },
  {
    file: "items.tflite",
    path: "object_detector/efficientdet_lite2/int8/1/efficientdet_lite2.tflite",
    sha256: "b3f50554cb0ea559e90328845f7d9ba4d13c8bff372914d24e06bc8bb72fa896",
  },
];

// Face identity models ship inside the MIT-licensed @vladmandic/face-api package.
const faceModels = ["tiny_face_detector_model", "face_landmark_68_tiny_model", "face_recognition_model", "ssd_mobilenetv1_model"]
  .flatMap((name) => [name + ".bin", name + "-weights_manifest.json"]);

await Promise.all(["models", "vision", "ocr", "faces"].map((directory) =>
  mkdir(proctorAssets + "/" + directory, { recursive: true }),
));

await Promise.all([
  cp("node_modules/@mediapipe/tasks-vision/wasm", proctorAssets + "/vision", { recursive: true }),
  cp("node_modules/tesseract.js/dist/worker.min.js", proctorAssets + "/ocr/worker.min.js"),
  cp("node_modules/tesseract.js/dist/worker.min.js.LICENSE.txt", proctorAssets + "/ocr/worker.min.js.LICENSE.txt"),
  cp("node_modules/tesseract.js-core/LICENSE", proctorAssets + "/ocr/LICENSE"),
  cp("node_modules/@vladmandic/face-api/LICENSE", proctorAssets + "/faces/LICENSE"),
  ...faceModels.map((file) => cp("node_modules/@vladmandic/face-api/model/" + file, proctorAssets + "/faces/" + file)),
  cp("node_modules/@tesseract.js-data/eng/4.0.0_best_int/eng.traineddata.gz", proctorAssets + "/ocr/eng.traineddata.gz"),
  ...["lstm", "simd-lstm", "relaxedsimd-lstm"].map((variant) => {
    const name = "tesseract-core-" + variant + ".wasm.js";
    return cp("node_modules/tesseract.js-core/" + name, proctorAssets + "/ocr/" + name);
  }),
  ...models.map(async (model) => {
    const target = proctorAssets + "/models/" + model.file;
    const checksum = (bytes) => createHash("sha256").update(bytes).digest("hex");
    const existing = await readFile(target).catch((error) => {
      if (error.code !== "ENOENT") throw error;
      return null;
    });
    if (existing && checksum(existing) === model.sha256) return;
    // A transient network or storage error must not fail the whole deployment build.
    for (let attempt = 1; ; attempt++) {
      try {
        const response = await fetch("https://storage.googleapis.com/mediapipe-models/" + model.path, {
          signal: AbortSignal.timeout(25_000),
        });
        if (!response.ok) throw new Error("Could not download " + model.file + " (" + response.status + ")");
        const contents = Buffer.from(await response.arrayBuffer());
        if (checksum(contents) !== model.sha256) throw new Error("Checksum mismatch for " + model.file);
        await writeFile(target, contents);
        return;
      } catch (error) {
        if (attempt === 3) throw error;
        console.warn("Retrying " + model.file + ": " + (error instanceof Error ? error.message : error));
        await delay(2000 * attempt);
      }
    }
  }),
]);
