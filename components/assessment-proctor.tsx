"use client";

import { Camera, Check, CircleAlert, Expand, IdCard, Mic, MonitorUp, ScanFace, ShieldCheck, WifiOff, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { request, RequestError, type ProctorStatus, type Session } from "./types";
import { ErrorBox } from "./ui";
import { isDeveloperToolsShortcut, type SceneSignal } from "../lib/proctor-signals";
import { useProctorVision, type SignalDetails } from "./assessment-proctor-vision";
import { microphoneTest, photoCanvas } from "../lib/room-check";
import { monitorMicrophone, requestScreenShare, trackLive, watchTrack, type MicrophoneMonitor } from "../lib/proctor-devices";
import { faceDistance, idHasText, idPortrait, livenessChallenge, MISMATCH_DISTANCE, nameMatches, readFace, readFaces } from "../lib/face-identity";
import { DoodleLoading, CheckBuddy } from "./doodle-loading";
import "./assessment-proctor.css";

type Signal = SceneSignal | "extra_display" | "monitor_lost" | "tab_hidden" | "window_left" | "camera_lost" | "mic_lost"
  | "screen_share_lost" | "duplicate_session" | "connection_lost" | "background_noise" | "text_insert" | "clipboard"
  | "typing_burst" | "lighting" | "background" | "devtools_shortcut";
type Incident = {
  id: string; kind: Signal; frames?: string[]; image?: string; characters?: number; milliseconds?: number;
  observed_at?: number; confidence?: number;
};
type Pending = { incident: Incident; pass: string };
type Checks = { camera: boolean; bright: boolean; steady: boolean };
type Identity = { selfie?: string; idPhoto?: string; distance?: number; liveness?: boolean; nameMatch?: boolean };

// Mirrors COUNTED in api/proctoring.py. Each of these adds a warning.
const COUNTED = new Set<Signal>(["tab_hidden", "window_left", "text_insert", "phone_visible", "multiple_faces",
  "face_missing", "camera_lost", "mic_lost", "screen_share_lost", "duplicate_session", "identity_mismatch"]);

const pauseNotices: Partial<Record<Signal, string>> = {
  extra_display: "Disconnect the additional display before returning.",
  monitor_lost: "Reconnect your camera to restore the local checks.",
  tab_hidden: "The assessment tab was hidden. Keep it visible and re-enter full screen to continue.",
  window_left: "The assessment window was left. Re-enter full screen to continue.",
  camera_lost: "Your camera was turned off or stopped. Reconnect your camera to continue.",
  mic_lost: "Your microphone was turned off or muted. Reconnect it to continue.",
  screen_share_lost: "Screen sharing stopped. Share your entire screen again to continue.",
};
const incidentGuidance: Record<string, string> = {
  extra_display: "Use a single display.",
  monitor_lost: "Restart the camera checks.",
  tab_hidden: "Keep this tab visible until you finish.",
  window_left: "Keep this window focused and in full screen.",
  camera_lost: "Keep your camera connected and turned on.",
  mic_lost: "Keep your microphone connected and unmuted.",
  screen_share_lost: "Keep sharing your entire screen until you finish.",
  duplicate_session: "Use only this tab for the assessment.",
  connection_lost: "Your work was kept. Stay on a stable connection.",
  background_noise: "Work in a quiet room, alone.",
  text_insert: "Type your prompt directly in the assessment.",
  clipboard: "Keep assessment content in this window.",
  typing_burst: "Use your keyboard to type prompts directly.",
  lighting: "Face a light and avoid a bright window behind you.",
  background: "Choose a spot with a steady background.",
  devtools_shortcut: "Use the workspace controls during the assessment.",
  face_missing: "Stay in front of the camera.",
  multiple_faces: "Only you may be in the camera frame.",
  head_turned: "Face the assessment screen.",
  phone_visible: "Put your phone away, out of reach.",
  material_visible: "Clear books and printed materials from the camera frame.",
  identity_mismatch: "Only the registered candidate may take this assessment.",
};
const emptyChecks = { camera: false, bright: false, steady: true };
type BrowserCheck = {
  client: string;
  camera: boolean;
  lighting_ok: boolean;
  fullscreen: boolean;
  visible: boolean;
  mic_live: boolean;
  screen_shared: boolean;
  online: boolean;
};

function cameraChecks(video: HTMLVideoElement, canvas: HTMLCanvasElement, previous: number[]) {
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context || video.readyState < 2) return;
  context.drawImage(video, 0, 0, 32, 24);
  const pixels = context.getImageData(0, 0, 32, 24).data;
  const edges: number[] = [];
  let middle = 0;
  let middleCount = 0;
  let moving = 0;
  for (let y = 0; y < 24; y++) {
    for (let x = 0; x < 32; x++) {
      const offset = (y * 32 + x) * 4;
      const light = 0.2126 * pixels[offset] + 0.7152 * pixels[offset + 1] + 0.0722 * pixels[offset + 2];
      if (x >= 9 && x < 23 && y >= 4 && y < 20) {
        middle += light;
        middleCount++;
      } else {
        if (Math.abs((previous[edges.length] ?? light) - light) > 38) moving++;
        edges.push(light);
      }
    }
  }
  const faceLight = middle / middleCount;
  const backgroundLight = edges.reduce((sum, light) => sum + light, 0) / edges.length;
  return {
    edges,
    bright: faceLight >= 42 && faceLight < 244 && (faceLight >= 80 || backgroundLight - faceLight < 75),
    steady: moving / edges.length < 0.30,
  };
}

function snapshot(video: HTMLVideoElement | null, width = 360) {
  if (!video || video.readyState < 2 || !video.videoWidth) return;
  const canvas = document.createElement("canvas");
  canvas.width = Math.min(video.videoWidth, width);
  canvas.height = Math.round(canvas.width * video.videoHeight / video.videoWidth);
  const context = canvas.getContext("2d");
  if (!context) return;
  context.drawImage(video, 0, 0, canvas.width, canvas.height);
  const jpeg = canvas.toDataURL("image/jpeg", width === 360 ? 0.63 : 0.5).split(",")[1];
  return jpeg?.length <= 58_000 ? jpeg : undefined;
}

function jpegOf(canvas: HTMLCanvasElement) {
  const jpeg = canvas.toDataURL("image/jpeg", .76).split(",")[1];
  if (jpeg.length > 320000) throw new Error("Use a smaller image or retake in better light.");
  return jpeg;
}

