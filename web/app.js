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
  if (!response.ok) throw new Error(value.error || "Relay could not finish this action.");
  return value;
}

function countdown(seconds) {
  return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
}

function render() {
  const state = latest;
  if (!state) return;
  el("computer").textContent = state.computer;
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
  el("qr-empty").textContent = state.address ? "Generate a new pairing code." : "No local Wi-Fi address found.";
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
  el("relay-origin").textContent = state.relay || "";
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
  el("invite-status").textContent = descriptions[phase];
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
    enabled: "The paired phone can use the " + capabilities + ".",
    starting: "Starting controls…",
    disabled: input.platform === "Wayland"
      ? "Enable controls, then approve remote control in your desktop’s permission dialog."
      : "Enable controls to let the paired phone use the touchpad and keyboard.",
  };
  el("input-status").textContent = !latest.inputClient ? "Update Relay on the paired phone to use controls."
    : input.message || descriptions[input.state] || "";
}

async function changeInput(enable) {
  if (!share || changingInput) return;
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

async function refresh() {
  latest = await request("state");
  render();
}

async function poll() {
  if (ended) return;
  try {
    await refresh();
  } catch {
    stopShare();
    notice("Relay Desktop is unavailable. Open Relay from the Linux app menu to start again.");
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
el("approve").onclick = () => action("approve", { id: latest.pending?.id });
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
  notice("Relay Desktop is closed. Open it again from your Linux app menu.");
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
  current.stopFrames?.();
  current.stream.getTracks().forEach(track => track.stop());
  current.video.srcObject = null;
  request("screen/stop", { key: current.key }).catch(() => {});
  screenControls(message);
}

function sendFrames(current) {
  const { video } = current;
  const canvas = document.createElement("canvas");
  const context = canvas.getContext("2d");
  const frameCallbacks = typeof video.requestVideoFrameCallback === "function";
  let interval = 400;
  let uploadLimit = 32000;
  let startedAt = -Infinity;
  let mediaTime = -1;
  let uploading = false;
  let callback;
  let timer;

  async function encode(scale, quality) {
    const width = Math.max(1, Math.round(video.videoWidth * scale));
    const height = Math.max(1, Math.round(video.videoHeight * scale));
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    context.drawImage(video, 0, 0, width, height);
    return new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", quality));
  }

  async function upload() {
    if (share !== current || uploading || !video.videoWidth || !video.videoHeight) return;
    uploading = true;
    startedAt = performance.now();
    mediaTime = video.currentTime;
    const source = {
      surface: current.stream.getVideoTracks()[0].getSettings().displaySurface,
      width: video.videoWidth, height: video.videoHeight,
    };
    try {
      const scale = Math.min(1, 960 / Math.max(video.videoWidth, video.videoHeight))
        * Math.min(1, Math.sqrt(uploadLimit / 32000));
      const quality = interval > 100 ? 0.47 : 0.58;
      let jpeg = await encode(scale, quality);
      if (jpeg && jpeg.size > uploadLimit) {
        const maximum = jpeg.size > 70500 ? 0.6 : 0.85;
        const reduction = Math.max(0.3, Math.min(maximum, 0.85 * Math.sqrt(uploadLimit / jpeg.size)));
        jpeg = await encode(scale * reduction, 0.42);
      }
      if (share === current && jpeg && jpeg.size <= 70500) {
        const bytes = new Uint8Array(await jpeg.arrayBuffer());
        // The dashboard keeps the existing JPEG upload API for older phones.
        let raw = "";
        for (let offset = 0; offset < bytes.length; offset += 8192) {
          raw += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
        }
        if (share === current) {
          const response = await request("screen/frame", { key: current.key, frame: btoa(raw), source });
          interval = Math.max(50, Math.min(400, response.interval || 400));
          if (Number.isFinite(response.maxFrameBytes)) {
            uploadLimit = Math.max(8000, Math.min(70500, response.maxFrameBytes));
          } else if (response.streaming && interval > 105) uploadLimit = Math.max(26000, uploadLimit - 5000);
          else if (interval < 75) uploadLimit = Math.min(70500, uploadLimit + 2000);
        }
      }
    } catch {
      if (share === current) stopShare("Screen sharing ended. Choose Share screen to try again.");
    } finally {
      uploading = false;
    }
  }

  function videoFrame() {
    if (share !== current) return;
    if (performance.now() - startedAt >= interval - 3) upload();
    callback = video.requestVideoFrameCallback(videoFrame);
  }

  function watchdog() {
    if (share !== current) return;
    // Static screens and background video elements still need a fresh share lease.
    const newMedia = video.currentTime !== mediaTime;
    const delay = frameCallbacks && !newMedia ? Math.max(330, interval * 2) : interval;
    if (performance.now() - startedAt >= delay - 3) upload();
    timer = setTimeout(watchdog, Math.max(10, Math.min(67, delay - (performance.now() - startedAt))));
  }

  current.stopFrames = () => {
    clearTimeout(timer);
    if (callback !== undefined) video.cancelVideoFrameCallback(callback);
  };
  if (frameCallbacks) callback = video.requestVideoFrameCallback(videoFrame);
  watchdog();
}

el("start-screen").onclick = async () => {
  if (pickingScreen || share || !latest?.sessionId) return;
  if (!navigator.mediaDevices?.getDisplayMedia) {
    screenControls("Open Relay Desktop in a browser with screen sharing support, such as Chrome or Firefox.");
    return;
  }
  pickingScreen = true;
  const sessionId = latest.sessionId;
  screenControls("Choose what to share in your browser.");
  let stream;
  let key;
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({
      video: { frameRate: { ideal: 20, max: 20 }, cursor: "always" }, audio: false,
    });
    const video = document.createElement("video");
    video.muted = true;
    video.srcObject = stream;
    const track = stream.getVideoTracks()[0];
    await video.play();
    ({ key } = await request("screen/start", { sessionId }));
    if (track.readyState !== "live") throw new Error("Screen sharing was cancelled.");
    const current = { key, sessionId, stream, video };
    share = current;
    track.addEventListener("ended", () => {
      if (share === current) stopShare();
    }, { once: true });
    screenControls("Your screen is visible on your paired phone. Keep this page open.");
    sendFrames(current);
  } catch {
    if (stream) stream.getTracks().forEach(track => track.stop());
    if (key) request("screen/stop", { key }).catch(() => {});
    screenControls("Screen sharing did not start. Use Share screen to try again.");
  } finally {
    pickingScreen = false;
    el("start-screen").disabled = false;
  }
};
el("stop-screen").onclick = () => stopShare();

if (authorization) {
  poll();
} else {
  notice("Open Relay Desktop from your Linux app menu to get a pairing code.");
  el("methods").hidden = true;
  el("stop").hidden = true;
}
