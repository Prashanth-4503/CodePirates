"use client";

import { useEffect, useRef, useState, type RefObject } from "react";
import type { FaceDetector, ObjectDetector } from "@mediapipe/tasks-vision";
import type { Worker } from "tesseract.js";
import { assessFaces, assessItems, hasReadablePrint, type FaceBox, type FacePosition, type SceneSignal } from "../lib/proctor-signals";

import { roomWarnings } from "../lib/room-check";

type Scene = {
  face?: FacePosition;
  phone: boolean;
  material: boolean;
  loading: boolean;
  unavailable: boolean;
};
const empty = { phone: false, material: false, loading: false, unavailable: false };
const modelRoot = "/proctor";
const faceSignals = { missing: "face_missing", multiple: "multiple_faces", turned: "head_turned" } as const;

export function useProctorVision({
  video, running, useSignals, capture, report,
}: {
  video: RefObject<HTMLVideoElement | null>;
  running: boolean;
  useSignals: boolean;
  capture: (video: HTMLVideoElement) => string | undefined;
  report: (signal: SceneSignal, details?: { image?: string }) => void;
}) {
  const scan = useRef<((photo: HTMLCanvasElement, desk: boolean) => Promise<string[]>) | null>(null);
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
    let items = { phone: false, book: false };
    let boxes: FaceBox[] = [];
    let reading = 0;
    let bookReadings = 0;
    let phoneReadings = 0;
    let lastFaceSignal: SceneSignal | undefined;
    let faceSamples = 0;
    let readPending = false;
    let tick = 0;
    let failed = false;
    let waiting = 2;
    let wasActive = false;
    const changed = () => setScene((previous) => ({ ...previous, loading: waiting > 0, unavailable: failed }));
    setScene({ ...empty, loading: true });

    async function openModels() {
      try {
        const { FaceDetector, FilesetResolver, ObjectDetector } = await import("@mediapipe/tasks-vision");
        const wasm = await FilesetResolver.forVisionTasks(modelRoot + "/vision");
        if (!alive) return;
        faceModel = await FaceDetector.createFromOptions(wasm, {
          baseOptions: { modelAssetPath: modelRoot + "/models/face.tflite", delegate: "CPU" },
          runningMode: "IMAGE", minDetectionConfidence: 0.62,
        }).catch(() => { failed = true; return undefined; });
        if (!alive) { faceModel?.close(); return; }
        itemModel = await ObjectDetector.createFromOptions(wasm, {
          baseOptions: { modelAssetPath: modelRoot + "/models/items.tflite", delegate: "CPU" },
          runningMode: "IMAGE", scoreThreshold: 0.62, maxResults: 24,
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
    void openModels();
    void openReader();
    const sample = window.setInterval(() => {
      const input = video.current;
      if (!alive || !input || document.hidden || input.readyState < 2 || !input.videoWidth) return;
      if (!faceModel && !itemModel && !ocr) return;
      tick++;
      if (useSignalsRef.current !== wasActive) {
        wasActive = useSignalsRef.current;
        faceSamples = 0;
        phoneReadings = 0;
        bookReadings = 0;
        reading = 0;
      }
      let face: FacePosition | undefined;
      frame.width = Math.min(480, input.videoWidth);
      frame.height = Math.round(input.videoHeight * frame.width / input.videoWidth);
      context.drawImage(input, 0, 0, frame.width, frame.height);

      if (faceModel) {
        try {
          const assessed = assessFaces(faceModel.detect(frame).detections, frame.width);
          face = assessed.position;
          boxes = assessed.boxes;
          const signal = face in faceSignals ? faceSignals[face as keyof typeof faceSignals] : undefined;
          faceSamples = signal && signal === lastFaceSignal ? faceSamples + 1 : 1;
          lastFaceSignal = signal;
          if (useSignalsRef.current && signal && faceSamples >= 4) report(signal);
        } catch {
          faceModel.close();
          faceModel = undefined;
          failed = true;
        }
      }

      if (itemModel) {
        try {
          items = assessItems(itemModel.detect(frame).detections, frame.width, frame.height);
          phoneReadings = items.phone ? phoneReadings + 1 : 0;
          bookReadings = items.book ? bookReadings + 1 : 0;
          if (useSignalsRef.current && phoneReadings >= 2) report("phone_visible");
          if (useSignalsRef.current && bookReadings >= 2) report("material_visible");
        } catch {
          itemModel.close();
          itemModel = undefined;
          failed = true;
        }
      }

      const phone = phoneReadings >= 2;
      const material = bookReadings >= 2 || reading >= 2;
      setScene((previous) => previous.face === face && previous.phone === phone &&
        previous.material === material && previous.loading === (waiting > 0) && previous.unavailable === failed
        ? previous : { face, phone, material, loading: waiting > 0, unavailable: failed });
      if (!useSignalsRef.current || !ocr || readPending || tick % 12 !== 0) return;
      readPending = true;
      readings.width = Math.min(640, input.videoWidth);
      readings.height = Math.round(input.videoHeight * readings.width / input.videoWidth);
      textContext.drawImage(input, 0, 0, readings.width, readings.height);
      const ratio = readings.width / frame.width;
      textContext.fillStyle = "#b8b8b8";
      for (const box of boxes) {
        const padding = box.width * 0.1;
        textContext.fillRect((box.originX - padding) * ratio, (box.originY - padding) * ratio,
          (box.width + padding * 2) * ratio, (box.height + padding * 2) * ratio);
      }
      const activeWhenCaptured = useSignalsRef.current;
      const image = activeWhenCaptured ? capture(input) : undefined;
      void ocr.recognize(readings).then(({ data }) => {
        if (!alive) return;
        reading = hasReadablePrint(data.text, data.confidence) ? reading + 1 : 0;
        if (activeWhenCaptured && useSignalsRef.current && reading >= 2) report("material_visible", { image });
      }).catch(() => {
        if (alive) {
          failed = true;
          void ocr?.terminate();
          ocr = undefined;
          changed();
        }
      }).finally(() => { readPending = false; });
    }, 1050);

    return () => {
      scan.current = null;
      alive = false;
      window.clearInterval(sample);
      faceModel?.close();
      itemModel?.close();
      if (ocr) void ocr.terminate();
    };
  }, [capture, report, running, video]);
  return { ...scene, scan };
}