async function enterFullScreen() {
  if (document.fullscreenElement) return;
  let timer: number | undefined;
  try {
    await Promise.race([
      document.documentElement.requestFullscreen(),
      new Promise<never>((_, reject) => {
        timer = window.setTimeout(() => reject(new Error("Full screen was not available.")), 5000);
      }),
    ]);
  } finally {
    window.clearTimeout(timer);
  }
}

let webgl2: boolean | undefined;
function webgl2Available() {
  if (webgl2 === undefined) {
    const context = document.createElement("canvas").getContext("webgl2");
    webgl2 = Boolean(context);
    context?.getExtension("WEBGL_lose_context")?.loseContext();
  }
  return webgl2;
}

function storedClient(key: string) {
  try {
    const existing = sessionStorage.getItem(key);
    if (existing) return existing;
    const created = crypto.randomUUID();
    sessionStorage.setItem(key, created);
    return created;
  } catch {
    return crypto.randomUUID();
  }
}

export function useAssessmentProctor({
  sid, access, status, monitored, candidate, onSession,
}: {
  sid: string;
  access: string;
  status?: ProctorStatus;
  monitored: boolean;
  candidate: string;
  onSession: (session: Session) => void;
}) {
  const [consent, setConsent] = useState(status?.state !== "setup");
  const [micLevel, setMicLevel] = useState(0);
  const [mic, setMic] = useState(false);
  const [screenShared, setScreenShared] = useState(false);
  const [confirmed, confirm] = useState(false);
  const [extended, setExtended] = useState<boolean>();
  const [photos, setPhotos] = useState({room: "", desk: ""});
  const [identity, setIdentity] = useState<Identity>({});
  const [instruction, setInstruction] = useState("");
  const [unsaved, setUnsaved] = useState(0);
  const [offline, setOffline] = useState(false);
  const [elsewhere, setElsewhere] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const frames = useRef<string[]>([]);
  const retries = useRef(new Map<string, Pending>());
  const [checks, setChecks] = useState<Checks>(emptyChecks);
  const [pass, setPass] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState("");
  const [notice, setNotice] = useState("");
  const video = useRef<HTMLVideoElement | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const screen = useRef<MediaStream | null>(null);
  const detachCamera = useRef<(() => void) | null>(null);
  const microphone = useRef<MicrophoneMonitor | null>(null);
  const registered = useRef<Float32Array | null>(null);
  const cachedFrame = useRef<string | undefined>(undefined);
  const clientKey = "proofloop-client-" + sid;
  const client = useRef("");
  const lastPass = useRef("");
  const recheck = useRef(true);
  const mounted = useRef(false);
  const transitioning = useRef(false);
  const inFlight = useRef<Promise<void> | null>(null);
  const pendingImage = useRef<Pending | null>(null);
  const recentSignals = useRef<Partial<Record<Signal, number>>>({});
  const offlineSince = useRef(0);
  const typing = useRef<{ count: number; at: number }[]>([]);
  const idTextMisses = useRef(0);
  const receive = useRef(onSession);
  receive.current = onSession;
  const flagRef = useRef<(kind: Signal, details?: SignalDetails & Pick<Incident, "characters">) => void>(() => {});
  const proofKey = "proofloop-proctor-" + sid;
  const faceKey = "proofloop-face-" + sid;
  const monitoredAttempt = Boolean(status && monitored);
  // Depend on the state name, not the status object: the session is re-polled every few
  // seconds while the AI works, and restarting timers on each poll would starve heartbeats.
  const proctorState = status?.state;
  const guarded = monitoredAttempt && (elsewhere || !pass || status?.state !== "active");

  if (!client.current && typeof window !== "undefined") client.current = storedClient(clientKey);

  const setVideo = useCallback((element: HTMLVideoElement | null) => {
    video.current = element;
    if (element && stream.current) element.srcObject = stream.current;
  }, []);

  const stopCamera = useCallback(() => {
    detachCamera.current?.();
    detachCamera.current = null;
    stream.current?.getTracks().forEach(track => track.stop());
    stream.current = null;
    setStreaming(false);
    if (video.current) video.current.srcObject = null;
    frames.current = [];
    cachedFrame.current = undefined;
  }, []);

  const stopScreen = useCallback(() => {
    const current = screen.current;
    screen.current = null;
    current?.getTracks().forEach(track => track.stop());
    setScreenShared(false);
  }, []);

  useEffect(() => {
    mounted.current = monitoredAttempt;
    if (monitoredAttempt) return () => { mounted.current = false; stopCamera(); stopScreen(); };
    stopCamera();
    stopScreen();
    retries.current.clear();
    lastPass.current = "";
    pendingImage.current = null;
    if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
  }, [monitoredAttempt, stopCamera, stopScreen]);

  // The registered face survives a refresh of this tab only. It is never uploaded.
  useEffect(() => {
    try {
      const saved = sessionStorage.getItem(faceKey);
      if (saved) registered.current = Float32Array.from(JSON.parse(saved) as number[]);
    } catch { /* A missing face reference only disables the continuous identity check. */ }
  }, [faceKey]);

  const enableCamera = useCallback(async () => {
    if (transitioning.current) return;
    setError("");
    if (!webgl2Available()) {
      setError("Camera checks require WebGL 2. Enable graphics acceleration or try another browser.");
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || !document.fullscreenEnabled) {
      setError("Open this assessment in a desktop browser with camera and full-screen support.");
      return;
    }
    transitioning.current = true;
    setMic(false);
    setPending("Allow camera and microphone access…");
    stopCamera();
    setChecks(emptyChecks);
    let audio: AudioContext | undefined;
    try {
      audio = new AudioContext();
      const camera = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
        video: { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 15 }, facingMode: "user" },
      });
      if (!mounted.current) {
        camera.getTracks().forEach(track => track.stop());
        return;
      }
      stream.current = camera;
      setStreaming(true);
      if (video.current) video.current.srcObject = camera;
      const track = camera.getVideoTracks()[0];
      // React within about two seconds when the camera is switched off, instead of waiting
      // for six missed quality samples.
      if (track) detachCamera.current = watchTrack(track, () => {
        setChecks(emptyChecks);
        flagRef.current("camera_lost");
      });
      setPending("Say a few words to check your microphone…");
      setMicLevel(0);
      const heard = await microphoneTest(camera, audio, setMicLevel);
      setMic(heard);
      if (!heard) setError("No microphone signal. Check mute, reconnect and speak during the test.");
    } catch {
      stopCamera();
      setError("Check camera and microphone permissions, then close other apps using them.");
    } finally {
      if (audio && audio.state !== "closed") void audio.close().catch(() => {});
      transitioning.current = false;
      setPending("");
    }
  }, [stopCamera]);

  const shareScreen = useCallback(async () => {
    if (transitioning.current) return;
    transitioning.current = true;
    setError("");
    setPending("Choose “Entire screen” in the browser dialog…");
    try {
      const shared = await requestScreenShare();
      screen.current?.getTracks().forEach(track => track.stop());
      screen.current = shared;
      setScreenShared(true);
      const track = shared.getVideoTracks()[0];
      track.addEventListener("ended", () => {
        if (screen.current !== shared) return;
        screen.current = null;
        setScreenShared(false);
        flagRef.current("screen_share_lost");
      }, { once: true });
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      transitioning.current = false;
      setPending("");
    }
  }, []);

  const browserCheck = useCallback((): BrowserCheck => ({
    client: client.current,
    camera: Boolean(stream.current?.getVideoTracks().some(track => track.readyState === "live" && !track.muted) &&
      video.current && video.current.readyState >= 2 && video.current.videoWidth),
    lighting_ok: true,
    fullscreen: Boolean(document.fullscreenElement),
    visible: !document.hidden && document.hasFocus(),
    mic_live: trackLive(stream.current?.getAudioTracks()[0]),
    screen_shared: trackLive(screen.current?.getVideoTracks()[0]),
    online: navigator.onLine,
  }), []);

  const send = useCallback(async (item: Pending, keepalive = false) => {
    const result = await request<{ session: Session; receipt?: string }>(sid + "/proctor/incident", {
      method: "POST", access, data: item.incident, proctor: item.pass, keepalive,
      signal: AbortSignal.timeout(12_000),
    });
    receive.current(result.session);
    if (result.receipt === "stale") {
      setError("The monitoring session changed before this signal could be saved. Tell your organizer.");
    }
  }, [access, sid]);

  const readPending = useCallback(() => {
    try {
      return JSON.parse(sessionStorage.getItem(proofKey) || "null") as Pending | null;
    } catch {
      return null;
    }
  }, [proofKey]);

  const clearPending = useCallback((id: string) => {
    if (pendingImage.current?.incident.id === id) pendingImage.current = null;
    try {
      if (readPending()?.incident.id === id) sessionStorage.removeItem(proofKey);
    } catch { /* An unavailable browser store must not stop recovery. */ }
  }, [proofKey, readPending]);

  const flag = useCallback((kind: Signal, details?: SignalDetails & Pick<Incident, "characters">, keepalive = false) => {
    if (!monitoredAttempt || recheck.current || !lastPass.current) return;
    const now = Date.now();
    const pauseNotice = pauseNotices[kind];
    // Detectors already report once per episode. This guard only absorbs duplicate deliveries
    // of the same moment from two listeners; the server applies the authoritative cooldown.
    const gap = pauseNotice ? 0 : COUNTED.has(kind) ? 3000 : 60_000;
    if (gap && now - (recentSignals.current[kind] ?? 0) < gap) return;
    recentSignals.current[kind] = now;
    const incident: Incident = {
      kind, id: crypto.randomUUID(), ...details,
      observed_at: details?.observed_at ?? now,
      image: details?.image || snapshot(video.current) || cachedFrame.current,
    };
    const clip = [...frames.current];
    if (keepalive) {
      while (clip.length && JSON.stringify(incident).length + clip.join("").length > 62000) clip.shift();
    }
    if (clip.length >= 2) incident.frames = clip;
    const item = { incident, pass: lastPass.current };
    if (pauseNotice) {
      recheck.current = true;
      pendingImage.current = item;
      setPass("");
      setNotice(pauseNotice);
      try {
        // Keep the event reference for reconnect. Camera data always stays in memory until the upload.
        sessionStorage.setItem(proofKey, JSON.stringify({ ...item, incident: { ...incident, image: undefined, frames: undefined } }));
      } catch { /* The server also detects a new window on resume. */ }
    }
    const delivery = send(item, keepalive).then(() => clearPending(incident.id)).catch(() => {
      if (!pauseNotice && mounted.current && retries.current.size < 24) {
        retries.current.set(incident.id, item);
        setUnsaved(retries.current.size);
      }
      if (pauseNotice) setNotice("The assessment is paused. Reconnect to save the incident and recheck your setup.");
    });
    if (pauseNotice) inFlight.current = delivery;
  }, [clearPending, monitoredAttempt, proofKey, send]);
  flagRef.current = flag;

  // Queued incidents are retried until they reach the server, including after a disconnect.
  useEffect(() => {
    if (!monitoredAttempt || !unsaved) return;
    let busy = false;
    const retry = async () => {
      if (busy || !navigator.onLine) return;
      busy = true;
      for (const [id, item] of retries.current) {
        try { await send(item); retries.current.delete(id); } catch { break; }
      }
      setUnsaved(retries.current.size);
      busy = false;
    };
    const timer = window.setInterval(retry, 5000);
    window.addEventListener("online", retry);
    return () => { window.clearInterval(timer); window.removeEventListener("online", retry); };
  }, [monitoredAttempt, send, unsaved]);

  useEffect(() => {
    if (!monitoredAttempt || guarded) return;
    const tick = window.setInterval(() => {
      if (document.hidden || recheck.current) return;
      const jpeg = snapshot(video.current, 240);
      if (jpeg && jpeg.length <= 32000) frames.current = [...frames.current.slice(-11), jpeg];
    }, 250);
    return () => { window.clearInterval(tick); frames.current = []; };
  }, [guarded, monitoredAttempt]);

  // The microphone stays open for the whole attempt and is analysed locally, never recorded.
  useEffect(() => {
    if (!monitoredAttempt || !mic || !stream.current) return;
    const monitor = monitorMicrophone(stream.current, {
      lost: () => { setMic(false); flagRef.current("mic_lost"); },
      noise: ({ since, milliseconds }) => flagRef.current("background_noise", { observed_at: since, milliseconds }),
    });
    microphone.current = monitor;
    return () => { monitor.stop(); microphone.current = null; };
  }, [mic, monitoredAttempt]);

  // Live monitoring: every few seconds (set by the server), send a small image of the shared screen and the camera.
  // The server keeps only the latest frame in memory for staff watching live; nothing is stored.
  const frameSeconds = status?.live_frame_seconds ?? 0;
  useEffect(() => {
    const shared = screen.current;
    if (!monitoredAttempt || guarded || !screenShared || !shared || !frameSeconds) return;
    const screenVideo = document.createElement("video");
    screenVideo.muted = true;
    screenVideo.playsInline = true;
    screenVideo.srcObject = shared;
    void screenVideo.play().catch(() => {});
    const canvas = document.createElement("canvas");
    const context = canvas.getContext("2d");
    let busy = false;
    const sendFrame = async () => {
      if (busy || !context || document.hidden || recheck.current || !lastPass.current || !navigator.onLine) return;
      if (screenVideo.readyState < 2 || !screenVideo.videoWidth) return;
      busy = true;
      try {
        canvas.width = Math.min(480, screenVideo.videoWidth);
        canvas.height = Math.round(screenVideo.videoHeight * canvas.width / screenVideo.videoWidth);
        context.drawImage(screenVideo, 0, 0, canvas.width, canvas.height);
        let shot = canvas.toDataURL("image/jpeg", 0.45).split(",")[1];
        if (shot.length > 190_000) shot = canvas.toDataURL("image/jpeg", 0.3).split(",")[1];
        await request(sid + "/proctor/frame", {
          method: "POST", access, proctor: lastPass.current, signal: AbortSignal.timeout(8000),
          data: { screen: shot.length <= 200_000 ? shot : "", camera: snapshot(video.current, 240) ?? "" },
        });
      } catch { /* Live view is best effort; integrity signals are sent separately. */ } finally {
        busy = false;
      }
    };
    const timer = window.setInterval(sendFrame, frameSeconds * 1000 + Math.random() * 1000);
    return () => { window.clearInterval(timer); screenVideo.srcObject = null; };
  }, [access, frameSeconds, guarded, monitoredAttempt, screenShared, sid]);

  // One tab per attempt in this browser. A duplicated tab is blocked at once; another browser
  // or device is refused by the server while this session keeps sending heartbeats.
  useEffect(() => {
    if (!monitoredAttempt || typeof BroadcastChannel === "undefined") return;
    const channel = new BroadcastChannel("proofloop-attempt-" + sid);
    const tab = crypto.randomUUID();
    const openedAt = performance.timeOrigin + performance.now();
    let owner = true;
    channel.onmessage = ({ data }) => {
      if (data?.type === "hello" && data.tab !== tab && owner && data.openedAt > openedAt) {
        channel.postMessage({ type: "taken", to: data.tab });
        flagRef.current("duplicate_session");
      } else if (data?.type === "taken" && data.to === tab) {
        owner = false;
        setElsewhere(true);
        // A duplicated tab copies session storage. Give this tab its own identity so the server
        // can tell the two apart.
        try { sessionStorage.removeItem(clientKey); } catch { /* ignored */ }
        client.current = crypto.randomUUID();
      }
    };
    channel.postMessage({ type: "hello", tab, openedAt });
    return () => channel.close();
  }, [clientKey, monitoredAttempt, sid]);

  // Offline periods are measured and logged on reconnect. Queued signals and the prompt draft
  // are kept locally and synchronised when the connection returns.
  const wentOffline = useCallback(() => {
    if (!offlineSince.current) offlineSince.current = Date.now();
    setOffline(true);
  }, []);
  const cameOnline = useCallback(() => {
    const since = offlineSince.current;
    offlineSince.current = 0;
    setOffline(false);
    if (since && Date.now() - since >= 3000) {
      flagRef.current("connection_lost", { observed_at: since, milliseconds: Math.min(3_600_000, Date.now() - since) });
    }
  }, []);
  useEffect(() => {
    if (!monitoredAttempt) return;
    if (!navigator.onLine) wentOffline();
    window.addEventListener("offline", wentOffline);
    window.addEventListener("online", cameOnline);
    return () => { window.removeEventListener("offline", wentOffline); window.removeEventListener("online", cameOnline); };
  }, [cameOnline, monitoredAttempt, wentOffline]);

  const scene = useProctorVision({
    video,
    running: monitoredAttempt && streaming && !elsewhere,
    useSignals: !guarded,
    capture: snapshot,
    report: flag,
  });
  const { face } = scene;

  // Continuous identity: compare the live face with the registered one every few seconds.
  useEffect(() => {
    if (!monitoredAttempt || guarded) return;
    let misses = 0;
    let busy = false;
    const timer = window.setInterval(async () => {
      const reference = registered.current;
      if (busy || !reference || document.hidden || !video.current || video.current.readyState < 2) return;
      busy = true;
      try {
        const live = await readFace(video.current);
        if (live.count === 1 && live.descriptor) {
          const distance = faceDistance(reference, live.descriptor);
          misses = distance > MISMATCH_DISTANCE ? misses + 1 : 0;
          if (misses === 2) flagRef.current("identity_mismatch", { confidence: Math.min(1, distance), image: snapshot(video.current) });
        }
      } catch { /* Identity models unavailable: other checks continue. */ } finally {
        busy = false;
      }
    }, 6000);
    return () => window.clearInterval(timer);
  }, [guarded, monitoredAttempt]);

  const scanReady = Boolean(checks.camera && scene.scan.current && !scene.unavailable && !scene.loading && face);
  const setup = status?.state === "setup";
  // The ID was uploaded: under review, or approved and ready to start. Photos are not retaken.
  const idPending = setup && status?.identity === "review";
  const identityRequired = status?.identity_required !== false;
  const submitted = setup && (status?.identity === "review" || status?.identity === "approved");
  const nextStep = elsewhere ? "This assessment is open in another tab. Continue there." :
    !consent ? "Read and accept the monitoring notice below." :
    !checks.camera || !mic ? "Check your camera and microphone. Speak when prompted." :
    !screenShared ? "Share your entire screen." :
    extended ? "Disconnect extra displays." :
    !scanReady ? "Wait for the camera checks to finish loading." :
    idPending ? "Waiting for an organizer to confirm your ID. Keep this page open; your timer has not started." :
    setup && identityRequired && !submitted && !identity.selfie ? "Register your face. You’ll be asked to turn your head." :
    setup && identityRequired && !submitted && !identity.idPhoto ? "Hold your government photo ID up to the camera, or upload a photo of it." :
    setup && !submitted && !photos.room ? "Capture or upload your room photo." :
    setup && !submitted && !photos.desk ? "Capture or upload your desk photo." :
    !checks.bright ? "Improve the lighting in front of you." :
    !checks.steady ? "Hold the camera steady." :
    face !== "positioned" ? "Center your face inside the guide." :
    scene.phone || scene.material ? "Clear any phones and reference material from view." :
    !confirmed ? "Confirm your display and extension settings below." : "";
  const ready = !nextStep;

  // While the ID is under review, poll for the decision and keep this browser's claim.
  useEffect(() => {
    if (!monitoredAttempt || !idPending || elsewhere) return;
    const timer = window.setInterval(() => {
      if (document.hidden) return;
      void request<Session>(sid + "/proctor/waiting", { method: "POST", access, data: { client: client.current },
        signal: AbortSignal.timeout(9000) }).then((next) => receive.current(next)).catch(() => {});
    }, 5000);
    return () => window.clearInterval(timer);
  }, [access, elsewhere, idPending, monitoredAttempt, sid]);

  useEffect(() => {
    if (scene.unavailable && !guarded) flag("monitor_lost");
  }, [scene.unavailable, guarded, flag]);

  async function inspect(part: "room" | "desk", file?: File) {
    if (transitioning.current || !video.current || !scene.scan.current || !consent) return;
    transitioning.current = true;
    setPhotos(last => ({ ...last, [part]: "" }));
    setError("");
    setPending("Checking your " + part + " photo locally…");
    try {
      const canvas = await photoCanvas(file ?? video.current);
      const issues = await scene.scan.current(canvas, part === "desk");
      if (issues.length) throw new Error(issues.join(" "));
      setPhotos(last => ({ ...last, [part]: jpegOf(canvas) }));
    } catch (e) {
      setError((e as Error).message || "Could not read this photo. Try again.");
    } finally {
      transitioning.current = false;
      setPending("");
    }
  }

  async function registerFace() {
    const input = video.current;
    if (transitioning.current || !input || !scene.faces.current || !consent) return;
    transitioning.current = true;
    setError("");
    setIdentity(last => ({ ...last, selfie: undefined, liveness: undefined, distance: undefined, idPhoto: undefined }));
    setPending("Registering your face…");
    try {
      const canvas = await photoCanvas(input);
      const position = scene.faces.current(canvas).position;
      if (position === "multiple") throw new Error("Only you should be in view.");
      if (position !== "positioned") throw new Error("Center your face in the guide and look at the screen.");
      const reading = await readFace(canvas);
      if (reading.count !== 1 || !reading.descriptor) throw new Error("We couldn't read your face clearly. Face a light and try again.");
      setPending("Liveness check…");
      const live = await livenessChallenge(input, setInstruction);
      if (!live.passed) throw new Error("Follow the head-turn instructions on screen to finish the liveness check.");
      registered.current = reading.descriptor;
      try { sessionStorage.setItem(faceKey, JSON.stringify(Array.from(reading.descriptor))); } catch { /* ignored */ }
      setIdentity(last => ({ ...last, selfie: jpegOf(canvas), liveness: true }));
    } catch (e) {
      setError((e as Error).message || "Face registration failed. Try again.");
    } finally {
      setInstruction("");
      transitioning.current = false;
      setPending("");
    }
  }

  async function captureId(file?: File) {
    if (transitioning.current || !video.current || !registered.current || !scene.read.current) return;
    transitioning.current = true;
    setError("");
    setIdentity(last => ({ ...last, idPhoto: undefined, distance: undefined, nameMatch: undefined }));
    try {
      if (!file) {
        // Give the candidate time to raise the card after clicking, instead of capturing their face.
        for (const count of [3, 2, 1]) {
          setInstruction(`Hold your photo ID up to the camera, photo side facing it… ${count}`);
          await new Promise(resolve => setTimeout(resolve, 1000));
        }
        setInstruction("");
      }
      setPending("Checking your photo ID locally…");
      const canvas = await photoCanvas(file ?? video.current);
      const faces = await readFaces(canvas, { detailed: true });
      const portrait = idPortrait(faces);
      if (!portrait) throw new Error("We couldn't find the photo on your ID. Hold it closer, photo side to the camera, without glare.");
      if (faces.length >= 2) {
        // Candidate and card in view: the card's portrait must be clearly the smaller face.
        const area = (face: typeof portrait) => face.box.width * face.box.height;
        const largest = Math.max(...faces.map(area));
        if (area(portrait) > largest * 0.5) throw new Error("Only you and your ID should be in view. Hold the card closer to the camera.");
      }
      const { text } = await scene.read.current(canvas);
      // An ID always carries printed text. A selfie or a face without the card has none.
      // OCR reads Latin script only, so after two unreadable tries the ID goes to an organizer.
      if (!idHasText(text) && ++idTextMisses.current < 3) {
        throw new Error("We couldn't see an ID card, only a face. Hold your government photo ID close to the camera so its text is readable, or upload a photo of it.");
      }
      setIdentity(last => ({
        ...last, idPhoto: jpegOf(canvas),
        distance: faceDistance(registered.current!, portrait.descriptor),
        nameMatch: nameMatches(candidate, text),
      }));
    } catch (e) {
      setError((e as Error).message || "Could not read this ID. Try again.");
    } finally {
      setInstruction("");
      transitioning.current = false;
      setPending("");
    }
  }

  const enter = useCallback(async () => {
    if (transitioning.current || !ready) return;
    transitioning.current = true;
    setError("");
    setPending("Checking your setup…");
    try {
      try {
        await enterFullScreen();
      } catch {
        setError("Your browser couldn’t enter full screen. Check your browser permissions or use an approved desktop browser that supports it.");
        return;
      }
      await inFlight.current;
      const queued = pendingImage.current ?? readPending();
      if (queued) {
        await send(queued);
        clearPending(queued.incident.id);
      }
      const result = await request<{ session: Session; pass?: string }>(sid + "/proctor/ready", {
        method: "POST", access,
        data: { ...browserCheck(), consent, lighting_ok: checks.bright, mic_ok: mic, vision_ok: scanReady,
          single_display: !extended, extensions_checked: confirmed,
          ...(setup ? {
            ...photos, room_checked: true, selfie: identity.selfie, id_photo: identity.idPhoto,
            face_distance: identity.distance ?? null, liveness: Boolean(identity.liveness), id_name_match: Boolean(identity.nameMatch),
          } : {}) },
        signal: AbortSignal.timeout(15_000),
      });
      if (!result.pass && result.session.proctor?.identity === "review") {
        // Uploaded and waiting for approval. Leave full screen until the test can start.
        if (document.fullscreenElement) void document.exitFullscreen().catch(() => {});
      }
      if (result.pass) {
        setPhotos({room:"", desk:""});
        setIdentity(last => ({ liveness: last.liveness }));
      }
      lastPass.current = result.pass || "";
      recheck.current = !result.pass;
      setPass(result.pass || "");
      setNotice("");
      receive.current(result.session);
      if (document.hidden) flag("tab_hidden", undefined, true);
      else if (result.pass && (!document.fullscreenElement || !document.hasFocus())) flag("window_left");
    } catch (failure) {
      setError(failure instanceof RequestError ? failure.message : "The server check was interrupted. Try again from this tab.");
    } finally {
      transitioning.current = false;
      setPending("");
    }
  }, [access, browserCheck, checks, clearPending, consent, confirmed, extended, flag, identity, mic, photos, ready, readPending, scanReady, send, setup, sid]);

  useEffect(() => {
    if (!monitoredAttempt) return;
    let exitTimer: number | undefined;
    function changed() {
      window.clearTimeout(exitTimer);
      if (!document.hasFocus() || !document.fullscreenElement) {
        exitTimer = window.setTimeout(() => {
          if (document.hidden) flag("tab_hidden", undefined, true);
          else if (!document.hasFocus() || !document.fullscreenElement) flag("window_left");
        }, 1200);
      }
    }
    function visibilityChanged() {
      if (document.hidden) {
        window.clearTimeout(exitTimer);
        flag("tab_hidden", undefined, true);
      } else changed();
    }
    function leaving() { flag(document.hidden ? "tab_hidden" : "window_left", undefined, true); }
    function inspectorShortcut(event: KeyboardEvent) {
      if (recheck.current || !lastPass.current || !event.isTrusted || !isDeveloperToolsShortcut(event)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!event.repeat) flag("devtools_shortcut");
    }
    document.addEventListener("fullscreenchange", changed);
    document.addEventListener("visibilitychange", visibilityChanged);
    window.addEventListener("pagehide", leaving);
    window.addEventListener("blur", changed);
    window.addEventListener("focus", changed);
    window.addEventListener("keydown", inspectorShortcut, true);
    return () => {
      window.clearTimeout(exitTimer);
      document.removeEventListener("fullscreenchange", changed);
      document.removeEventListener("visibilitychange", visibilityChanged);
      window.removeEventListener("pagehide", leaving);
      window.removeEventListener("blur", changed);
      window.removeEventListener("focus", changed);
      window.removeEventListener("keydown", inspectorShortcut, true);
    };
  }, [flag, monitoredAttempt]);

  useEffect(() => {
    if (!monitoredAttempt) return;
    const canvas = document.createElement("canvas");
    canvas.width = 32;
    canvas.height = 24;
    let edges: number[] = [];
    let lost = 0;
    let dark = 0;
    let movement = 0;
    let ticks = 0;
    const check = () => {
      const extra = (window.screen as Screen & {isExtended?: boolean}).isExtended;
      setExtended(extra);
      if (extra) flag("extra_display");
      const source = video.current;
      const camera = browserCheck().camera;
      if (!camera || !source) {
        setChecks(emptyChecks);
        if (++lost >= 3) flag("camera_lost");
        return;
      }
      lost = 0;
      const quality = cameraChecks(source, canvas, edges);
      if (!quality) return;
      edges = quality.edges;
      setChecks({ camera, bright: quality.bright, steady: quality.steady });
      dark = quality.bright ? 0 : dark + 1;
      movement = quality.steady ? 0 : movement + 1;
      if (dark >= 6) flag("lighting");
      if (movement >= 5) flag("background");
      if (!recheck.current && ++ticks % 3 === 0) cachedFrame.current = snapshot(source) || cachedFrame.current;
    };
    const timer = window.setInterval(check, 1100);
    return () => window.clearInterval(timer);
  }, [browserCheck, flag, monitoredAttempt]);

  // Heartbeats renew the proctor pass and hold this browser's claim on the attempt. They also
  // run while paused, so a paused attempt cannot be taken over from another device.
  useEffect(() => {
    if (!monitoredAttempt || !proctorState || proctorState === "setup" || elsewhere) return;
    let busy = false;
    let cancelled = false;
    let failures = 0;
    async function heartbeat() {
      if (busy || !navigator.onLine) return;
      const checks = browserCheck();
      const active = !recheck.current && Boolean(lastPass.current);
      if (active && (!checks.visible || !checks.fullscreen || !checks.camera)) return;
      busy = true;
      try {
        const result = await request<{ pass: string }>(sid + "/proctor/heartbeat", {
          method: "POST", access, data: checks, proctor: lastPass.current,
          signal: AbortSignal.timeout(9000),
        });
        failures = 0;
        if (offlineSince.current) cameOnline();
        if (!cancelled && !recheck.current) {
          lastPass.current = result.pass;
          setPass(result.pass);
        }
      } catch (failure) {
        if (failure instanceof RequestError && failure.status) {
          failures = 0;
          if (offlineSince.current) cameOnline();
          if (!cancelled && active && failure.status === 423) {
            recheck.current = true;
            setPass("");
            setNotice(failure.message || "Recheck your setup to continue.");
          }
        } else if (++failures >= 2) {
          // The browser may still report online while the network is unreachable.
          wentOffline();
        }
      } finally {
        busy = false;
      }
    }
    // 8 to 12 seconds apart, so candidates who started together do not reach the server in step.
    let timer: number | undefined;
    const schedule = () => {
      timer = window.setTimeout(() => { void heartbeat().finally(() => { if (!cancelled) schedule(); }); },
        8000 + Math.random() * 4000);
    };
    schedule();
    window.addEventListener("online", heartbeat);
    return () => { cancelled = true; window.clearTimeout(timer); window.removeEventListener("online", heartbeat); };
  }, [access, browserCheck, cameOnline, elsewhere, monitoredAttempt, proctorState, sid, wentOffline]);

  const recordTyping = (characters: number) => {
    if (!monitoredAttempt || characters <= 0) return;
    const now = performance.now();
    typing.current = [...typing.current.filter(row => row.at >= now - 2400), { count: characters, at: now }];
    const total = typing.current.reduce((sum, row) => sum + row.count, 0);
    const elapsed = Math.round(now - typing.current[0].at);
    if (total >= 70 && elapsed >= 150) flag("typing_burst", { characters: total, milliseconds: elapsed });
  };

  return {
    ready, nextStep, scanReady, confirmed, confirm, micLevel, mic, extended, photos, inspect, unsaved, guarded, pass,
    checks, face, scene, setVideo, enableCamera, consent, setConsent, pending, error, notice, enter, flag, recordTyping,
    screenShared, shareScreen, identity, registerFace, captureId, instruction, offline, elsewhere,
  };
}

