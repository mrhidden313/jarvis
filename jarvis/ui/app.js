const $ = (s) => document.querySelector(s);
const api = () => window.pywebview.api;
const form = () => $("#settings-form").elements;
const player = new Audio(), sounds = new AudioContext();
let confirmId = null, handsfree = false, held = false;

function status(value) {  // "raha" or "rahi" as the chosen voice is a man's or a woman's
  const r = form().voice.value === "female" ? "rahi" : "raha";
  return { listening: `Sun ${r} hoon…`, thinking: `Kaam kar ${r} hoon…`, speaking: `Bol ${r} hoon…` }[value]
    || (handsfree ? `Hands-free · "Jarvis" keh kar bolein` : "Ready · Space daba kar bolein");
}

function chirp(from, to) {  // a short sci-fi blip, made on the spot: no sound files
  const o = sounds.createOscillator(), g = sounds.createGain(), t = sounds.currentTime;
  o.frequency.setValueAtTime(from, t);
  o.frequency.exponentialRampToValueAtTime(to, t + 0.12);
  g.gain.setValueAtTime(0.06, t);
  g.gain.exponentialRampToValueAtTime(0.001, t + 0.15);
  o.connect(g).connect(sounds.destination);
  o.start(t);
  o.stop(t + 0.15);
}

function setState(value) {
  const was = document.body.dataset.state;
  if (value === "listening" && was !== "listening") chirp(520, 880);  // listening now
  if (value === "thinking" && (was === "listening" || was === "idle")) chirp(880, 520);  // heard you, on it
  document.body.dataset.state = value;
  $("#status").textContent = status(value);
}
addEventListener("pointerdown", () => sounds.resume());
addEventListener("keydown", () => sounds.resume());

function add(box, className, text) {
  const el = document.createElement("div");
  el.className = className;
  el.textContent = text;
  box.append(el);
  box.scrollTop = box.scrollHeight;
}

function subtitle(who, text) {
  $("#live").className = who;
  $("#live").textContent = text;
}

// Events pushed from Python (core.emit)
window.onJarvis = (e) => ({
  log: () => add($("#log"), `line k-${e.kind}`, `${e.t}  ${e.kind.padEnd(6)} ${e.msg}`),
  message: () => { add($("#chat"), `msg ${e.role}`, e.text); subtitle(e.role, e.text); },
  hearing: () => subtitle("user", e.text),  // the words so far, while the user is still speaking
  state: () => setState(e.value),
  level: () => e.mic && document.body.dataset.state === "speaking" || document.body.style.setProperty("--level", e.value),  // loudness 0-1 heard or spoken; its own voice wins over the mic
  memory: () => { if (!memoryDirty) loadMemory(); },  // JARVIS saved something: show it, unless the user is editing
  reminders: loadReminders,
  worker: () => onWorker(e),
  speak: () => {
    player.src = "data:audio/mpeg;base64," + e.audio;
    player.play().then(() => setState("speaking"), done);
  },
  confirm: () => { confirmId = e.id; $("#cmd").textContent = e.command; $("#confirm").showModal(); },
})[e.event]();

function done() {
  setState("idle");
  api().played();
}
player.onended = done;

// answer on the click or the Esc key itself: the close event fires later, when another command may already be showing
$("#confirm form").onsubmit = (ev) => api().answer(confirmId, ev.submitter.value === "yes");
$("#confirm").onkeydown = (ev) => { if (ev.key === "Escape") api().answer(confirmId, false); };  // a block: returning false would block Enter/Tab

$("#ask").onsubmit = (ev) => {
  ev.preventDefault();
  const text = $("#text").value.trim();
  if (text) api().send(text);
  $("#text").value = "";
};

// push-to-talk: hold Space (outside the text box) or the mic button, talk, let go
function talk(down) {
  if (down === held || handsfree) return;  // hands-free is already listening; a paused reply would also leave it waiting for played()
  held = down;
  if (down) player.pause();
  api().ptt(down, Date.now());
}
const typing = () => document.activeElement.matches("input, textarea") || document.querySelector("dialog[open]") || !$("#settings").hidden;
addEventListener("keydown", (ev) => { if (ev.code === "Space" && !typing()) { ev.preventDefault(); if (!ev.repeat) talk(true); } });
addEventListener("keyup", (ev) => { if (ev.code === "Space" && held) { ev.preventDefault(); talk(false); } });
$("#mic").onpointerdown = (ev) => { $("#mic").setPointerCapture(ev.pointerId); talk(true); };
$("#mic").onpointerup = () => talk(false);

$("#reset").onclick = () => { $("#chat").replaceChildren(); subtitle("", ""); api().reset(); };
$("#toggle-chat").onclick = $("#show-chat").onclick = () => {
  localStorage.chat = document.body.classList.toggle("nochat") ? "hidden" : "";
};
function showName(name) {
  $("#user-name").textContent = name || "User";
  $("#user-initial").textContent = (name || "U")[0].toUpperCase();
}
function renderTools(tools) {
  $("#tools").innerHTML = tools.map(([name, doc]) => `<li><b>${name}</b><span>${doc}</span></li>`).join("");
}

