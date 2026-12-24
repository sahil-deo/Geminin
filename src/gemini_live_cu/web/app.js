// Control page: owns the microphone and speaker, and shows what Gemini hears, says and does.
// See server.py for the messages. The Python app decides when a session starts and ends.

const SPEECH_RATE = 24000;
const REPLACED_CODE = 4000;
const METER_BARS = 28;

const $ = (id) => document.getElementById(id);
const log = $("log");

let ws = null;
let status = "offline";   // offline, idle, connecting or listening
let pending = null;       // the action awaiting approval
let audio = null;         // {ctx, stream, heard, spoken, playing: Set, next} while the mic is in use

// ---- Connection ----

function connect() {
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  ws.onmessage = (e) => (typeof e.data === "string" ? handle(JSON.parse(e.data)) : play(e.data));
  ws.onclose = (e) => {
    closeAudio();
    showPending(null);
    if (e.code === REPLACED_CODE) {
      setStatus("offline", "This page is open in another tab. Reload to use it here.");
      return;
    }
    setStatus("offline", "The app is not running. Start it with: uv run gemini-live-cu");
    setTimeout(connect, 1000);
  };
}

function send(event) {
  if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(event));
}

function handle(event) {
  if (event.type === "status") {
    if (event.status === "idle") closeAudio();
    setStatus(event.status);
    showError(event.error);
  } else if (event.type === "listen") openAudio();
  else if (event.type === "interrupted") hush();
  else if (event.type === "pending") showPending(event.action);
  else if (event.type === "history") {
    for (const row of log.querySelectorAll(".row")) row.remove();
    openRow = null;
    event.events.forEach(addToLog);
    log.scrollTop = log.scrollHeight;
  } else {
    const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
    addToLog(event);
    if (atEnd) log.scrollTop = log.scrollHeight;
  }
}

// ---- Audio ----

async function openAudio() {
  closeAudio();
  const a = audio = { ctx: new AudioContext(), playing: new Set(), next: 0 };
  try {
    a.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (audio !== a) { release(a); return; }   // stopped while it was starting
    await running(a);
    await a.ctx.audioWorklet.addModule("/mic-worklet.js");
    if (audio !== a) return;

    a.spoken = a.ctx.createAnalyser();
    a.spoken.connect(a.ctx.destination);
    a.heard = a.ctx.createAnalyser();
    const mic = new AudioWorkletNode(a.ctx, "microphone", { numberOfOutputs: 0 });
    mic.port.onmessage = (e) => { if (audio === a && ws.readyState === WebSocket.OPEN) ws.send(e.data); };
    a.ctx.createMediaStreamSource(a.stream).connect(a.heard).connect(mic);
    send({ type: "mic" });
    drawMeter(a);
  } catch (e) {
    if (audio !== a) return;
    closeAudio();
    send({ type: "mic", error: micProblem(e) });
  }
}

function micProblem(e) {
  if (e.name === "NotAllowedError") {
    return "The microphone is blocked. Allow it for this page in your browser, and for the browser in System Settings → Privacy & Security → Microphone.";
  }
  if (e.name === "NotFoundError") return "No microphone was found.";
  return `The microphone could not start: ${e.message}`;
}

// Browsers may keep audio suspended until the page has been clicked once.
async function running(a) {
  a.ctx.resume().catch(() => {});
  const started = new Promise((resolve) => {
    const check = () => { if (a.ctx.state !== "suspended") resolve(); };
    a.ctx.addEventListener("statechange", check);
    check();
  });
  const prompt = setTimeout(() => { if (audio === a) $("unlock").hidden = false; }, 700);
  await started;
  clearTimeout(prompt);
  $("unlock").hidden = true;
}

// Pieces arrive faster than they are spoken, so each is queued to start where the last one ends.
function play(data) {
  const a = audio;
  if (!a?.spoken || !data.byteLength) return;
  const pcm = new Int16Array(data);
  const buffer = a.ctx.createBuffer(1, pcm.length, SPEECH_RATE);
  const out = buffer.getChannelData(0);
  for (let i = 0; i < pcm.length; i++) out[i] = pcm[i] / 32768;
  const piece = a.ctx.createBufferSource();
  piece.buffer = buffer;
  piece.connect(a.spoken);
  a.next = Math.max(a.next, a.ctx.currentTime + 0.04);
  piece.start(a.next);
  a.next += buffer.duration;
  a.playing.add(piece);
  piece.onended = () => { a.playing.delete(piece); render(); };
  render();
}

// The user spoke over Gemini: drop everything still queued.
function hush() {
  if (!audio) return;
  for (const piece of audio.playing) { piece.onended = null; piece.stop(); }
  audio.playing.clear();
  audio.next = 0;
  render();
}

function closeAudio() {
  if (!audio) return;
  hush();
  release(audio);
  audio = null;
  $("unlock").hidden = true;
  for (const bar of $("meter").children) bar.style.transform = "";
}

