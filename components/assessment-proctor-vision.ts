"use client";

import { useEffect, useRef, useState, type RefObject } from "react";
import type { FaceDetector, ObjectDetector } from "@mediapipe/tasks-vision";
import type { Worker } from "tesseract.js";
import {
  assessFaces, assessItems, Episode, hasReadablePrint,
  type FaceBox, type FacePosition, type SceneSignal,
} from "../lib/proctor-signals";
import { roomWarnings } from "../lib/room-check";

type Scene = {
  face?: FacePosition;
  phone: boolean;
  material: boolean;
  loading: boolean;
  unavailable: boolean;
  /** Milliseconds the latest object pass took. */
  latency?: number;
  /** Highest phone score in the latest frame, for the diagnostic readout. */
  phoneScore?: number;
};
export type SignalDetails = { image?: string; confidence?: number; milliseconds?: number; observed_at?: number };
const empty = { phone: false, material: false, loading: false, unavailable: false };
const modelRoot = "/proctor";

// The object pass runs every 200 ms and a phone is confirmed on 2 of the last 3 frames, so a
// phone is reported about 0.4 s after it enters the frame. Previously it needed two consecutive
// samples 1.05 s apart, plus inference time, which is why it appeared after about 3 seconds.
const ITEM_INTERVAL = 200;
const FACE_INTERVAL = 300;
const OCR_INTERVAL = 12_000;

type Delegate = "GPU" | "CPU";

async function createWithFallback<T>(create: (delegate: Delegate) => Promise<T>): Promise<T> {
  try {
    return await create("GPU");
  } catch {
    return create("CPU");
  }
}

