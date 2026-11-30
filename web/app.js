const el = id => document.getElementById(id);
const fragment = location.hash.slice(1);
if (/^[A-Za-z0-9_-]{43}$/.test(fragment)) {
  sessionStorage.setItem("relay-dashboard", fragment);
  history.replaceState(null, "", "/");
}
const authorization = sessionStorage.getItem("relay-dashboard");
let selected = "lan";
let editing = false;
let ended = false;
let latest;
let share;
let pickingScreen = false;
let changingInput = false;

function notice(message = "") {
  el("notice").textContent = message;
  el("notice").hidden = !message;
}

async function request(path, data) {
  const headers = { Authorization: "Bearer " + authorization };
  if (data) headers["Content-Type"] = "application/json";
  const response = await fetch("/api/" + path, {
    headers, method: data ? "POST" : "GET", body: data ? JSON.stringify(data) : undefined,
  });
  const value = await response.json();
  if (!response.ok) {
    const error = new Error(value.error || "Relay could not finish this action.");
    error.status = response.status;
    throw error;
  }
  return value;
}

function countdown(seconds) {
  return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
}

function renderCompatibility(state) {
  const compat = state.compatibility;
  el("compatibility").hidden = !compat;
  if (!compat) return;
  el("compat-session").textContent = compat.sessionLabel || "Desktop";
  const labels = {
    available: "Controls ready",
    partial: "Partial controls",
    inconclusive: "Controls unverified",
    unavailable: "View-only",
  };
  el("compat-controls").textContent = labels[compat.controls] || "Checking";
  el("compat-controls").setAttribute("data-tone", compat.controls === "available" ? "ok" : "warn");
  el("compat-summary").textContent = compat.summary || "";
  const problems = Array.isArray(compat.problems) ? compat.problems : [];
  const lines = problems.map(problem => problem.title + ": " + problem.detail);
  if (compat.lanAvailable === false) {
    lines.push("Same Wi-Fi unavailable: Relay could not start a listener on a private IPv4 address. Use Over the internet to pair.");
  }
  el("compat-problems").textContent = lines.join("\n");
  el("compat-problems").hidden = lines.length === 0;
}

function render() {
  const state = latest;
  if (!state) return;
  el("computer").textContent = state.computer;
  renderCompatibility(state);
  const occupied = Boolean(state.pending || state.connected);
  el("session").hidden = !occupied;
  el("methods").hidden = occupied;
  el("screen-panel").hidden = !state.connected;
  if (share && share.sessionId !== state.sessionId) stopShare();
  renderInput();
  if (occupied) {
    el("session-title").textContent = state.pending ? "Approve this phone?" : "Phone paired";
    el("session-device").textContent = state.pending
      ? state.pending.device + " · " + state.pending.connection : state.connected;
    el("approve").hidden = !state.pending;
    el("decline").hidden = !state.pending;
    el("disconnect").hidden = !state.connected;
  }
  el("lan").hidden = selected !== "lan";
  el("internet").hidden = selected !== "internet";
  el("lan-tab").setAttribute("aria-pressed", selected === "lan");
  el("internet-tab").setAttribute("aria-pressed", selected === "internet");
  el("address").textContent = state.address || "Unavailable";
  el("identity").textContent = state.computerId;
  el("code").textContent = state.code || "—";
  if (state.qr && el("qr").getAttribute("src") !== state.qr) el("qr").src = state.qr;
  if (!state.qr) el("qr").removeAttribute("src");
  el("qr").hidden = !state.qr;
  el("qr-empty").hidden = Boolean(state.qr);
  el("qr-empty").textContent = state.address ? "Generate a new pairing code." : "Same Wi-Fi pairing unavailable.";
  el("code-status").textContent = state.code ? "Expires in " + countdown(state.seconds)
    : state.address ? "A new code is needed." : "Try internet pairing.";
  el("refresh").disabled = !state.address;
  document.querySelectorAll("[data-copy]").forEach(button => {
    button.disabled = button.dataset.copy === "code" ? !state.code
      : button.dataset.copy === "address" && !state.address;
  });

  const showSetup = !state.relay || editing;
  el("relay-form").hidden = !showSetup;
  el("invitation").hidden = showSetup;
  el("relay-origin").textContent = state.relay ? "Relay Internet" : "";
  const { state: phase, seconds } = state.invite;
  const descriptions = {
    idle: "Create an invitation to share with the phone you want to pair.",
    starting: "Connecting to the relay…",
    ready: "The invitation is ready. It expires in " + countdown(seconds) + ".",
    attached: "A phone opened the invitation. Wait for its pairing request.",
    failed: "Could not connect to the relay. Check the address and token.",
    closed: "The invitation was cancelled.",
    expired: "The invitation expired. Create a new one.",
    ended: "The connection ended. Create a new invitation to pair again.",
  };
  el("invite-status").textContent = phase === "failed" && state.invite.error ? state.invite.error : descriptions[phase];
  el("create").hidden = ["starting", "ready", "attached"].includes(phase);
  el("copy-invite").hidden = phase !== "ready";
  el("cancel-invite").hidden = el("create").hidden;
  if (phase !== "ready") {
    el("invite-text").hidden = true;
    el("invite-text").value = "";
  }
}

