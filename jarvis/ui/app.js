const $ = (s) => document.querySelector(s);
const api = () => window.pywebview.api;
const form = () => $("#settings-form").elements;
const player = new Audio(), sounds = new AudioContext();
let confirmId = null, passwordId = null, handsfree = false, muted = false, held = false, secretly = false, elsewhere = "";

function status(value) {  // "raha" or "rahi" as the chosen voice is a man's or a woman's
  const r = form().voice.value === "female" ? "rahi" : "raha";
  return { listening: `Sun ${r} hoon…`, thinking: `Kaam kar ${r} hoon…`, speaking: `Bol ${r} hoon…` }[value]
    || (secretly ? "🔒 Private · " : "") + (!handsfree ? "Ready · Space daba kar bolein" : muted ? `Mute · sun nahi ${r} hoon` : elsewhere ? `${elsewhere} mic use kar rahi hai · JARVIS ruka hua hai` : "Hands-free · seedha bolein");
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

function setState(value, quiet) {
  const was = document.body.dataset.state;
  if (value === "listening" && was !== "listening") {  // listening now
    player.pause();
    if (!quiet) chirp(520, 880);  // quiet: the user is already talking over JARVIS
  }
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
  state: () => setState(e.value, e.quiet),
  level: () => e.mic && document.body.dataset.state === "speaking" || document.body.style.setProperty("--level", e.value),  // loudness 0-1 heard or spoken; its own voice wins over the mic
  memory: () => { if (!memoryDirty) loadMemory(); else loadNotes(); },  // JARVIS saved something: show it, unless the user is editing
  reminders: loadReminders,
  worker: () => onWorker(e),
  speak: () => {
    player.src = "data:audio/mpeg;base64," + e.audio;
    player.play().then(() => setState("speaking"), done);
  },
  confirm: () => { confirmId = e.id; $("#cmd").textContent = e.command; $("#confirm").showModal(); },
  password: () => {  // JARVIS needs one that isn't saved, or the one it had was refused
    passwordId = e.id;
    $("#password-name").textContent = e.name;
    $("#password-why").textContent = `${e.again ? "Pehle wala sahi nahi nikla. Sahi wala yahan lagega" : "Yahan lagega"}: ${e.place}`;
    $("#password-value").type = "password";
    $("#password-value").value = "";
    $("#password-keep").checked = e.keep;
    $("#password").showModal();
    $("#password-value").focus();
  },
  passworded: () => { $("#password-value").value = ""; $("#password").close(); },
  confirmed: () => $("#confirm").close(),  // answered by voice, or too late
  replay: () => { $("#chat").replaceChildren(); e.rows.forEach(([role, text]) => add($("#chat"), `msg ${role}`, text)); subtitle("", ""); },  // a conversation that goes on
  private: () => { secretly = e.on; showPrivate(); },
  mute: () => { muted = e.on; showMute(); },  // pressed on the mini bar
  elsewhere: () => { elsewhere = e.app; setState(document.body.dataset.state); },  // another app has the mic: JARVIS neither listens nor talks
})[e.event]();

function done() {
  setState("idle");
  api().played();
}
player.onended = done;

$("#password form").onsubmit = (ev) => { ev.preventDefault(); if ($("#password-value").value) api().password(passwordId, $("#password-value").value, $("#password-keep").checked); };
$("#password-no").onclick = () => api().password(passwordId, "");
$("#password").oncancel = () => api().password(passwordId, "");
$("#password-eye").onclick = () => { $("#password-value").type = $("#password-value").type === "password" ? "text" : "password"; $("#password-value").focus(); };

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
function talk(down, by) {
  if (down === held || handsfree) return;  // hands-free is already listening; a paused reply would also leave it waiting for played()
  held = down;
  api().ptt(down, Date.now(), by);
}
const typing = () => document.activeElement.matches("input, textarea") || document.querySelector("dialog[open]") || !$("#settings").hidden;
addEventListener("keydown", (ev) => { if (ev.code === "Space" && !typing()) { ev.preventDefault(); if (!ev.repeat) talk(true, "Space"); } });
addEventListener("keyup", (ev) => { if (ev.code === "Space" && held) { ev.preventDefault(); talk(false); } });
$("#mic").onpointerdown = (ev) => { $("#mic").setPointerCapture(ev.pointerId); talk(true, "Mic button"); };
$("#mic").onpointerup = () => talk(false);
addEventListener("blur", () => { if (held) talk(false); });  // another window took the keyboard: the release would never come here