export function useProctorVision({
  video, running, useSignals, capture, report,
}: {
  video: RefObject<HTMLVideoElement | null>;
  running: boolean;
  useSignals: boolean;
  capture: (video: HTMLVideoElement) => string | undefined;
  report: (signal: SceneSignal, details?: SignalDetails) => void;
}) {
  const scan = useRef<((photo: HTMLCanvasElement, desk: boolean) => Promise<string[]>) | null>(null);
  const faces = useRef<((photo: HTMLCanvasElement) => { position: FacePosition; boxes: FaceBox[] }) | null>(null);
  const read = useRef<((photo: HTMLCanvasElement) => Promise<{ text: string; confidence: number }>) | null>(null);
  const [scene, setScene] = useState<Scene>(empty);
  const useSignalsRef = useRef(useSignals);
  useSignalsRef.current = useSignals;
  useEffect(() => {
    if (!running) {
      setScene(empty);
      return;
    }
    const frame = document.createElement("canvas");
    const readings = document.createElement("canvas");
    const context = frame.getContext("2d");
    const textContext = readings.getContext("2d");
    if (!context || !textContext) {
      setScene({ ...empty, unavailable: true });
      return;
    }

    let alive = true;
    let faceModel: FaceDetector | undefined;
    let itemModel: ObjectDetector | undefined;
    let ocr: Worker | undefined;
    let boxes: FaceBox[] = [];
    let face: FacePosition | undefined;
    let people = 0;
    let reading = 0;
    let readPending = false;
    let failed = false;
    let waiting = 2;
    let wasActive = false;
    let latency: number | undefined;
    let phoneScore = 0;
    let lastFace = 0;
    let lastRead = Date.now();
    let timer: number | undefined;

    // An episode reports once when its condition is confirmed and re-arms only after the
    // condition clears. A phone held up for a minute is one warning; showing it again is another.
    const phone = new Episode({ confirm: 2, window: 3, clear: 8 });
    const book = new Episode({ confirm: 3, window: 4, clear: 8 });
    const multiple = new Episode({ confirm: 3, window: 4, clear: 6 });
    const missing = new Episode({ confirmMs: 5000, clear: 4 });
    const turned = new Episode({ confirmMs: 4000, clear: 4 });
    const episodes = [phone, book, multiple, missing, turned];

    const changed = () => setScene((previous) => ({ ...previous, loading: waiting > 0, unavailable: failed }));
    setScene({ ...empty, loading: true });

    async function openModels() {
      try {
        const { FaceDetector, FilesetResolver, ObjectDetector } = await import("@mediapipe/tasks-vision");
        const wasm = await FilesetResolver.forVisionTasks(modelRoot + "/vision");
        if (!alive) return;
        faceModel = await createWithFallback((delegate) => FaceDetector.createFromOptions(wasm, {
          baseOptions: { modelAssetPath: modelRoot + "/models/face.tflite", delegate },
          runningMode: "IMAGE", minDetectionConfidence: 0.6,
        })).catch(() => { failed = true; return undefined; });
        if (!alive) { faceModel?.close(); return; }
        // The object model is int8-quantized. The GPU delegate accepts it but returns no detections,
        // so it always runs on the CPU. Lower than the room-photo threshold: confirmation across
        // frames removes one-frame noise.
        itemModel = await ObjectDetector.createFromOptions(wasm, {
          baseOptions: { modelAssetPath: modelRoot + "/models/items.tflite", delegate: "CPU" },
          runningMode: "IMAGE", scoreThreshold: 0.35, maxResults: 16,
        }).catch(() => { failed = true; return undefined; });
        if (!alive) { itemModel?.close(); return; }
      } catch {
        failed = true;
      } finally {
        if (alive) { waiting--; changed(); }
      }
    }

    async function openReader() {
      try {
        const { createWorker, OEM, PSM } = await import("tesseract.js");
        if (!alive) return;
        const worker = await createWorker("eng", OEM.LSTM_ONLY, {
          workerPath: modelRoot + "/ocr/worker.min.js",
          corePath: modelRoot + "/ocr",
          langPath: modelRoot + "/ocr",
          workerBlobURL: false,
          cacheMethod: "none",
        });
        if (!alive) { await worker.terminate(); return; }
        ocr = worker;
        await worker.setParameters({ tessedit_pageseg_mode: PSM.SPARSE_TEXT });
      } catch {
        failed = true;
        if (ocr) void ocr.terminate();
        ocr = undefined;
      } finally {
        if (alive) { waiting--; changed(); }
      }
    }

    scan.current = async (photo, desk) => {
      if (!itemModel || !ocr || !faceModel || failed) throw new Error("Reconnect your camera to restart local checks.");
      const detections = itemModel.detect(photo).detections;
      if (faceModel.detect(photo).detections.length) return ["Retake the photo without people in view."];
      const { data } = await ocr.recognize(photo);
      return roomWarnings(detections, data.text, data.confidence, desk);
    };
    read.current = async (photo) => {
      if (!ocr) throw new Error("Text reading is still loading. Try again in a moment.");
      const { data } = await ocr.recognize(photo);
      return { text: data.text, confidence: data.confidence };
    };
    faces.current = (photo) => {
      if (!faceModel) throw new Error("Reconnect your camera to restart local checks.");
      return assessFaces(faceModel.detect(photo).detections, photo.width);
    };
    void openModels();
    void openReader();

    const emit = (signal: SceneSignal, details: SignalDetails = {}) => {
      if (useSignalsRef.current) report(signal, details);
    };

    function step() {
      timer = undefined;
      if (!alive) return;
      const input = video.current;
      const started = performance.now();
      // A visible but unfocused window keeps sampling. A hidden tab is already its own violation.
      if (input && !document.hidden && input.readyState >= 2 && input.videoWidth && (faceModel || itemModel)) {
        if (useSignalsRef.current !== wasActive) {
          wasActive = useSignalsRef.current;
          episodes.forEach((episode) => episode.reset());
          reading = 0;
        }
        frame.width = Math.min(512, input.videoWidth);
        frame.height = Math.round(input.videoHeight * frame.width / input.videoWidth);
        context!.drawImage(input, 0, 0, frame.width, frame.height);
        const now = Date.now();

        if (itemModel) {
          try {
            const items = assessItems(itemModel.detect(frame).detections, frame.width, frame.height);
            latency = Math.round(performance.now() - started);
            people = items.people;
            phoneScore = items.rawPhoneScore;
            const phoneEvent = phone.observe(items.phone, now, items.phoneScore);
            if (phoneEvent) emit("phone_visible", { confidence: phoneEvent.confidence, observed_at: phoneEvent.since, image: capture(input) });
            const bookEvent = book.observe(items.book, now);
            if (bookEvent) emit("material_visible", { observed_at: bookEvent.since });
          } catch {
            itemModel.close();
            itemModel = undefined;
            failed = true;
          }
        }

        if (faceModel && now - lastFace >= FACE_INTERVAL) {
          lastFace = now;
          try {
            const assessed = assessFaces(faceModel.detect(frame).detections, frame.width);
            face = assessed.position;
            boxes = assessed.boxes;
            // Two detected bodies also count: someone behind the candidate may not face the camera.
            const many = multiple.observe(face === "multiple" || people >= 2, now);
            if (many) emit("multiple_faces", { observed_at: many.since, image: capture(input) });
            const gone = missing.observe(face === "missing", now);
            if (gone) emit("face_missing", { observed_at: gone.since, milliseconds: now - gone.since, image: capture(input) });
            const away = turned.observe(face === "turned", now);
            if (away) emit("head_turned", { observed_at: away.since });
          } catch {
            faceModel.close();
            faceModel = undefined;
            failed = true;
          }
        }

        const phoneShown = phone.active;
        const material = book.active || reading >= 2;
        setScene((previous) => previous.face === face && previous.phone === phoneShown &&
          previous.material === material && previous.loading === (waiting > 0) && previous.unavailable === failed
          && previous.latency === latency && previous.phoneScore === phoneScore
          ? previous : { face, phone: phoneShown, material, loading: waiting > 0, unavailable: failed, latency, phoneScore });

        if (useSignalsRef.current && ocr && !readPending && now - lastRead >= OCR_INTERVAL) {
          lastRead = now;
          readText(input);
        }
      }
      // Keep a steady cadence. A slow device runs at its own pace without piling up work.
      const spent = performance.now() - started;
      timer = window.setTimeout(step, Math.max(40, ITEM_INTERVAL - spent));
    }

    function readText(input: HTMLVideoElement) {
      readPending = true;
      readings.width = Math.min(640, input.videoWidth);
      readings.height = Math.round(input.videoHeight * readings.width / input.videoWidth);
      textContext!.drawImage(input, 0, 0, readings.width, readings.height);
      const ratio = readings.width / frame.width;
      textContext!.fillStyle = "#b8b8b8";
      for (const box of boxes) {
        const padding = box.width * 0.1;
        textContext!.fillRect((box.originX - padding) * ratio, (box.originY - padding) * ratio,
          (box.width + padding * 2) * ratio, (box.height + padding * 2) * ratio);
      }
      const activeWhenCaptured = useSignalsRef.current;
      const image = activeWhenCaptured ? capture(input) : undefined;
      void ocr!.recognize(readings).then(({ data }) => {
        if (!alive) return;
        reading = hasReadablePrint(data.text, data.confidence) ? reading + 1 : 0;
        if (activeWhenCaptured && useSignalsRef.current && reading === 2) emit("material_visible", { image });
      }).catch(() => {
        // Text reading is supplementary. Losing it must not pause the candidate or disable
        // face and phone detection, which keep running.
        if (alive) {
          void ocr?.terminate();
          ocr = undefined;
        }
      }).finally(() => { readPending = false; });
    }

    timer = window.setTimeout(step, ITEM_INTERVAL);

    return () => {
      scan.current = null;
      faces.current = null;
      read.current = null;
      alive = false;
      window.clearTimeout(timer);
      faceModel?.close();
      itemModel?.close();
      if (ocr) void ocr.terminate();
    };
  }, [capture, report, running, video]);
  return { ...scene, scan, faces, read };
}