// Settings: a full page with tabs
function showTab(name) {
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === name));
  document.querySelectorAll(".pane").forEach((p) => { p.hidden = p.dataset.pane !== name; });
  if (name === "memory" && !memoryDirty) loadMemory();
  if (name === "reminders") loadReminders();
  if (name === "worker") loadWorker();
}
document.querySelectorAll(".tabs button").forEach((b) => { b.onclick = () => showTab(b.dataset.tab); });
$("#open-settings").onclick = () => { $("#settings").hidden = false; document.querySelector(".tabs [aria-selected=true]").focus(); };
const closeSettings = () => { $("#settings").hidden = true; $("#open-settings").focus(); };
$("#close-settings").onclick = closeSettings;
addEventListener("keydown", (ev) => { if (ev.key === "Escape" && !$("#settings").hidden && !document.querySelector("dialog[open]")) closeSettings(); });
$("#open-folder").onclick = () => api().open_folder("");
$("#settings-form").onsubmit = (ev) => ev.preventDefault();
$("#settings-form").onchange = async (ev) => {
  const el = ev.target;
  if (!el.name) return;  // the memory box saves with its own button
  if (el.name === "computer" && el.checked && !confirm("Computer use on karein?\n\nJARVIS aap ka mouse aur keyboard chala sakega, aur screen ki tasveer samajhne ke liye Google Gemini ko jayegi.\nRokne ke liye mouse hilayein ya \"Jarvis ruko\" bolein.")) {
    el.checked = false;
    return;
  }
  if (el.name === "worker" && el.checked && !workerReady) {
    el.checked = false;
    alert("Worker ke liye Google se CLI connect karein ya SDK mein Gemini API key set karein.");
    return;
  }
  const value = el.type === "checkbox" ? el.checked : el.value;
  await api().set(el.name, value);
  if (el.name === "brain") await loadWorker();
  if (el.name === "name") showName(value.trim());
  if (el.name === "handsfree") handsfree = value;
  if (el.name === "handsfree" || el.name === "voice") setState(document.body.dataset.state);  // status words follow the voice too
  if (el.closest(".feature") || el.name === "worker") renderTools((await api().setup()).tools);  // a feature switched off takes its tool away
};

// Settings > Antigravity: the brain, and the background worker on its two backends
let workerReady = false;  // either backend is configured
const workerVisible = () => !$("#settings").hidden && !$("[data-pane=worker]").hidden;
const JOB_WORDS = { starting: "shuru ho raha", running: "chal raha", done: "poora", failed: "nahi hua", needs_input: "sawal",
  cancelled: "roka gaya", interrupted: "adhoora" };

async function loadWorker() {
  const s = await api().worker_status(), sdk = s.sdk || {};
  // Brain
  $("#brain-state").textContent = s.brain === "classic" ? "Classic dimagh chuna hua hai."
    : s.engine_on ? "Antigravity SDK baat karne ke liye tayyar hai."
    : "SDK filhaal dastiyab nahi. Classic dimagh jawab dega.";
  form().brain.value = s.brain;
  // CLI
  const signedIn = !!s.account;
  workerReady = signedIn || !!(sdk.installed && sdk.keys);
  $("#worker-state").textContent = !s.installed ? "CLI install nahi hua" : s.cli_error ? "CLI ka haal maloom nahi hua"
    : signedIn ? `CLI: ${s.account}` : "CLI: Google se connect nahi";
  $("#worker-detail").textContent = !s.installed ? "Button dabane par JARVIS CLI install karega aur browser mein sign-in kholega."
    : s.cli_error ? "Dobara check karein." : !signedIn ? "Button dabane par browser mein sign-in khulega."
    : s.left === 0 ? "CLI ka quota khatam hai." : "CLI tayyar hai.";
  $("#worker-connect").hidden = signedIn || !!s.cli_error;
  $("#worker-connect").disabled = false;
  $("#worker-switch").hidden = !signedIn;
  $("#worker-disconnect").hidden = !signedIn;
  $("#quota-meter").hidden = !(signedIn && typeof s.left === "number");
  const left = Math.round((s.left || 0) * 100);
  $("#quota-fill").style.width = `${left}%`;
  $("#worker-quota").textContent = !signedIn ? "" : typeof s.left !== "number" ? "Quota ka pata nahi chala"
    : `CLI ka hafta: ${left}%` + (s.reset ? ` · dobara bharega: ${new Date(s.reset).toLocaleString()}` : "");
  // SDK
  $("#sdk-state").textContent = !sdk.installed ? "SDK dastiyab nahi" : `SDK ${sdk.version} · API keys ${sdk.keys}`;
  $("#sdk-detail").textContent = !sdk.installed ? "JARVIS ke liye google-antigravity ki installation check karein."
    : !sdk.keys ? "Gemini API key .env mein set karein."
    : `Dimagh ${sdk.ready_chat ? "tayyar" : "filhaal dastiyab nahi"} · Worker ${sdk.ready_work ? "tayyar" : "filhaal dastiyab nahi"}`;
  form().worker.checked = s.on;
  form().worker_backend.value = s.backend || "auto";
  form().worker_effort.value = s.effort;
  await loadJobs();
}