// hands-free: the Mute button closes the mic until it is pressed again
function showMute() {
  $("#mute").hidden = !handsfree;
  $("#mute").textContent = muted ? "🔇 Unmute" : "🎤 Mute";
  $("#mute").title = muted ? "Mic band hai. Dabayein to phir sunega" : "Mic band karein: kuch nahi sunega";
  $("#mute").classList.toggle("on", muted);
  setState(document.body.dataset.state);
}
$("#mute").onclick = () => { muted = !muted; api().mute(muted); showMute(); };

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
  if (name === "memory") memoryDirty ? loadNotes() : loadMemory();
  if (name === "reminders") loadReminders();
  if (name === "worker") loadWorker();
  if (name === "general") loadAudio();
  if (name === "aware") loadAware(true);
  if (name === "history") loadHistory();
  if (name === "stop") loadRunning(true);
}
document.querySelectorAll(".tabs button").forEach((b) => { b.onclick = () => showTab(b.dataset.tab); });
$("#open-settings").onclick = () => {
  $("#settings").hidden = false;
  document.querySelector(".tabs [aria-selected=true]").focus();
  if (!$("[data-pane=general]").hidden) loadAudio();  // the mic or speaker may have changed
};
const closeSettings = () => { $("#settings").hidden = true; $("#open-settings").focus(); };
$("#close-settings").onclick = closeSettings;
addEventListener("keydown", (ev) => { if (ev.key === "Escape" && !$("#settings").hidden && !document.querySelector("dialog[open]")) closeSettings(); });
$("#open-folder").onclick = () => api().open_folder("");
$("#settings-form").onsubmit = (ev) => ev.preventDefault();
$("#settings-form").onchange = async (ev) => {
  const el = ev.target;
  if (!el.name) return;  // the memory box saves with its own button
  if (el.name === "computer" && el.checked && !confirm("Computer use on karein?\n\nJARVIS aap ka mouse aur keyboard chala sakega. Samne wali window par likha text (aur zaroorat par screen ki tasveer) samajhne ke liye Google Gemini ko jayega.\nAap mouse hilayein to JARVIS us ke rukne ka intezaar karta hai; rokne ke liye Esc dabayein ya \"ruko\" bolein.")) {
    el.checked = false;
    return;
  }
  if (el.name === "aware_cloud" && el.checked && !confirm("Window ka text Gemini ko bhejne ki ijazat dein?\n\nJo apps aap ne likhi hain, un ki samne wali window ka text (messages, pages, jo bhi us waqt khula ho) Google Gemini ko jayega.\nPasswords aur keys pehle hata di jati hain, baqi text waise hi jata hai.")) {
    el.checked = false;
    return;
  }
  if (el.name === "worker" && el.checked && !workerReady) {
    el.checked = false;
    alert("Worker ke liye Google se CLI connect karein ya SDK mein Gemini API key set karein.");
    return;
  }
  if (el.name === "history_keep") {
    const old = el.value === "0" ? 0 : await api().history_old(el.value);
    if (old && !confirm(`${old} baat-cheet is se purani hain. Abhi hamesha ke liye mit jayengi, aur aage bhi khud mitti rahengi. Theek hai?`)) {
      el.value = (await api().setup()).history_keep;
      return;
    }
  }
  const value = el.type === "checkbox" ? el.checked : el.value;
  await api().set(el.name, value);
  if (el.name === "brain") await loadWorker();
  if (el.name === "browser") {  // another browser has other profiles: start on its own choice
    await api().set("browser_profile", "");
    await loadBrowsers();
  }
  if (["echo", "vad", "turn", "bar"].includes(el.name)) await loadAudio();
  if (el.name.startsWith("aware")) await loadAware();
  if (el.name === "name") showName(value.trim());
  if (el.name === "handsfree") { handsfree = value; muted = false; }
  if (el.name === "handsfree" || el.name === "voice") showMute();  // status words follow the voice too
  if (el.name === "history_keep") loadHistory();
  if (el.closest(".feature") || el.name === "worker" || el.name === "history_search") renderTools((await api().setup()).tools);  // a feature switched off takes its tool away
};

