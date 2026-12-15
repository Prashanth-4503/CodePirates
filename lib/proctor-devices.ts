import { Episode } from "./proctor-signals";

/**
 * Asks for the entire screen. Browsers that report the shared surface must report "monitor";
 * a window or tab share is stopped and refused.
 */
export async function requestScreenShare(): Promise<MediaStream> {
  if (!navigator.mediaDevices?.getDisplayMedia) {
    throw new Error("This browser can't share your screen. Use a recent Chrome, Edge or Firefox on a computer.");
  }
  const options = {
    video: { displaySurface: "monitor", frameRate: { ideal: 1, max: 5 } },
    audio: false,
    monitorTypeSurfaces: "include",
    selfBrowserSurface: "exclude",
    surfaceSwitching: "exclude",
  } as DisplayMediaStreamOptions;
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getDisplayMedia(options);
  } catch {
    throw new Error("Screen sharing is required. Choose “Entire screen” and select Share.");
  }
  const track = stream.getVideoTracks()[0];
  const surface = (track?.getSettings() as MediaTrackSettings & { displaySurface?: string }).displaySurface;
  // Browsers that do not report the surface: an entire-screen share matches the screen size.
  const size = track?.getSettings();
  const wholeScreen = surface ? surface === "monitor"
    : Boolean(size?.width && size.width >= window.screen.width * 0.9);
  if (!track || !wholeScreen) {
    stream.getTracks().forEach((item) => item.stop());
    throw new Error("Share your entire screen, not a single window or tab.");
  }
  return stream;
}

export function trackLive(track?: MediaStreamTrack | null) {
  return Boolean(track && track.readyState === "live" && track.enabled && !track.muted);
}

/**
 * Calls `lost` once when a track ends, or stays muted longer than `grace` milliseconds.
 * Returns a function that detaches the listeners.
 */
export function watchTrack(track: MediaStreamTrack, lost: () => void, grace = 2000) {
  let timer: number | undefined;
  let fired = false;
  const fire = () => {
    if (fired) return;
    fired = true;
    lost();
  };
  const ended = () => fire();
  const muted = () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => { if (track.muted || track.readyState !== "live") fire(); }, grace);
  };
  // A track that recovers can be lost again later; watch for the next loss too.
  const unmuted = () => { window.clearTimeout(timer); fired = false; };
  track.addEventListener("ended", ended);
  track.addEventListener("mute", muted);
  track.addEventListener("unmute", unmuted);
  return () => {
    window.clearTimeout(timer);
    track.removeEventListener("ended", ended);
    track.removeEventListener("mute", muted);
    track.removeEventListener("unmute", unmuted);
  };
}

// About -34 dBFS: ordinary speech near a laptop mic. Keyboard clicks are short and do not
// fill enough of the window to count as sustained noise.
const NOISE_RMS = 0.02;
const SAMPLE_MS = 250;

export type MicrophoneMonitor = { stop: () => void; level: () => number };

/**
 * Keeps the microphone open during the assessment. Reports a lost microphone when the track
 * ends, is muted, or produces exact digital silence; reports sustained voices or noise as a
 * review-only signal. Audio is analysed in memory only and never recorded or uploaded.
 */
export function monitorMicrophone(stream: MediaStream, handlers: {
  lost: () => void;
  noise: (details: { since: number; milliseconds: number }) => void;
}): MicrophoneMonitor {
  const track = stream.getAudioTracks()[0];
  if (!track) {
    handlers.lost();
    return { stop: () => {}, level: () => 0 };
  }
  const audio = new AudioContext();
  void audio.resume().catch(() => {});
  const analyser = audio.createAnalyser();
  analyser.fftSize = 2048;
  const source = audio.createMediaStreamSource(new MediaStream([track]));
  source.connect(analyser);
  const samples = new Float32Array(analyser.fftSize);
  const noise = new Episode({ confirmMs: 4000, clear: 12 });
  let silentSince = 0;
  let level = 0;
  let lostReported = false;
  const lost = () => {
    if (lostReported) return;
    lostReported = true;
    handlers.lost();
  };
  const detach = watchTrack(track, lost);
  const timer = window.setInterval(() => {
    if (track.readyState !== "live" || !track.enabled) {
      lost();
      return;
    }
    // A suspended context (browser autoplay policy) reads as pure silence. Judging it would
    // report a working microphone as muted, so wait until audio is actually flowing.
    if (audio.state !== "running") {
      silentSince = 0;
      void audio.resume().catch(() => {});
      return;
    }
    analyser.getFloatTimeDomainData(samples);
    let sum = 0;
    let peak = 0;
    for (const value of samples) {
      sum += value * value;
      peak = Math.max(peak, Math.abs(value));
    }
    const rms = Math.sqrt(sum / samples.length);
    level = Math.min(1, rms * 25);
    const now = Date.now();
    // Noise gates (Krisp, NVIDIA Broadcast, many headsets) output exact silence while the
    // candidate is quiet, so silence is never treated as a lost microphone. Only an ended,
    // muted or disabled track is.
    silentSince = peak === 0 ? silentSince || now : 0;
    const loud = noise.observe(rms >= NOISE_RMS, now);
    if (loud) handlers.noise({ since: loud.since, milliseconds: now - loud.since });
  }, SAMPLE_MS);
  return {
    level: () => level,
    stop: () => {
      window.clearInterval(timer);
      detach();
      source.disconnect();
      void audio.close().catch(() => {});
    },
  };
}