async function loadJobs() {
  const list = $("#job-list"), jobs = await api().worker_jobs();
  list.replaceChildren(...jobs.map((j) => {
    const li = document.createElement("li"), id = document.createElement("span"), what = document.createElement("span"), state = document.createElement("span");
    id.className = "when"; id.textContent = `${j.id} · ${j.backend.toUpperCase()}`;
    what.className = "what"; what.textContent = j.goal + (j.step ? `\n${j.step}` : "");
    state.className = `job-state job-${j.status}`;
    state.textContent = (JOB_WORDS[j.status] || j.status) + (j.total ? ` · ${j.done}/${j.total}` : "");
    li.append(id, what, state);
    if (j.status === "running" || j.status === "starting") {
      const stop = document.createElement("button");
      stop.type = "button"; stop.className = "icon"; stop.textContent = "⏹";
      stop.title = stop.ariaLabel = `${j.id} rokein`;
      stop.onclick = async () => { await api().worker_cancel(j.id); loadJobs(); };
      li.append(stop);
    }
    return li;
  }));
  if (!jobs.length) list.innerHTML = '<li class="empty">Abhi worker ko koi kaam nahi diya gaya.</li>';
}

async function onWorker(e) {
  if (e.step === "progress") {
    $("#worker-connect").disabled = true;
    $("#worker-state").textContent = "Connect ho raha hai…";
    $("#worker-detail").textContent = e.text;
  } else if (e.step === "link") {
    $("#worker-link").hidden = false;
    $("#worker-url").textContent = $("#worker-url").dataset.url = e.url;
  } else if (e.step === "error") {
    $("#worker-connect").disabled = false;
    $("#worker-state").textContent = "Connect nahi hua";
    $("#worker-detail").textContent = e.text;
  } else if (e.step === "status") {
    $("#worker-link").hidden = true;
    renderTools((await api().setup()).tools);  // connecting switches the worker on, which adds its tool
    if (workerVisible()) loadWorker();
  } else if (e.step === "job" && workerVisible()) {
    loadJobs();
  }
}

$("#worker-connect").onclick = () => {
  $("#worker-connect").disabled = true;
  $("#worker-state").textContent = "Connect ho raha hai…";
  api().worker_connect();
};
$("#worker-switch").onclick = () => {
  if (!confirm("CLI se sign out kar ke doosra Google account se login karein?\n\nAntigravity app bhi sign out ho jayegi.")) return;
  api().worker_switch();
  loadWorker();
};
$("#worker-refresh").onclick = loadWorker;
$("#worker-disconnect").onclick = async () => {
  if (!confirm("Worker disconnect karein?\n\nAntigravity app bhi isi Google login par chalti hai, woh bhi sign out ho jayegi.")) return;
  await api().worker_disconnect();
  loadWorker();
  renderTools((await api().setup()).tools);
};
$("#worker-url").onclick = () => api().worker_open($("#worker-url").dataset.url);
$("#worker-send-code").onclick = () => { api().worker_code($("#worker-code").value); $("#worker-code").value = ""; };

let memoryDirty = false;
async function loadMemory() {
  $("#memory-text").value = await api().memory_text();
  memoryDirty = false;
  $("#memory-status").textContent = "";
}
$("#memory-text").oninput = () => { memoryDirty = true; $("#memory-status").textContent = "Save nahi hua…"; };
$("#memory-reload").onclick = loadMemory;
$("#memory-save").onclick = async () => {
  await api().save_memory($("#memory-text").value);
  memoryDirty = false;
  $("#memory-status").textContent = "✓ Save ho gaya";
};

async function loadReminders() {
  const list = $("#reminder-list"), items = await api().reminder_list();
  list.replaceChildren(...items.map((r) => {
    const li = document.createElement("li"), when = document.createElement("span"), what = document.createElement("span"), del = document.createElement("button");
    when.className = "when"; when.textContent = r.label.split(": ")[0];  // "Fri 12 Dec 17:00 (daily)"
    what.className = "what"; what.textContent = r.text;
    del.type = "button"; del.className = "icon"; del.textContent = "✕";
    del.title = del.ariaLabel = `"${r.text}" mitayein`;
    del.onclick = async () => { await api().remove_reminder(r.id); loadReminders(); };
    li.append(when, what, del);
    return li;
  }));
  if (!items.length) list.innerHTML = '<li class="empty">Abhi koi reminder nahi.</li>';
}

window.addEventListener("pywebviewready", async () => {
  const s = await api().setup(), f = form();
  f.mode.value = s.mode;
  f.name.value = s.name;
  showName(s.name);
  f.voice.value = s.voice;
  f.handsfree.checked = handsfree = s.handsfree;
  for (const key of ["memory", "search", "reminders", "youtube", "computer"]) f[key].checked = s[key];
  $("#folder").textContent = s.folder;
  setState("idle");
  if (localStorage.chat) document.body.classList.add("nochat");
  renderTools(s.tools);
});