export function AssessmentProctor({
  proctor, status, timedOut, remaining,
}: {
  proctor: ReturnType<typeof useAssessmentProctor>;
  status: ProctorStatus;
  timedOut: boolean;
  remaining: string;
}) {
  const [dismissedIncident, dismissIncident] = useState("");
  const [opened, setOpened] = useState(0);
  const opens = status.start_opens ?? 0;
  const waiting = opens > Math.max(opened, status.server_now ?? 0);
  useEffect(() => {
    if (!waiting || !status.server_now) return;
    const timer = window.setTimeout(() => setOpened(opens), (opens - status.server_now) * 1000);
    return () => window.clearTimeout(timer);
  }, [opens, status.server_now, waiting]);
  const localTime = (seconds: number) => new Date(seconds * 1000).toLocaleString(undefined, {
    day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZoneName: "short",
  });
  const checking = proctor.guarded;
  // Staff-only diagnostic: add ?proctordebug=1 to the URL to see live detector output.
  const [debugReadout] = useState(() => typeof window !== "undefined" &&
    new URLSearchParams(window.location.search).get("proctordebug") === "1");
  const setup = status.state === "setup";
  const incident = status.last_incident;
  const showIncident = incident && incident.id !== dismissedIncident;
  const warningsLeft = status.warnings_left ?? Math.max(0, status.flag_limit - status.flags);
  const finalWarning = status.flags >= status.flag_limit;
  const identity = proctor.identity;
  // Nothing is uploaded until the candidate starts, so never imply they must wait for a reviewer here.
  const idIssue = identity.distance === undefined ? "" :
    identity.distance > 0.5 ? "the photo on your ID didn’t clearly match your face"
    : !identity.nameMatch ? "your name on the ID wasn’t readable" : "";
  const idVerdict = identity.distance === undefined ? "" :
    !idIssue ? "ID matches your face · verified"
    : `ID captured · ${idIssue}. You can continue and start; an organizer will confirm your ID. ` +
      "Retake it closer, flat and without glare to verify it now.";
  const faceFeedback = proctor.face === "multiple" ? "Keep one person in view"
    : proctor.face === "adjust" ? "Move closer and center your face"
    : proctor.face === "missing" ? "Face out of frame"
    : proctor.face === "turned" ? "Face the assessment screen"
    : proctor.face === "positioned" ? "Face centered" : "Center your face in the guide";
  if (proctor.elsewhere) {
    return (
      <section className="proctor-check" aria-label="Assessment integrity">
        <div className="proctor-detail">
          <span className="proctor-eyebrow"><ShieldCheck size={17} /> Already open</span>
          <h1>This assessment is open in another tab</h1>
          <p>Each attempt runs in one browser tab only. Close this tab and continue in the original one.
            Opening the attempt twice has been recorded.</p>
        </div>
      </section>
    );
  }
  return (
    <section className={checking ? "proctor-check" : "proctor-strip"} aria-label="Assessment integrity">
      <div className="proctor-preview">
      <div className="proctor-camera">
        <video ref={proctor.setVideo} autoPlay playsInline muted aria-label="Your live camera preview" />
        {proctor.checks.camera ? <span className="proctor-frame" aria-hidden="true" /> : <CheckBuddy />}
        {proctor.instruction && <p className="proctor-instruction" role="status">{proctor.instruction}</p>}
      </div>
            {setup && status.identity === "review" && <p className="proctor-waiting" role="status">
              Your photos and ID were sent. An organizer is confirming your ID. Keep this page open; your timer starts only after approval.</p>}
            {setup && status.identity === "approved" && <p className="proctor-waiting" role="status" data-ok="true">
              Your ID was confirmed. Select “Enter full screen and start” when you are ready.</p>}
            {setup && !status.identity && proctor.checks.camera && proctor.consent && proctor.screenShared && <div className="room-photos">
              <p>Register your face and photo ID, then take two current photos without people. Clear phones, notes, calendars and loose items.</p>
              <div>
                {identity.selfie && <img alt="Registered face" src={"data:image/jpeg;base64," + identity.selfie} />}
                <strong><ScanFace size={15} /> Face {identity.selfie && "✓"}</strong>
                <button type="button" disabled={!proctor.scanReady || !!proctor.pending} onClick={() => void proctor.registerFace()}>
                  {identity.selfie ? "Register again" : "Register face"}
                </button>
              </div>
              <div>
                {identity.idPhoto && <img alt="Photo ID" src={"data:image/jpeg;base64," + identity.idPhoto} />}
                <strong><IdCard size={15} /> Photo ID {identity.idPhoto && "✓"}</strong>
                {idVerdict && <small>{idVerdict}</small>}
                <button type="button" disabled={!identity.selfie || !!proctor.pending} onClick={() => void proctor.captureId()}>{identity.idPhoto ? "Retake" : "Capture"}</button>
                <label>Upload<input type="file" aria-label="Upload photo ID" accept="image/jpeg,image/png,image/webp" disabled={!identity.selfie || !!proctor.pending}
                  onChange={e => { const file = e.target.files?.[0]; if (file) void proctor.captureId(file); e.target.value = ""; }} /></label>
              </div>
              {(["room","desk"] as const).map(part => <div key={part}>
                {proctor.photos[part] && <img alt={part + " preview"} src={"data:image/jpeg;base64," + proctor.photos[part]} />}
                <strong>{part === "room" ? "Room" : "Desk"} {proctor.photos[part] && "✓"}</strong>
                <button type="button" disabled={!proctor.scanReady || !identity.idPhoto || !!proctor.pending} onClick={() => proctor.inspect(part)}>{proctor.photos[part] ? "Retake" : "Capture"}</button>
                <label>Upload<input type="file" aria-label={"Upload " + part} accept="image/jpeg,image/png,image/webp" disabled={!proctor.scanReady || !identity.idPhoto || !!proctor.pending}
                  onChange={e => { const file = e.target.files?.[0]; if (file) void proctor.inspect(part, file); e.target.value = ""; }} /></label>
              </div>)}
            </div>}
      </div>
      <div className="proctor-detail">
        {checking ? (
          <>
            <span className="proctor-eyebrow"><ShieldCheck size={17} /> {setup ? "System check" : "Assessment paused"}</span>
            <h1>{setup ? "Get your setup ready" : "Return to the assessment"}</h1>
            <p>{setup
              ? "Use a desktop browser. Check your devices, share your screen, verify your identity and show your room and desk. Your timer starts in full screen."
              : proctor.notice || status.reason || "The timer continues. Confirm your camera, microphone, screen sharing and full screen to resume."}</p>
            {setup && status.window_closes && <p>All work stops at {localTime(status.window_closes)}, even if you start late.</p>}
            {setup && opens > 0 && status.start_closes && (
              <p role="status">{waiting ? `The assessment opens ${localTime(opens)}. ` : ""}
                Start before {localTime(status.start_closes)} to get the full {status.minutes} minutes.
              </p>
            )}
            {!setup && <p role="timer" aria-label="Time remaining">{remaining} remaining</p>}
          </>
        ) : <strong><ShieldCheck size={16} /> Proctored · camera, microphone and screen monitored live</strong>}
        {proctor.offline && (
          <p className="proctor-offline" role="alert"><WifiOff size={15} /> Connection lost. Your work is kept on this device and will sync when you reconnect. Stay on this page.</p>
        )}
        {!!proctor.unsaved && <p role="alert">Integrity notice pending. Reconnect and keep this tab open while we retry.</p>}
        <ul className="proctor-checks" aria-label="Live checks">
          <li data-ok={proctor.checks.camera}><Camera size={15} /> {proctor.checks.camera ? "Camera live" : "Camera off"}</li>
          <li data-ok={proctor.mic}><Mic size={15} /> {proctor.mic ? "Microphone on" : "Microphone check required"}</li>
          <li data-ok={proctor.screenShared}><MonitorUp size={15} /> {proctor.screenShared ? "Screen shared" : "Screen not shared"}</li>
          {checking && (
            <li data-ok={proctor.extended === false || (!proctor.extended && proctor.confirmed)}>{proctor.extended ? "Disconnect extra display" : proctor.extended === false ? "Single display" : "Single display · self-check"}</li>
          )}
          {proctor.checks.camera && (
            <>
              <li data-ok={proctor.checks.bright}>{proctor.checks.bright ? "Lighting looks good" : "Face a light and avoid a bright window behind you"}</li>
              <li data-ok={proctor.checks.steady}>{proctor.checks.steady ? "Background stable" : "Movement in background"}</li>
              <li data-ok={proctor.face === "positioned"}>{faceFeedback}</li>
              {proctor.scene.phone && <li data-ok={false}>Phone detected · put it away</li>}
              {proctor.scene.material && <li>Possible reading material in view</li>}
              {proctor.scene.loading && <li>Preparing local camera checks…</li>}
              {debugReadout && <li className="proctor-debug">Detector · phone {Math.round((proctor.scene.phoneScore ?? 0) * 100)}% · {proctor.scene.latency ?? "–"} ms/frame</li>}
              {proctor.scene.unavailable && <li>Checks unavailable · enable graphics acceleration, reconnect or try another browser</li>}
            </>
          )}
        </ul>
        <p className="proctor-counts" data-final={finalWarning}>
          {status.flags === 0 ? "No warnings" : `Warning ${Math.min(status.flags, status.flag_limit)} of ${status.flag_limit}`}
          {" · "}{warningsLeft} {warningsLeft === 1 ? "warning" : "warnings"} left
        </p>
        {showIncident && (
          <div className="proctor-incident" data-counted={incident.counted}>
            <div className="proctor-incident-message" role="alert">
              <CircleAlert size={17} aria-hidden="true" />
              <div>
                <strong>{incident.counted ? `Warning ${incident.warning ?? status.flags} of ${status.flag_limit}` : "Logged for reviewer"}</strong>
                <p>{incident.label}. {incidentGuidance[incident.kind]}</p>
              </div>
            </div>
            <button className="icon-btn" type="button" aria-label="Dismiss integrity notice" onClick={() => dismissIncident(incident.id)}>
              <X size={16} />
            </button>
          </div>
        )}
        {finalWarning && (
          <p className="proctor-last-chance" role="alert">Final warning. The next violation ends your assessment.</p>
        )}
        {checking && (
          <>
            {setup && <p className="check-policy">You can receive {status.flag_limit} warnings. The next violation after that ends your attempt. Leaving full screen, switching tabs, a phone or another person in view, leaving the camera, turning off your camera or microphone, stopping screen sharing, pasting text, or opening the assessment elsewhere each count. Reviewers can remove a warning they find was a false alarm. Contact the organizer if you need an alternative.</p>}
            {setup && (
              <label className="proctor-consent">
                <input type="checkbox" checked={proctor.consent} onChange={(event) => proctor.setConsent(event.target.checked)} />
                <span>I agree to monitoring for this assessment. My camera is checked on this device for people, phones and notes, and my face is compared with my registration; face measurements never leave my device. My microphone is analysed for sustained noise and is never recorded. I share my entire screen. {status.live_frame_seconds ? "During the assessment, organizers can watch a low-resolution image of my screen and camera that refreshes every few seconds; these live images are not saved." : "My screen is not recorded."} Reviewers can access my registration face photo, photo ID, setup photos, incident stills and up to 3 seconds of silent video per incident for {status.retention_days} days, after which they are deleted. I’ll remove private items before capture.</span>
              </label>
            )}
            <label className="proctor-consent">
              <input type="checkbox" checked={proctor.confirmed} onChange={e => proctor.confirm(e.target.checked)} />
              <span>I’m using one display. I closed other apps and disabled unapproved extensions, including writing assistants. Websites can’t verify every extension.</span>
            </label>
            {proctor.pending?.startsWith("Say") && <meter aria-label="Microphone level" value={proctor.micLevel} min={0} max={1} />}
            {proctor.nextStep && !proctor.pending && !proctor.error &&
              <p role="status"><strong>Next step</strong> · {proctor.nextStep}</p>}
            <ErrorBox error={proctor.error} />
            <div className="proctor-actions">
              <button className="studio-btn quiet" type="button" disabled={!proctor.consent || !!proctor.pending} onClick={proctor.enableCamera}>
                <Camera size={16} /> {proctor.checks.camera ? "Reconnect devices" : "Check camera and mic"}
              </button>
              <button className="studio-btn quiet" type="button" disabled={!proctor.consent || !proctor.checks.camera || !!proctor.pending} onClick={() => void proctor.shareScreen()}>
                <MonitorUp size={16} /> {proctor.screenShared ? "Share again" : "Share entire screen"}
              </button>
              <button className="studio-btn accent" type="button" disabled={waiting || !proctor.ready || timedOut || !!proctor.pending} onClick={proctor.enter}>
                {setup ? <Check size={16} /> : <Expand size={16} />} {waiting ? "Waiting for opening" : setup ? "Enter full screen and start" : "Re-enter full screen"}
              </button>
              {proctor.pending && <DoodleLoading label={proctor.pending} />}
            </div>
          </>
        )}
      </div>
    </section>
  );
}