function renderInput() {
  const input = latest?.input;
  const active = Boolean(share && input);
  el("input-panel").hidden = !active;
  if (!active) return;
  const enabled = input.state === "enabled";
  const starting = input.state === "starting";
  const unavailable = input.state === "unavailable";
  el("enable-input").hidden = !latest.inputClient || enabled || starting || unavailable;
  el("enable-input").disabled = changingInput || !latest.inputReady;
  el("disable-input").hidden = !enabled && !starting;
  el("disable-input").disabled = changingInput;
  const capabilities = [input.pointer && "touchpad", input.keyboard && "keyboard"].filter(Boolean).join(" and ");
  const descriptions = {
    enabled: "Remote control active: the paired phone can use the " + capabilities + ".",
    starting: "Starting remote controls…",
    disabled: input.platform === "Wayland"
      ? "Remote control is off. Enable controls, then approve remote interaction in your desktop’s permission dialog."
      : input.platform === "Windows"
        ? "Remote control is off. Enable controls to let the paired phone use the touchpad and keyboard in the active Windows app, not just the shared window."
        : "Remote control is off. Enable controls to let the paired phone use the touchpad and keyboard.",
  };
  el("input-status").textContent = !latest.inputClient ? "Update Relay on the paired phone to use remote controls."
    : input.message ? (unavailable || input.state === "failed" ? "Remote control: " + input.message : input.message)
    : descriptions[input.state] || "";
}

async function changeInput(enable) {
  if (!share || changingInput) return;
  share.autoInput = false;
  changingInput = true;
  renderInput();
  try {
    await action(enable ? "input/enable" : "input/disable", { key: share.key });
  } finally {
    changingInput = false;
    renderInput();
  }
}
el("enable-input").onclick = () => changeInput(true);
el("disable-input").onclick = () => changeInput(false);

function startRtc(current) {
  if (!current || current.rtc || share !== current || !latest?.rtcClient || typeof RTCPeerConnection !== "function" || typeof RelayRtc !== "function") return;
  current.rtc = new RelayRtc(current, request, label => {
    if (share === current) screenControls("Your screen is visible on your paired phone. " + label + ".");
  });
  current.rtc.start();
}

async function refresh() {
  latest = await request("state");
  render();
  startRtc(share);
  // One attempt per share; denial or Disable controls must never trigger a prompt loop.
  if (share?.autoInput && latest.inputReady && latest.inputClient && latest.input?.state === "disabled") {
    changeInput(true);
  }
}

