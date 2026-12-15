import type { Detection } from "@mediapipe/tasks-vision";
import { hasReadablePrint } from "./proctor-signals";

export function roomWarnings(detections: Detection[], text: string, confidence: number, desk: boolean) {
  const objects = detections.flatMap(d => d.categories.filter(c => c.score >= .62).map(c => c.categoryName));
  const issues: string[] = [];
  if (objects.includes("person")) issues.push("Step out of the photo and make sure nobody else is visible.");
  if (objects.includes("cell phone")) issues.push("Put phones out of sight.");
  if (objects.includes("book")) issues.push("Remove books and notes.");
  const dates = text.match(/\b(?:[1-9]|[12]\d|3[01])\b/g) ?? [];
  if (confidence >= 55 && new Set(dates).size >= 6) issues.push("Cover any visible calendars.");
  else if (hasReadablePrint(text, confidence)) issues.push("Cover readable notes or signs.");
  const loose = objects.filter(name => !["chair","dining table","couch","bed","laptop","mouse","keyboard","tv"].includes(name));
  if (loose.length >= (desk ? 3 : 6)) issues.push("Clear loose items from the " + (desk ? "desk." : "room."));
  return issues;
}

export async function photoCanvas(input: File | HTMLVideoElement) {
  if (input instanceof File && (input.size > 10_000_000 || !/^image\/(jpeg|png|webp)$/.test(input.type)))
    throw new Error("Choose a JPEG, PNG or WebP under 10 MB.");
  const source = input instanceof File ? await createImageBitmap(input) : input;
  const canvas = document.createElement("canvas");
  try {
    const [w,h] = source instanceof HTMLVideoElement ? [source.videoWidth, source.videoHeight] : [source.width, source.height];
    const scale = Math.min(1, 900 / Math.max(w,h));
    canvas.width = Math.round(w * scale);
    canvas.height = Math.round(h * scale);
    if (Math.min(canvas.width, canvas.height) < 200 || Math.max(canvas.width, canvas.height) < 400)
      throw new Error("Choose a larger, clearer photo.");
    const context = canvas.getContext("2d")!;
    context.drawImage(source, 0, 0, canvas.width, canvas.height);
    const pixels = context.getImageData(0,0,canvas.width,canvas.height).data;
    let sum = 0, squares = 0, n = 0;
    for (let i = 0; i < pixels.length; i += 32) {
      const v = (pixels[i] + 2*pixels[i+1] + pixels[i+2]) / 4;
      sum += v; squares += v*v; n++;
    }
    if (sum/n < 35 || sum/n > 232 || squares/n - (sum/n)**2 < 100)
      throw new Error("Use a well-lit view with visible detail.");
    return canvas;
  } finally {
    if (source instanceof ImageBitmap) source.close();
  }
}

export async function microphoneTest(stream: MediaStream, audio: AudioContext, onLevel: (level: number) => void) {
  try {
    await audio.resume();
    const signal = audio.createAnalyser();
    audio.createMediaStreamSource(stream).connect(signal);
    const samples = new Float32Array(signal.fftSize);
    let heard = 0;
    for (let i = 0; i < 65; i++) {
      await new Promise(resolve => setTimeout(resolve, 100));
      signal.getFloatTimeDomainData(samples);
      const peak = samples.reduce((max, v) => Math.max(max, Math.abs(v)), 0);
      onLevel(Math.min(1, peak * 20));
      if (peak > .008) heard++;
      if (heard >= 2 && i >= 8) return true;
    }
    return false;
  } finally {
    // The microphone stays on: it is monitored (never recorded) for the rest of the assessment.
    void audio.close();
  }
}