// Settings > Aam > Browser: the browsers on this PC and the chosen one's profiles
async function loadBrowsers() {
  const list = await api().browsers(), s = await api().setup(), f = form();
  const names = Object.keys(list), chosen = names.includes(s.browser) ? s.browser : names[0] || "";
  f.browser.replaceChildren(...(names.length ? names.map((n) => new Option(n, n)) : [new Option("Koi browser nahi mila: Windows ka default", "")]));
  f.browser.value = chosen;
  f.browser_profile.replaceChildren(new Option("Browser ki apni (aakhri istemal wali)", ""),
    ...(list[chosen] || []).map(([dir, label]) => new Option(label || dir, dir)));
  f.browser_profile.value = s.browser_profile;
}

// Settings > Aam > Echo cancellation and speech detection: status, the devices Windows uses now, and the echo test
async function loadAudio() {
  if (!catching) loadHotkey();
  const s = await api().echo_status(), where = `Mic: ${s.mic} · Speaker: ${s.speaker}`;
  $("#echo-status").textContent = !s.ready ? `⚠️ Package nahi chala (${s.missing}): mic pehle ki tarah, bina echo cancellation. ${where}`
    : s.on ? `✅ Chal rahi hai · ${where}` : `Band · ${where}`;
  if (s.test) $("#echo-result").textContent = `Pichhla test (${s.test.at}): ${s.test.text}`;
  const v = await api().vad_status();
  $("#vad-status").textContent = !v.ready ? `⚠️ Silero nahi chala (${v.problem}): purana volume wala tareeqa chal raha hai`
    : v.on ? "✅ Silero chal raha hai" : "Band: purana volume wala tareeqa";
  const t = await api().turn_status();
  $("#turn-status").textContent = !t.ready ? `⚠️ Smart Turn nahi chala (${t.problem}): 0.9 second khamoshi wala tareeqa chal raha hai`
    : t.on ? "✅ Smart Turn chal raha hai" : "Band: 0.9 second khamoshi wala tareeqa";
  const b = await api().bar_status();
  $("#bar-status").textContent = (!b.on ? "Bar band" : "✅ Bar on: window minimize karein to nazar aayegi")
    + (b.call ? ` · abhi ${b.call} mic use kar rahi hai${b.quiet ? ": JARVIS chup hai aur nahi sun raha" : ""}` : "");
  $("#bar-reset").disabled = !b.moved;
}
$("#bar-reset").onclick = async () => { await api().set("bar_at", null); loadAudio(); };
$("#echo-test").onclick = async () => {
  const button = $("#echo-test");
  button.disabled = true;
  $("#echo-result").textContent = "Test chal raha hai…";
  try {
    $("#echo-result").textContent = (await api().echo_test()).text;
  } finally {
    button.disabled = false;
  }
};