async function poll() {
  if (ended) return;
  try {
    await refresh();
  } catch {
    stopShare();
    notice("Relay Desktop is unavailable. Open Relay Desktop to start again.");
    el("methods").hidden = true;
    el("session").hidden = true;
    el("screen-panel").hidden = true;
  }
  if (!ended) setTimeout(poll, 1000);
}

async function action(name, data = {}) {
  try {
    notice();
    const response = await request(name, data);
    if (name !== "stop") await refresh();
    return response;
  } catch (error) {
    notice(error.message);
    return null;
  }
}

async function copy(value, label) {
  await navigator.clipboard.writeText(value);
  notice(label + " copied.");
}

el("lan-tab").onclick = () => { selected = "lan"; render(); };
el("internet-tab").onclick = () => { selected = "internet"; render(); };
el("refresh").onclick = () => action("refresh");
el("approve").onclick = () => {
  const id = latest.pending?.id;
  if (!id || pickingScreen) return;
  // Start capture in this click handler, before waiting for the approval request.
  return startShare(id, action("approve", { id }));
};
el("decline").onclick = () => action("decline", { id: latest.pending?.id });
el("disconnect").onclick = () => action("disconnect");
el("create").onclick = () => action("create-invite");
el("cancel-invite").onclick = () => action("cancel-invite");
el("settings").onclick = () => {
  editing = true;
  el("relay-address").value = latest.relay;
  render();
  el("relay-token").focus();
};
el("relay-form").onsubmit = async event => {
  event.preventDefault();
  if (await action("configure", { address: el("relay-address").value, token: el("relay-token").value })) {
    editing = false;
    el("relay-token").value = "";
    render();
  }
};
el("copy-invite").onclick = async () => {
  const response = await action("read-invite");
  if (!response) return;
  try {
    await copy(response.invitation, "Invitation");
  } catch {
    const field = el("invite-text");
    field.value = response.invitation;
    field.hidden = false;
    field.select();
    notice("Copy the invitation from the selected text.");
  }
};
document.querySelectorAll("[data-copy]").forEach(button => {
  button.onclick = async () => {
    try {
      await copy(el(button.dataset.copy).textContent, button.getAttribute("aria-label").slice(5));
    } catch {
      notice("Select the value and copy it with Ctrl+C.");
    }
  };
});
el("stop").onclick = async () => {
  stopShare();
  if (!await action("stop")) return;
  ended = true;
  sessionStorage.removeItem("relay-dashboard");
  el("methods").hidden = true;
  el("session").hidden = true;
  el("screen-panel").hidden = true;
  el("stop").hidden = true;
  notice("Relay Desktop is closed. Open it again to continue.");
};

function screenControls(message) {
  el("screen-status").textContent = message;
  el("start-screen").hidden = Boolean(share);
  el("start-screen").disabled = pickingScreen;
  el("stop-screen").hidden = !share;
  renderInput();
}

function stopShare(message = "Choose a screen or window to view on your phone.") {
  const current = share;
  if (!current) return;
  share = undefined;
  current.rtc?.close();
  current.stopFrames?.();
  current.stream.getTracks().forEach(track => track.stop());
  if (current.video) {
    current.video.srcObject = null;
    current.video.remove();
  }
  request("screen/stop", { key: current.key }).catch(() => {});
  screenControls(message);
}

let cachedH264Codec;
async function detectH264Codec() {
  if (cachedH264Codec !== undefined) return cachedH264Codec;
  if (typeof VideoEncoder !== "function") return (cachedH264Codec = null);
  for (const codec of ["avc1.42001f", "avc1.42E01F"]) {
    try {
      const check = await VideoEncoder.isConfigSupported({
        codec, width: 1280, height: 720, bitrate: 1_200_000, framerate: 30,
        latencyMode: "realtime", avc: { format: "annexb" },
      });
      if (check.supported) return (cachedH264Codec = codec);
    } catch {}
  }
  return (cachedH264Codec = null);
}

