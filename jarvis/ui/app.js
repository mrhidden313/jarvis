const $ = (s) => document.querySelector(s);
const api = () => window.pywebview.api;
const player = new Audio(), sounds = new AudioContext();
let confirmId = null, handsfree = false, held = false;

function status(value) {  // "raha" or "rahi" as the chosen voice is a man's or a woman's
  const r = $("#settings form").elements.voice.value === "female" ? "rahi" : "raha";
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
  level: () => e.mic && document.body.dataset.state === "speaking" || document.body.style.setProperty("--level", e.value),  // its own voice wins over the mic  // loudness 0-1 of the voice heard or spoken: the robot glows with it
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
const typing = () => document.activeElement.matches("input, textarea") || document.querySelector("dialog[open]");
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
$("#open-settings").onclick = () => $("#settings").showModal();
$("#settings form").onchange = (ev) => {
  const el = ev.target, value = el.type === "checkbox" ? el.checked : el.value;
  api().set(el.name, value);
  if (el.name === "name") showName(value.trim());
  if (el.name === "handsfree") handsfree = value;
  if (el.name === "handsfree" || el.name === "voice") setState(document.body.dataset.state);  // status words follow the voice too
};

window.addEventListener("pywebviewready", async () => {
  const s = await api().setup(), form = $("#settings form").elements;
  form.mode.value = s.mode;
  form.name.value = s.name;
  showName(s.name);
  form.voice.value = s.voice;
  form.handsfree.checked = handsfree = s.handsfree;
  setState("idle");
  if (localStorage.chat) document.body.classList.add("nochat");
  $("#tools").innerHTML = s.tools.map(([name, doc]) => `<li><b>${name}</b><span>${doc}</span></li>`).join("");
});