// Settings > Aam > Global shortcut: the key that works in every app
const MODIFIERS = { Control: "ctrl", Alt: "alt", Shift: "shift", Meta: "win" };
let catching = false;  // waiting for the user to press the new key
function showHotkey(h, text) {
  $("#hotkey-on").checked = h.on;
  $("#hotkey-key").textContent = h.key || "koi nahi";
  $("#hotkey-status").textContent = h.error ? `⚠️ ${h.error}` : text || (h.on ? "✅ Tayyar" : "Band");
}
const loadHotkey = async (...change) => showHotkey(await api().hotkey(...change));
function stopCatching(combo) {
  if (!catching) return;
  catching = false;
  $("#hotkey-change").textContent = "Key badlein";
  combo ? loadHotkey(combo, true) : loadHotkey();
}
$("#hotkey-on").onchange = () => loadHotkey(null, $("#hotkey-on").checked);
$("#hotkey-reset").onclick = () => loadHotkey("f9", true);
$("#hotkey-clear").onclick = () => loadHotkey("", false);
$("#hotkey-change").onclick = async () => {
  if (catching) return stopCatching();
  await api().hotkey_free();
  catching = true;
  $("#hotkey-change").textContent = "Ab nayi key dabayein… (Esc = rehne dein)";
};
$("#hotkey-change").onblur = () => stopCatching();
addEventListener("keydown", (ev) => {
  if (!catching) return;
  ev.preventDefault();
  ev.stopImmediatePropagation();  // Esc would close the Settings, Space would press the button
  if (ev.key in MODIFIERS) return;
  const mods = ["ctrl", "alt", "shift", "win"].filter((m, i) => [ev.ctrlKey, ev.altKey, ev.shiftKey, ev.metaKey][i]);
  stopCatching(ev.code === "Escape" ? "" : [...mods, ev.code.replace(/^(Key|Digit)/, "").toLowerCase()].join("+"));
}, true);
$("#hotkey-test").onclick = async () => {
  const h = await api().hotkey();
  if (h.error || !h.on) return showHotkey(h);
  $("#hotkey-test").disabled = true;
  $("#hotkey-status").textContent = `${h.key} daba kar chhorein, chahein to kisi aur app mein ja kar…`;
  showHotkey(h, await api().hotkey_test());
  $("#hotkey-test").disabled = false;
};

// Settings > Awareness: what JARVIS says by itself
async function loadAware(opened) {
  const a = await api().aware_status();
  $("#aware-status").textContent = !a.on ? "Band: kuch nahi dekha ja raha"
    : `${a.silent ? `🤫 On, magar abhi chup: ${a.silent}` : "✅ On"} · aaj ${a.count}/${a.limit} baatein${a.reads ? `, ${a.reads} dafa window parhi` : ""}`;
  $("#aware-hour").disabled = $("#aware-day").disabled = !a.on || a.paused;
  $("#aware-resume").disabled = !a.on || !a.paused;
  $("#aware-list").replaceChildren(...a.recent.map(([when, why]) => row([["when", when], ["what", why]], [])));
  if (!a.recent.length) $("#aware-list").innerHTML = '<li class="empty">Abhi tak khud se kuch nahi kaha.</li>';
  if (opened) $("#aware-apps").replaceChildren(...(await api().aware_open()).map((n) => new Option(n, n)));
}
for (const [id, minutes] of [["hour", 60], ["day", 1440], ["resume", 0]]) $(`#aware-${id}`).onclick = async () => { await api().aware_pause(minutes); loadAware(); };
$("#aware-reset").onclick = async () => { await api().aware_reset(); loadAware(); };
for (const [id, name] of [["skip", "aware_skip"], ["look", "aware_apps"]]) $(`#aware-add-${id}`).onclick = async () => {
  const app = $("#aware-apps").value, box = form()[name], has = box.value.split(",").map((w) => w.trim()).filter(Boolean);
  if (!app || has.includes(app)) return;
  box.value = [...has, app].join(", ");
  await api().set(name, box.value);
  loadAware();
};