function sendFrames(current, initialCodec, h264Codec) {
  const track = current.stream.getVideoTracks()[0];
  const { video } = current;
  const useProcessor = typeof MediaStreamTrackProcessor === "function";
  const canvas = typeof OffscreenCanvas === "function" ? new OffscreenCanvas(1, 1) : document.createElement("canvas");
  const context = canvas.getContext("2d", { alpha: false, desynchronized: true });
  const TIERS = [960, 800, 640, 480];

  let activeCodec = initialCodec === "h264" && h264Codec ? "h264" : "jpeg";
  let interval = activeCodec === "h264" ? 33 : 50;
  let uploadLimit = 32000;
  let targetBitrate = 1_200_000;
  let forceKeyframe = true;
  let lastUploadAt = 0;
  let lastLeaseAt = performance.now();
  let busy = false;
  let stopped = false;

  let encoder = null;
  let encW = 0;
  let encH = 0;
  let encBitrate = 0;
  let framesSinceKey = 0;
  let h264Outbox = [];
  let drainingH264 = false;

  let reader = null;
  let latestFrame = null;
  let worker = null;
  let fallbackTimer = null;
  let lastJpegQuality = 0.56;
  let hasNewVideoFrame = true;
  let videoCallback;

  async function uploadBinary(mime, body, extra = {}) {
    const settings = track.getSettings();
    const headers = {
      Authorization: "Bearer " + authorization,
      "Content-Type": mime,
      "X-Relay-Key": current.key,
      ...extra,
    };
    if (settings.displaySurface) headers["X-Relay-Surface"] = settings.displaySurface;
    if (settings.width) headers["X-Relay-Width"] = String(Math.round(settings.width));
    if (settings.height) headers["X-Relay-Height"] = String(Math.round(settings.height));
    const response = await fetch("/api/screen/frame", { method: "POST", headers, body });
    const value = await response.json();
    if (!response.ok) throw new Error(value.error || "Relay could not finish this action.");
    lastLeaseAt = performance.now();
    return value;
  }

  function applyFeedback(response) {
    interval = Math.max(33, Math.min(400, response.interval || 50));
    if (Number.isFinite(response.maxFrameBytes)) {
      uploadLimit = Math.max(8000, Math.min(70500, response.maxFrameBytes));
    }
    if (Number.isFinite(response.bitrate)) {
      targetBitrate = Math.max(350_000, Math.min(2_500_000, response.bitrate));
    }
    if (response.keyframe) forceKeyframe = true;
    if (response.codec === "jpeg" && activeCodec !== "jpeg") {
      activeCodec = "jpeg";
      closeEncoder();
    }
  }

  function closeEncoder() {
    if (encoder) {
      try { encoder.close(); } catch {}
      encoder = null;
    }
    h264Outbox = [];
    encW = encH = encBitrate = 0;
  }

  async function drainH264() {
    if (drainingH264 || stopped || share !== current) return;
    drainingH264 = true;
    try {
      while (!stopped && share === current && h264Outbox.length > 0) {
        const item = h264Outbox.shift();
        if (item.bytes.byteLength > 250_000) {
          targetBitrate = Math.max(350_000, Math.round(targetBitrate * 0.6));
          forceKeyframe = true;
          continue;
        }
        const response = await uploadBinary("video/h264", item.bytes, {
          "X-Relay-Frame-Width": String(item.width),
          "X-Relay-Frame-Height": String(item.height),
          "X-Relay-Keyframe": item.key ? "1" : "0",
        });
        applyFeedback(response);
      }
    } catch {
      if (share === current) stopShare("Screen sharing ended. Choose Share screen to try again.");
    } finally {
      drainingH264 = false;
      if (!stopped && share === current && h264Outbox.length > 0) drainH264();
    }
  }

  function ensureEncoder(srcW, srcH) {
    const scale = Math.min(1, 1280 / srcW, 720 / srcH);
    const width = Math.max(2, Math.round(srcW * scale) & ~1);
    const height = Math.max(2, Math.round(srcH * scale) & ~1);
    if (!encoder || width !== encW || height !== encH) {
      closeEncoder();
      encW = width;
      encH = height;
      encBitrate = targetBitrate;
      forceKeyframe = true;
      framesSinceKey = 0;
      encoder = new VideoEncoder({
        output: chunk => {
          if (stopped || share !== current || activeCodec !== "h264") return;
          const bytes = new Uint8Array(chunk.byteLength);
          chunk.copyTo(bytes);
          h264Outbox.push({ bytes, width: encW, height: encH, key: chunk.type === "key" });
          drainH264();
        },
        error: () => {
          activeCodec = "jpeg";
          closeEncoder();
        },
      });
      encoder.configure({
        codec: h264Codec, width: encW, height: encH, bitrate: encBitrate,
        framerate: 30, latencyMode: "realtime", bitrateMode: "variable", avc: { format: "annexb" },
      });
    } else if (Math.abs(targetBitrate - encBitrate) / encBitrate > 0.15) {
      encBitrate = targetBitrate;
      encoder.configure({
        codec: h264Codec, width: encW, height: encH, bitrate: encBitrate,
        framerate: 30, latencyMode: "realtime", bitrateMode: "variable", avc: { format: "annexb" },
      });
    }
    return { width, height };
  }

  function encodeH264Frame(source, srcW, srcH, timestamp) {
    const { width, height } = ensureEncoder(srcW, srcH);
    if (!encoder || (!forceKeyframe && (encoder.encodeQueueSize > 2 || h264Outbox.length > 3))) {
      return;
    }
    let frameToEncode;
    let ownsFrame = false;
    if (source instanceof VideoFrame && srcW === width && srcH === height) {
      frameToEncode = source;
    } else {
      if (canvas.width !== width) canvas.width = width;
      if (canvas.height !== height) canvas.height = height;
      context.drawImage(source, 0, 0, width, height);
      frameToEncode = new VideoFrame(canvas, { timestamp });
      ownsFrame = true;
    }
    const keyFrame = forceKeyframe || framesSinceKey >= 90;
    try {
      encoder.encode(frameToEncode, { keyFrame });
      forceKeyframe = false;
      framesSinceKey = keyFrame ? 0 : framesSinceKey + 1;
    } finally {
      if (ownsFrame) frameToEncode.close();
    }
  }

  async function encodeJpeg(source, maxDim, quality) {
    const srcW = source instanceof VideoFrame ? source.displayWidth : source.videoWidth;
    const srcH = source instanceof VideoFrame ? source.displayHeight : source.videoHeight;
    if (!srcW || !srcH) return null;
    const scale = Math.min(1, maxDim / Math.max(srcW, srcH));
    const width = Math.max(2, Math.round(srcW * scale) & ~1);
    const height = Math.max(2, Math.round(srcH * scale) & ~1);
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    context.drawImage(source, 0, 0, width, height);
    if (typeof canvas.convertToBlob === "function") {
      return canvas.convertToBlob({ type: "image/jpeg", quality });
    }
    return new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", quality));
  }

  async function sendJpegFrame(source) {
    const tierIndex = uploadLimit >= 42000 ? 0 : uploadLimit >= 26000 ? 1 : uploadLimit >= 16000 ? 2 : 3;
    let maxDim = TIERS[tierIndex];
    let quality = Math.min(interval > 100 ? 0.48 : 0.58, lastJpegQuality);
    let jpeg = await encodeJpeg(source, maxDim, quality);
    if (jpeg && jpeg.size > uploadLimit) {
      const nextTier = TIERS[Math.min(TIERS.length - 1, tierIndex + 1)];
      quality = Math.max(0.32, Math.min(0.45, quality * 0.8));
      jpeg = await encodeJpeg(source, nextTier, quality);
      lastJpegQuality = quality;
    } else if (jpeg && jpeg.size < uploadLimit * 0.7) {
      lastJpegQuality = Math.min(0.58, lastJpegQuality + 0.03);
    }
    if (!stopped && share === current && jpeg && jpeg.size <= 70500) {
      const response = await uploadBinary("image/jpeg", jpeg);
      applyFeedback(response);
    }
  }

  async function processSource(source, srcW, srcH, timestamp) {
    if (stopped || share !== current || busy) return;
    busy = true;
    lastUploadAt = performance.now();
    try {
      if (activeCodec === "h264" && h264Codec) {
        encodeH264Frame(source, srcW, srcH, timestamp);
      } else {
        await sendJpegFrame(source);
      }
    } catch {
      if (share === current) stopShare("Screen sharing ended. Choose Share screen to try again.");
    } finally {
      busy = false;
    }
  }

  async function pump() {
    if (stopped || share !== current) return;
    const now = performance.now();
    if (current.rtc?.direct) {
      closeEncoder();
      if (now - lastLeaseAt >= 1500 && !busy) {
        busy = true;
        try { applyFeedback(await uploadBinary("application/octet-stream", new Uint8Array(0))); }
        catch { current.rtc.fallback(); }
        finally { busy = false; }
      }
      return;
    }
    if (useProcessor) {
      if (latestFrame && !busy && now - lastUploadAt >= interval - 3) {
        const frame = latestFrame;
        latestFrame = null;
        try {
          await processSource(frame, frame.displayWidth, frame.displayHeight, frame.timestamp);
        } finally {
          frame.close();
        }
      } else if (now - lastLeaseAt >= 1500 && !busy && !drainingH264) {
        lastLeaseAt = now;
        try {
          applyFeedback(await uploadBinary("application/octet-stream", new Uint8Array(0)));
        } catch {
          if (share === current) stopShare("Screen sharing ended. Choose Share screen to try again.");
        }
      }
    } else if (video && video.videoWidth && video.videoHeight && !busy) {
      const hasRvfc = typeof video.requestVideoFrameCallback === "function";
      if ((hasNewVideoFrame || !hasRvfc) && now - lastUploadAt >= interval - 3) {
        hasNewVideoFrame = false;
        await processSource(video, video.videoWidth, video.videoHeight, Math.round(now * 1000));
      } else if (now - lastLeaseAt >= 1500 && !drainingH264) {
        lastLeaseAt = now;
        try {
          applyFeedback(await uploadBinary("application/octet-stream", new Uint8Array(0)));
        } catch {
          if (share === current) stopShare("Screen sharing ended. Choose Share screen to try again.");
        }
      }
    }
  }

  if (useProcessor) {
    reader = new MediaStreamTrackProcessor({ track }).readable.getReader();
    (async () => {
      try {
        while (!stopped && share === current) {
          const { value, done } = await reader.read();
          if (done) break;
          if (latestFrame) latestFrame.close();
          latestFrame = value;
          pump();
        }
      } catch {}
    })();
  } else if (video && typeof video.requestVideoFrameCallback === "function") {
    const onVideoFrame = () => {
      if (stopped || share !== current) return;
      hasNewVideoFrame = true;
      videoCallback = video.requestVideoFrameCallback(onVideoFrame);
    };
    videoCallback = video.requestVideoFrameCallback(onVideoFrame);
  }

  try {
    worker = new Worker("/frame-worker.js");
    worker.onmessage = () => pump();
    worker.postMessage(useProcessor ? 250 : 33);
  } catch {
    const tick = () => {
      if (stopped || share !== current) return;
      pump();
      fallbackTimer = setTimeout(tick, useProcessor ? 250 : interval);
    };
    fallbackTimer = setTimeout(tick, 33);
  }

  current.stopFrames = () => {
    stopped = true;
    clearTimeout(fallbackTimer);
    if (videoCallback !== undefined && video) video.cancelVideoFrameCallback(videoCallback);
    if (worker) worker.terminate();
    if (reader) reader.cancel().catch(() => {});
    if (latestFrame) {
      latestFrame.close();
      latestFrame = null;
    }
    closeEncoder();
  };
}

