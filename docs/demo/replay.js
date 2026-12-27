
/* Static replay controls for FragTune's genuine dashboard rendering functions.
 * Traces are built by the project's Python simulator; there is no backend. */
"use strict";
window.FRAGTUNE_TRAJECTORIES = Object.create(null);
let replay = { scenario: "cycle", policy: "adaptive_v7", index: 0, speed: 1, running: false, trace: null, generation: 0 };
let replayTimer = null;

function replayPause() {
  replay.running = false;
  if (replayTimer !== null) {
    clearInterval(replayTimer);
    replayTimer = null;
  }
}
function renderReplay() {
  if (!replay.trace) return;
  const index = replay.index;
  const frame = replay.trace.frames[index];
  // Only browser playback state changes; values and policy decisions remain the recorded simulator output.
  const payload = {
    ...frame,
    live_history: replay.trace.history.slice(0, index + 1),
    simulation: { ...frame.simulation, running: replay.running, speed: replay.speed }
  };
  renderTelemetryPayload(payload, 0);
  $("sourceBadge").className = "pill ok";
  $("sourceBadge").textContent = "SYNTHETIC REPLAY";
  $("pollStatus").textContent = "Replay " + (replay.running ? "playing" : "paused");
  $("replayProgress").textContent = "Sample " + (index + 1) + " of " + replay.trace.frames.length + (index + 1 === replay.trace.frames.length ? " — end of recording" : "");
  $("simPlayBtn").textContent = replay.running ? "Pause" : "Play";
  $("simStepBtn").disabled = index + 1 >= replay.trace.frames.length;
  $("simStep5Btn").disabled = $("simStepBtn").disabled;
  $("refreshBtn").disabled = $("simStepBtn").disabled;
}
function replayAdvance(steps) {
  if (!replay.trace) return;
  replay.index = Math.min(replay.trace.frames.length - 1, replay.index + steps);
  if (replay.index === replay.trace.frames.length - 1) replayPause();
  renderReplay();
}
function replayPlay() {
  if (!replay.trace) return;
  if (replay.running) { replayPause(); renderReplay(); return; }
  if (replay.index === replay.trace.frames.length - 1) replay.index = 0;
  replay.running = true;
  replayTimer = setInterval(() => replayAdvance(replay.speed), 1250);
  renderReplay();
}
function replayReset() {
  replayPause();
  replay.index = 0;
  lastBuddyKey = "";
  lastLiveKey = "";
  renderReplay();
}
function loadRecordedTrace(key) {
  if (window.FRAGTUNE_TRAJECTORIES[key]) return Promise.resolve(window.FRAGTUNE_TRAJECTORIES[key]);
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "./data/" + key + ".js";
    script.onload = () => {
      const trace = window.FRAGTUNE_TRAJECTORIES[key];
      if (trace && trace.frames?.length && trace.frames.length === trace.history?.length) resolve(trace);
      else reject(new Error("Invalid replay data"));
    };
    script.onerror = () => reject(new Error("Could not load replay data"));
    document.head.append(script);
  });
}
async function selectReplay() {
  const generation = ++replay.generation;
  replayPause();
  replay.scenario = $("simScenario").value;
  replay.policy = $("simPolicy").value;
  replay.trace = null;
  ["simPlayBtn","simStepBtn","simStep5Btn","simResetBtn","refreshBtn"].forEach(id => $(id).disabled = true);
  $("replayProgress").textContent = "Loading workload and policy replay...";
  const key = replay.scenario + "--" + replay.policy;
  if (!/^(cycle|idle|fragmentation|thp_burst|mixed_pressure|cost_thrash)--(adaptive_v6|adaptive_v7|static_0|static_20|static_80)$/.test(key)) {
    $("replayProgress").textContent = "Unsupported replay selection";
    return;
  }
  try {
    const trace = await loadRecordedTrace(key);
    if (generation !== replay.generation) return;
    replay.trace = trace;
    replay.index = 0;
    lastBuddyKey = "";
    lastLiveKey = "";
    ["simPlayBtn","simStepBtn","simStep5Btn","simResetBtn","refreshBtn"].forEach(id => $(id).disabled = false);
    renderReplay();
  } catch (err) {
    if (generation !== replay.generation) return;
    $("replayProgress").textContent = "Replay unavailable: " + err.message;
  }
}

dataMode = "sim";
CONFIG = window.FRAGTUNE_DEMO_CONFIG;
applyConfig();
$("modeSimBtn").classList.add("active");
$("sourceBadge").textContent = "SYNTHETIC REPLAY";
$("simScenario").value = replay.scenario;
$("simPolicy").value = replay.policy;
$("simSpeedSelect").value = String(replay.speed);
$("simPlayBtn").addEventListener("click", replayPlay);
$("simStepBtn").addEventListener("click", () => replayAdvance(1));
$("simStep5Btn").addEventListener("click", () => replayAdvance(5));
$("refreshBtn").addEventListener("click", () => replayAdvance(1));
$("simResetBtn").addEventListener("click", replayReset);
$("simScenario").addEventListener("change", selectReplay);
$("simPolicy").addEventListener("change", selectReplay);
$("simSpeedSelect").addEventListener("change", e => {
  replay.speed = Number(e.target.value);
  renderReplay();
});
$("windowSelect").addEventListener("change", drawLive);
$("printBtn").addEventListener("click", () => window.print());
document.addEventListener("keydown", e => {
  if (["INPUT","SELECT","TEXTAREA","BUTTON"].includes(e.target.tagName)) return;
  if (e.key === "r" || e.key === "R") replayAdvance(1);
  if (e.code === "Space") { e.preventDefault(); replayPlay(); }
});
selectReplay();