// Settings > Baat-cheet: the transcripts of the conversations
async function loadHistory() {
  const words = $("#history-words").value.trim(), hits = await api().history_list(words);
  if (words !== $("#history-words").value.trim()) return;  // typed on meanwhile: the later search shows
  $("#history-list").replaceChildren(...hits.map((h) => {
    const li = row([["when", h.when], ["what", h.what]], []);
    const button = (label, title, act) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "ghost"; b.textContent = label; b.title = b.ariaLabel = title; b.onclick = act;
      li.append(b);
    };
    button("👁", "Yahin parhein", async () => {
      if (li.querySelector("pre")) return li.querySelector("pre").remove();
      const pre = document.createElement("pre");
      pre.textContent = await api().history_show(h.id, h.n);
      li.append(pre);
    });
    button("📂", "File kholein", () => api().open_folder(`Chats/${h.id}.md`));
    if (h.now) button("● Jaari", "Yeh baat-cheet abhi chal rahi hai", () => {});
    else button("▶ Jaari", "Yahin se aage baat karein", async () => { await api().history_resume(h.id); closeSettings(); });
    button("✕", "Hamesha ke liye mitayein", async () => {
      if (!confirm(`${h.when} wali poori baat-cheet hamesha ke liye mita dun?`)) return;
      const lines = await api().history_linked(h.id);
      await api().history_delete(h.id, !!lines && confirm(`JARVIS ki memory ki ${lines} line sirf isi baat-cheet se bani hain. Woh bhi mita dun?\n\nOK = woh bhi, Cancel = memory rehne dein`));
      loadHistory();
    });
    return li;
  }));
  if (!hits.length) $("#history-list").innerHTML = `<li class="empty">${words ? "Yeh lafz kisi baat-cheet mein nahi mile." : "Abhi koi baat-cheet save nahi."}</li>`;
}
let typingWords;
$("#history-words").oninput = () => { clearTimeout(typingWords); typingWords = setTimeout(loadHistory, 400); };
function showPrivate() {
  $("#private").textContent = secretly ? "🔓 Private khatam karein" : "🔒 Private shuru karein";
  setState(document.body.dataset.state);
}
$("#private").onclick = () => api().private(!secretly);

// Settings > Rokna aur ijazat: what runs now, and which apps JARVIS may work in
async function loadRunning(opened) {
  const jobs = await api().running();
  $("#running-list").replaceChildren(...jobs.map((j) => {
    const li = row([["when", j.id === "now" ? "abhi" : j.id], ["what", j.what]], []), b = document.createElement("button");
    b.type = "button"; b.className = "icon"; b.textContent = "⏹"; b.title = b.ariaLabel = `Sirf yeh rokein: ${j.what}`;
    b.onclick = async () => { await api().stop_one(j.id); setTimeout(loadRunning, 500); };
    li.append(b);
    return li;
  }));
  if (!jobs.length) $("#running-list").innerHTML = '<li class="empty">Abhi kuch nahi chal raha.</li>';
  $("#stop-all").disabled = !jobs.length;
  if (opened) $("#computer-open").replaceChildren(...(await api().computer_open()).map((n) => new Option(n, n)));
}
setInterval(() => { if (!$("#settings").hidden && !$("[data-pane=stop]").hidden) loadRunning(); }, 2000);
$("#stop-all").onclick = async () => { await api().stop_all(); setTimeout(loadRunning, 500); };
$("#computer-add").onclick = async () => {
  const app = $("#computer-open").value, box = form().computer_apps, has = box.value.split(",").map((w) => w.trim()).filter(Boolean);
  if (!app || has.includes(app)) return;
  box.value = [...has, app].join(", ");
  await api().set("computer_apps", box.value);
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
  await loadNotes();
}