function describeScreenShareError(error) {
  const name = error?.name || "";
  if (name === "NotAllowedError") {
    return "Browser screen sharing was cancelled or denied in your browser screen picker. Remote-control permission is separate and is only requested after sharing starts. Click Share screen to try again.";
  }
  if (name === "NotReadableError" || name === "AbortError") {
    return latest?.compatibility?.sessionType === "wayland"
      ? "Your browser could not capture the screen (check PipeWire and your desktop screen-sharing portal). This is a browser screen-sharing issue, separate from remote-control permission."
      : "Your browser could not capture the screen. Try sharing another screen or window. This is separate from remote-control permission.";
  }
  if (name === "NotFoundError") {
    return "Your browser found no screen or window to share. Click Share screen to try again.";
  }
  if (name === "SecurityError") {
    return "Your browser blocked screen capture for this page. Reopen Relay Desktop from the app menu or terminal URL.";
  }
  return error?.message && error.message !== "Cancelled"
    ? "Browser screen sharing did not start: " + error.message
    : "Browser screen sharing did not start. Click Share screen to try again.";
}

async function startShare(sessionId = latest?.sessionId, approval = null) {
  if (pickingScreen || share || !sessionId) return;
  if (!navigator.mediaDevices?.getDisplayMedia) {
    screenControls("Open Relay Desktop in Edge, Firefox, Chrome, or Chromium with browser screen-sharing support.");
    return;
  }
  pickingScreen = true;
  screenControls("Choose what to share in your browser.");
  let stream;
  let key;
  let video = null;
  try {
    const h264CodecPromise = detectH264Codec();
    stream = await navigator.mediaDevices.getDisplayMedia({
      video: { frameRate: { ideal: 30, max: 30 }, cursor: "always" }, audio: false,
    });
    if (approval && !await approval) throw new Error("Pairing was not approved.");
    if (latest?.sessionId !== sessionId) throw new Error("The paired session ended.");
    const track = stream.getVideoTracks()[0];
    if (typeof MediaStreamTrackProcessor !== "function") {
      video = document.createElement("video");
      video.muted = true;
      video.playsInline = true;
      video.style.cssText = "position:fixed;left:0;top:0;width:1px;height:1px;opacity:0.001;pointer-events:none;";
      video.srcObject = stream;
      document.body.appendChild(video);
      await video.play();
    }
    const started = await request("screen/start", { sessionId });
    key = started.key;
    if (track.readyState !== "live") throw new Error("Screen sharing was cancelled.");
    const current = { key, sessionId, stream, video, autoInput: latest.compatibility?.sessionType !== "windows" };
    share = current;
    track.addEventListener("ended", () => {
      if (share === current) stopShare();
    }, { once: true });
    screenControls("Your screen is visible on your paired phone. Keep this page open.");
    sendFrames(current, started.codec, await h264CodecPromise);
    startRtc(current);
  } catch (error) {
    if (share?.stream === stream) stopShare();
    if (stream) stream.getTracks().forEach(track => track.stop());
    if (video) {
      video.srcObject = null;
      video.remove();
    }
    if (key) request("screen/stop", { key }).catch(() => {});
    screenControls(describeScreenShareError(error));
  } finally {
    pickingScreen = false;
    el("start-screen").disabled = false;
  }
}
el("start-screen").onclick = () => startShare();
el("stop-screen").onclick = () => stopShare();

if (authorization) {
  poll();
} else {
  notice("Open Relay Desktop to get a pairing code.");
  el("methods").hidden = true;
  el("stop").hidden = true;
}
