const $ = (s) => document.querySelector(s);
const api = () => window.pywebview.api;
const STATUS = { idle: "Ready", listening: "Sun raha hoon…", thinking: "Soch raha hoon…", speaking: "Bol raha hoon…" };
const player = new Audio();
let confirmId = null;

function setState(value) {
  document.body.dataset.state = value;
  $("#status").textContent = STATUS[value];
}

function add(box, className, text) {
  const el = document.createElement("div");
  el.className = className;
  el.textContent = text;
  box.append(el);
  box.scrollTop = box.scrollHeight;
}

function markVoice(v) {
  document.querySelectorAll("#voice button").forEach((b) => b.classList.toggle("active", b.dataset.v === v));
}

// Events pushed from Python (core.emit)
window.onJarvis = (e) => ({
  log: () => add($("#log"), `line k-${e.kind}`, `${e.t}  ${e.kind.padEnd(6)} ${e.msg}`),
  message: () => add($("#chat"), `msg ${e.role}`, e.text),
  state: () => setState(e.value),
  speak: () => {
    player.src = "data:audio/mpeg;base64," + e.audio;
    player.play().then(() => setState("speaking"), () => setState("idle"));
  },
  confirm: () => { confirmId = e.id; $("#cmd").textContent = e.command; $("#confirm").showModal(); },
})[e.event]();

player.onended = () => setState("idle");
// answer on the click or the Esc key itself: the close event fires later, when another command may already be showing
$("#confirm form").onsubmit = (ev) => api().answer(confirmId, ev.submitter.value === "yes");
$("#confirm").onkeydown = (ev) => { if (ev.key === "Escape") api().answer(confirmId, false); };  // a block: returning false would block Enter/Tab

$("#ask").onsubmit = (ev) => {
  ev.preventDefault();
  const text = $("#text").value.trim();
  if (text) api().send(text);
  $("#text").value = "";
};
$("#mic").onclick = () => { player.pause(); api().mic(); };
$("#reset").onclick = () => { $("#chat").replaceChildren(); api().reset(); };
$("#voice").onclick = (ev) => {
  const v = ev.target.dataset.v;
  if (v) { markVoice(v); api().set_voice(v); }
};

window.addEventListener("pywebviewready", async () => {
  const { voice, tools } = await api().setup();
  markVoice(voice);
  $("#tools").innerHTML = tools.map(([name, doc]) => `<li><b>${name}</b><span>${doc}</span></li>`).join("");
});