// Settings > Memory: contradictions, topic notes, reviews and backups
function row(parts, buttons) {
  const li = document.createElement("li");
  for (const [cls, text] of parts) { const s = document.createElement("span"); s.className = cls; s.textContent = text; li.append(s); }
  for (const [label, title, act] of buttons) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "ghost"; b.textContent = label; b.title = b.ariaLabel = title;
    b.onclick = async () => { await act(); memoryDirty ? loadNotes() : loadMemory(); };
    li.append(b);
  }
  return li;
}
async function loadNotes() {
  const m = await api().memory_status();
  $("#doubts").hidden = !m.conflicts.length;
  $("#doubt-list").replaceChildren(...m.conflicts.map((c) => row([["what", `1) ${c.a}\n2) ${c.b}\n${c.why}`]], [
    ["1 sahi", "Pehli baat sahi hai, doosri hata dein", () => api().memory_settle(c.a, c.b, "a")],
    ["2 sahi", "Doosri baat sahi hai, pehli hata dein", () => api().memory_settle(c.a, c.b, "b")],
    ["Dono", "Dono rehne dein", () => api().memory_settle(c.a, c.b, "both")]])));
  $("#note-list").replaceChildren(...m.notes.map((n) => row([["when", n.updated], ["what", `${n.title}\n${n.about}`]], [
    ["📂", `"${n.title}" kholein`, () => api().open_folder(`Memory/${n.file}`)],
    [n.pinned ? "📌 Laga hai" : "📌", n.pinned ? "Pin hatayein: JARVIS phir se badal sakega" : "Pin: JARVIS khud na badle", () => api().memory_pin(n.file)],
    ["✕", `"${n.title}" mitayein`, () => confirm(`"${n.title}" mita dun? Backup mein rahega.`) && api().memory_delete(n.file)]])));
  if (!m.notes.length) $("#note-list").innerHTML = '<li class="empty">Abhi koi topic note nahi. Kisi project ya research par baat karne ke baad yahan banta hai.</li>';
  $("#backup-list").replaceChildren(...m.backups.map(([name, label]) => new Option(label, name)));
  for (const id of ["memory-undo", "backup-restore", "backup-clear"]) $(`#${id}`).disabled = !m.backups.length;
  $("#review-status").textContent = `Aaj ${m.used} review hue. ${m.last ? `Aakhri: ${m.last}` : "Abhi tak koi review nahi hua."}`;
}
$("#review-now").onclick = async () => {
  const button = $("#review-now");
  button.disabled = true;
  $("#review-status").textContent = "Review chal raha hai…";
  const said = await api().memory_review();
  if (!memoryDirty) await loadMemory(); else await loadNotes();
  $("#review-status").textContent = said;
  button.disabled = false;
};
for (const [id, ask, act] of [
  ["memory-undo", "Aakhri tabdeeli wapas lun?", () => api().memory_restore("")],
  ["backup-restore", "Memory aur notes is backup jaise kar dun? Abhi wali halat ka bhi backup ban jayega.", () => api().memory_restore($("#backup-list").value)],
  ["backup-clear", "Sab backups hamesha ke liye mita dun?", () => api().memory_clear_backups()]])
  $(`#${id}`).onclick = async () => {
    if (!confirm(ask)) return;
    const said = await act();
    await loadMemory();
    $("#backup-status").textContent = said || "✓ Backups mita diye";
  };
$("#memory-text").oninput = () => { memoryDirty = true; $("#memory-status").textContent = "Save nahi hua…"; };
$("#memory-reload").onclick = loadMemory;
$("#memory-save").onclick = async () => {
  const odd = await api().save_memory($("#memory-text").value);
  if (odd) {
    if (!confirm(`Is line mein password ya koi raaz lagta hai:\n\n${odd}\n\nAisi cheez [SECRET] aur [/SECRET] ke beech likhein, warna yeh har baat ke sath Google ko jati hai. Phir bhi aise hi save karun?`)) return;
    await api().save_memory($("#memory-text").value, true);
  }
  memoryDirty = false;
  await loadNotes();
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
  muted = s.muted;
  f.echo.checked = s.echo;
  f.vad.checked = s.vad;
  f.vad_level.value = s.vad_level;
  f.turn.checked = s.turn;
  f.turn_wait.value = s.turn_wait;
  for (const key of ["memory_review", "memory_model", "memory_limit", "bar_call", "aware_from", "aware_to", "aware_often", "aware_limit", "aware_skip", "aware_apps",
    "history_keep", "wake", "computer_scope", "computer_apps", "computer_ask", "goal_rounds", "goal_minutes"]) f[key].value = s[key];
  for (const key of ["bar", "bar_top", "aware", "aware_brief", "aware_window", "aware_cloud", "aware_keep", "history", "history_search", "history_recall", "interrupt"]) f[key].checked = s[key];
  secretly = s.private;
  showPrivate();
  loadBrowsers();
  for (const key of ["memory", "search", "reminders", "youtube", "computer", "goals"]) f[key].checked = s[key];
  $("#folder").textContent = s.folder;
  setState("idle");
  showMute();
  if (localStorage.chat) document.body.classList.add("nochat");
  renderTools(s.tools);
});