function release(a) {
  for (const track of a.stream?.getTracks() ?? []) track.stop();
  if (a.ctx.state !== "closed") a.ctx.close().catch(() => {});
}

function drawMeter(a) {
  if (audio !== a) return;
  const source = a.playing.size ? a.spoken : a.heard;
  const wave = new Float32Array(source.fftSize);
  source.getFloatTimeDomainData(wave);
  const step = Math.floor(wave.length / METER_BARS);
  [...$("meter").children].forEach((bar, i) => {
    let peak = 0;
    for (let j = i * step; j < (i + 1) * step; j++) peak = Math.max(peak, Math.abs(wave[j]));
    bar.style.transform = `scaleY(${Math.max(0.05, Math.min(1, peak * 2.5))})`;
  });
  requestAnimationFrame(() => drawMeter(a));
}

// ---- Interface ----

const WORDS = {
  offline: "Offline", idle: "Idle", connecting: "Connecting", listening: "Listening", speaking: "Speaking",
};
const HINTS = {
  idle: "Double-tap Ctrl to start. The microphone and screen feed are off.",
  connecting: "Opening the microphone and connecting to Gemini.",
  listening: "Double-tap Ctrl to stop.",
  speaking: "Talk over Gemini to interrupt. Double-tap Ctrl to stop.",
};
let offlineHint = "";

function setStatus(next, hint = "") {
  status = next;
  offlineHint = hint;
  render();
}

function render() {
  const shown = status === "listening" && audio?.playing.size ? "speaking" : status;
  if (document.body.dataset.status !== shown || !HINTS[shown]) {
    document.body.dataset.status = shown;
    $("status").textContent = WORDS[shown];
    $("hint").textContent = HINTS[shown] ?? offlineHint;
  }
  $("toggle").disabled = status === "offline";
  $("toggle").textContent = status === "idle" || status === "offline" ? "Start" : "Stop";
}

function showError(text) {
  $("error").textContent = text ?? "";
  $("error").hidden = !text;
}

function showPending(action) {
  pending = action;
  $("approval").hidden = !action;
  if (!action) return;
  $("approval-text").textContent = action.description;
  $("approval-reason").textContent = action.reason;
  $("approve").disabled = $("cancel").disabled = false;
}

function decide(approve) {
  if (!pending) return;
  $("approve").disabled = $("cancel").disabled = true;
  send({ type: "decision", id: pending.id, approve });
}

// ---- Log ----

const STATES = {
  running: "Running", done: "Done", waiting: "Waiting for approval",
  skipped: "Skipped until you decide", failed: "Failed", cancelled: "Cancelled",
};
let openRow = null;   // speech still being added to: {who, text element}

function addToLog(event) {
  if (event.type === "say") {
    if (openRow?.who !== event.who) {
      openRow = { who: event.who, text: addRow(event.who, event.at) };
      event = { ...event, text: event.text.trimStart() };
    }
    openRow.text.textContent += event.text;
    return;
  }
  openRow = null;
  if (event.type === "action") {
    const text = addRow("action", event.at);
    text.textContent = event.label;
    text.closest(".row").dataset.id = event.id;
    setState(text.closest(".row"), "running");
  } else if (event.type === "action_result") {
    const row = findRow("id", event.id);
    if (!row) return;
    if (event.pending_id) row.dataset.pendingId = event.pending_id;
    setState(row, event.state, event.detail);
  } else if (event.type === "resolved") {
    const row = findRow("pendingId", event.pending_id);
    if (row) setState(row, event.state);
  } else if (event.type === "session") {
    addRow("session", event.at).textContent = "New conversation";
  }
}

function findRow(key, value) {
  return [...log.querySelectorAll(".row")].findLast((row) => row.dataset[key] === value);
}

function addRow(kind, at) {
  $("empty").hidden = true;
  const row = document.createElement("div");
  row.className = `row ${kind}`;
  const time = document.createElement("time");
  const date = new Date(at * 1000);
  time.dateTime = date.toISOString();
  time.textContent = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  const body = document.createElement("div");
  const text = document.createElement("p");
  body.append(text);
  row.append(time, body);
  log.append(row);
  return text;
}

function setState(row, state, detail) {
  row.dataset.state = state;
  let line = row.querySelector(".state");
  if (!line) {
    line = document.createElement("p");
    line.className = "state";
    row.lastElementChild.append(line);
  }
  line.textContent = STATES[state] + (detail ? `: ${detail}` : "");
}

for (let i = 0; i < METER_BARS; i++) $("meter").append(document.createElement("i"));
$("toggle").onclick = () => send({ type: "toggle" });
$("approve").onclick = () => decide(true);
$("cancel").onclick = () => decide(false);
$("unlock").onclick = () => audio?.ctx.resume();
// Drop focus after a click, so that a Space or Enter typed by Gemini cannot press the button again.
document.addEventListener("click", (e) => { if (e.detail > 0) e.target.closest("button")?.blur(); });
render();
connect();
