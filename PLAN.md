# JARVIS v2 — Plan

> **13 Dec 2026 · Antigravity (Option C)** — Settings > Antigravity mein baat karne wala dimagh aur background worker alag chune jaate hain. Dimagh ke liye SDK default hai. SDK jawab na de sake to Classic usi sawal ko sambhalta hai. Worker ke liye Auto pehle CLI dekhta hai, phir SDK. Dono ke quota, cancel aur kaam jaari rakhne ke offline tests `test_jarvis.py` mein hain. **14 Dec live tasdeeq (SDK):** dimagh tool ke saath, lambi kahani khud, stop 2 s mein; SDK worker ne file banai, chalai aur report di; cancel 0.5 s. CLI ne bhi ek asli job poori ki. Live mein mile aur theek hue: (1) chhote 8.3 folder naam (`SALARP~1`) pe engine file likhne nahi deta tha, ab asli lamba naam; (2) Google 503 pe engine kabhi chup ho jaata tha, ab 90 s ki khamoshi pe kaam agle model pe (Haan/Nahi ya JARVIS ka tool chal raha ho to khamoshi nahi ginti); 503 pura model aaram karta hai, sirf ek key nahi; worker ka teesra model `gemini-2.5-flash`; (3) wada pakar sirf chhote (40 lafz tak) jawab pe, lambi kahani ab nahi katti; (4) chat wala jawab (kahani, wazahat) worker ko nahi jaata. Baqi: asli quota khatam hone pe CLI↔SDK transfer (sirf offline test); "ruko" ke waqt pehle se chalta tool (jaise worker start) poora ho jaata hai: Feature 04 mein.

> **Status (2026-12-11):** Is round (commit nahi hua): **picture wala hadsa (22:28–22:33)**: JARVIS ne image links yaad se ghar liye, ek ladki ki tasveer ko "shah_rukh_khan.jpg" naam diya aur "sahi picture" kaha; har click pe bola. Fix: `download` tool (sirf woh link jo search/page/user se aaya; asli type se naam; tasveer ho to Gemini batata hai us mein kya hai), `web_search images=True`, `browser images`, 3 nakaam koshishon / dohrayi call pe agent ko note, `run_command` exit code batata hai, `say` 20 s mein ek dafa, prompt mein sachchai ke qaide. Live: Shah Rukh Khan aur billi ki tasveer 3-4 qadam mein, sahi. system prompt dobara likha (structured, bina misaalon ke; "Current information" ka aam tareeqa: search → asal source → primary/naya maano → code se pehle version aur docs), `web_search` mein `recent / site / thorough`, har search ke nateeje ke saath tasdeeq ki hidayat, tool descriptions aur Settings ke texts aam aur professional. Stonic ka muqabla: `refrences jarvis\stonic-analysis\10-feature-comparison.md`. v2.4 (commit `f7a5da3`): Phase 4 (A+B): pakki memory (JARVIS khud likhta hai, aap Settings mein badalte hain; password/key/card khud chhupte hain), reminders aur waqt pe kaam (restart ke baad bhi; band tha to "late" bata deta hai), waqt ka ehsaas (ghante bhar se zyada ghaib → do lafz, taqreer nahi), web search, PDF/Word/Excel (scanned PDF bhi), YouTube chalana + download (yt-dlp), computer use (mouse/keyboard, default band), `Documents\JARVIS Home` folder, poora Settings page (5 tab). v2.3 (commit `8b3532e`): Phase 3: "Jarvis ruko / bas karo / stop" se awaaz aur kaam rukta hai, hands-free kaam ke dauran bhi sunta hai, nayi baat purana kaam rokti hai, bina "Jarvis" wali begaani baat pe chup. Kaam ke beech bolta hai (`say`), files likhta hai (`write_file`), apna tool loop (beech mein key busy ho to kaam dobara nahi hota), poora jawab ek TTS request mein, mic ki awaz pe robot hilta hai, `jarvis.log`. v2.2: Stonic AI jaisi awaaz (Gemini 3.8 TTS), developer persona, captcha handling, naya chat panel. v2.1: Settings (3 command modes), voice mode (hands-free / push-to-talk), browser tool, local model fallback. `test_jarvis.py` (offline + `--live`) pass.
> **Chalana:** `RUN.bat` pe double-click (ya `.venv\Scripts\python main.py`).
> **Jagah:** `Documents\jarvis` · GitHub: `mrhidden313/jarvis` (sirf v2)
> **Purana version (v1):** `Documents\jarvis 2\version 1\` — poori git history ke saath, sirf reference

---

## 1. Maqsad

Personal desktop assistant — sirf apne istemal ke liye, commercial nahi.

1. **Saaf interface** — ek window, pehli nazar mein samajh aaye.
2. **Baat samjhe** — Urdu, Hindi, English, aur in ka mix.
3. **Kam tools, lekin pakke** — jo har dafa kaam karein.

Naya tool sirf tab aayega jab asal mein zaroorat pade.

---

## 2. Tools — 17

| # | Tool | Kaam | Hifazat |
|---|------|------|---------|
| 1 | `run_command` | PowerShell command; 2 min tak intezaar; fail ho to `(exit code N)` saath aata hai. App/window/server `Start-Process` se (warna JARVIS app band hone tak atka rehta tha, 2026-12-11) | Command mode ke mutabiq (neeche) |
| 2 | `list_folder` | Folder mein kya hai (size, tareekh) | Sirf parhna |
| 3 | `read_file` | Text file, aur PDF (scanned bhi: Gemini parhta hai), Word `.docx`, Excel `.xlsx`, aur **web page URL se** (docs, article: Tavily extract, saaf text, 10 min cache); 150 lines ek dafa. Parha hua sirf is baat-cheet mein rehta hai, memory.md mein nahi | Sirf parhna; 20 MB se bari nahi; purani `.doc/.xls` pe "docx mein save karein" |
| 4 | `find_files` | Naam se dhoondna (10 s / 50 nateejay tak) | Sirf parhna |
| 5 | `open_item` | File, folder ya app kholna | .exe/.bat/.ps1 jaisi chalne wali file pe poochta hai ("Kabhi mat poochho" ke ilawa) |
| 6 | `open_chrome` | Aap ke apne Chrome mein link ya Google search (aap ke dekhne ke liye) | — |
| 7 | `web_search` | Peeche peeche **Tavily** se (`TAVILY_API_KEY` `.env` mein, 1000/mahina free): chhota jawab + top 5 results; user ko sirf nateeja. `show=True` ("Chrome khula rakho"): JARVIS ki Chrome window mein Google search, khuli rehti hai, aage `browser` se. Tavily key khatam → Tavily keyless → Gemini Google Search (sirf paid key) → Chrome. Filters: `recent` (day/week/month/year), `site` (ek domain), `thorough` (gehri search), `images` (tasveerein: kis page se, kya dikhati hai, link). Prompt ka tareeqa: search → asal source (`read_file` URL) → primary aur naya source maana jaata hai → code se pehle version aur docs ki tasdeeq | Switch: Settings > Features (web pages parhna bhi isi se) |
| 8 | `youtube` | play (aap ke Chrome mein), search (top 5), download_video (1080p mp4) / download_audio (mp3) `JARVIS Home\Downloads` mein, peeche chalta hai aur khatam pe batata hai; pause / next (media keys) | Switch |
| 9 | `browser` | JARVIS ka apna Chrome (Playwright): open, read, click, type, screenshot, scroll, back, images (screen ki tasveerein un ke links ke saath, bari pehle) | Send/Buy/Delete/Post jaise button pe poochta hai |
| 10 | `screenshot` | Screen dekh kar sawal ka jawab | Tasveer history mein nahi jaati |
| 11 | `computer` | Mouse aur keyboard: look, click, double/right click, move, type, key, scroll, drag. Cheez lafzon mein batata hai ("neela Save button"), Gemini screenshot pe 0-1000 grid mein dhoondta hai (Gemini ka computer-use model free keys pe 429), click Windows `SendInput` se (DPI/monitors ka asar nahi). Kaam ke dauran screen ke kinare narangi chamakte hain + upar qadam (`overlay.py`: clicks aar-paar, screenshots mein nazar nahi aata) | **Default band.** Mouse hilaya to agla qadam nahi, poochhta hai. Send/Delete/Buy jaisa click Hifazat mode ke mutabiq |
| 12 | `write_file` | Text file banana ya badalna (code, notes, html); folder khud banta hai | Purani file badalne pe poochta hai ("sirf khatarnak pe" mode mein) |
| 13 | `memory` | add / remove: pakki baat ek line mein `JARVIS Home\memory.md` mein (aadat, pasand, log, jagah). Khud, bina poochhe; har message ke saath brain ko jaati hai | Password, API key, PIN/OTP/CVV, card number khud `[hidden]`; CNIC/phone nahi chhupte. Switch |
| 14 | `reminder` | add (waqt + baat, once/hourly/daily/weekdays/weekly) / list / remove. Waqt aane pe JARVIS batata hai ya kaam karta hai ("har subah 9 baje mausam batana") | Switch |
| 15 | `say` | Kaam ke beech ek line bolna: shuru mein plan, phir sirf bare qadam pe | 20 s se pehle doosri line nahi bolti (har click pe bolna TTS quota kha gaya tha) |
| 16 | `download` | Web se file (tasveer, PDF, zip, installer) `JARVIS Home\Downloads` mein; naam file ki asli qism se; tasveer ho to Gemini ek jumle mein batata hai us mein kya hai, taake JARVIS ghalat tasveer ko sahi na kahe | Sirf woh link jo search result, parhe page ya user ke message mein aaya (yaad se ghara link mana); web page ya kharab tasveer mana; 300 MB had; purani file nahi mitti, (2) lagta hai |
| 17 | `worker` | Antigravity CLI ya SDK ko lamba kaam dena. `start` mein task, context, done_when, folder, effort aur backend. `message` se hidayat, `cancel` se rokna aur `status` se haal maloom karna. | Settings > Antigravity mein switch default band hai. Terminal commands par Hifazat mode lagta hai. |

**Phansne se bachao (agent loop):** bilkul wohi call wohi nateeja de, ya 3 koshishen lagataar nakaam hon, to nateeje ke saath note jaata hai: "tareeqa badlo ya user ko saaf batao".

**Feature switches (Settings > Features):** memory, web search, reminders, YouTube on; computer use off. Band feature ka tool brain ko milta hi nahi (quota bhi nahi lagta). PDF/Word/Excel hamesha on.

**Events:** reminder ka waqt, ya download khatam: chalta kaam nahi rukta; line mein lag kar baad mein brain ko "event" ke taur pe jaata hai, aur woh Urdu mein batata hai. Chat mein 🔔.

**Background worker (Phase 6, 2026-12-13)**
- **SDK** (`jarvis/antigravity.py`) Gemini API keys par chalta hai. CLI sign-in ke baghair bhi use kar sakte hain. Chat aur job ke models ka haal alag dikhaya jaata hai.
- **Kaam ki tabdeeli** — Ek waqt mein ek worker. Pehla raasta shuru se dastiyab na ho to doosra dekha jaata hai. Beech mein quota khatam ho to usi job aur folder mein doosra worker ek dafa zimmedari le sakta hai. Cancel ya inkaar par kaam aage nahi jaata.
- **CLI** (`agy`) Google sign-in aur Antigravity app ka quota istemal karta hai. Neeche CLI ke raabte aur login ki tafseel hai.
- Raabta **ACP** se (`agy acp`: JSON-RPC, stdin/stdout, koi window nahi). Ek agy process sab kaamon ke liye; 10 min khali rahe to band. Har kaam ka apna session; JARVIS dobara chale to `session/resume` se wahi baat-cheet aage.
- **Brief** (kaam/context/kahan/kab poora) → agy; us ke qadam (plan, kaunsi file, kaunsi command) Live Logs mein aur plan ka har mukammal hissa chat mein "🛠"; aakhir mein report `STATUS: done | failed | needs_input` + SUMMARY/FILES/CHECKED/OPEN. Worker ke rules `jarvis/skills/worker-rules.md` (agy ke system prompt mein jurte hain); JARVIS ke liye tareeqa `jarvis/skills/antigravity-worker.md` (sirf jab switch on).
- **Hifazat:** agy ka data alag folder `JARVIS Home\Worker` mein (`--gemini-dir`), wahan `toolPermission: request-review`: har command ki ijazat JARVIS se maangta hai aur JARVIS Hifazat mode ke mutabiq Haan/Nahi karta hai. User ki apni agy settings (`always-proceed`) aur global AGENTS.md worker pe nahi lagtin. Nahi kaha to agy ruk jaata hai → `needs_input`, JARVIS user se poochta hai.
- **Login** — Settings > Antigravity mein "Continue with Google" CLI ka browser login kholta hai. Account badalne ya disconnect karne se Antigravity app bhi sign out hoti hai.
- **Quota** — CLI ki had poori ho aur SDK bhi dastiyab na ho to JARVIS wajah aur maloom hone par quota dobara milne ka waqt batata hai.
- **Wada pakar (2026-12-12):** live test mein flash-lite ne "abhi banata hoon" kaha aur koi tool nahi chalaya. Ab user ke message pe jawab sirf wada ho aur koi tool na chale to ek dafa yaad dilaya jaata hai; doosri dafa nahi (loop nahi). Sirf chhote jawab (40 lafz tak) pe: lamba jawab khud jawab hai (2026-12-14, kahani kat gayi thi).
- Har kaam ki file `JARVIS Home\Jobs\wN.json` (aakhri 200); JARVIS band hone pe chalta kaam `interrupted`.

**Waqt ka ehsaas:** pichhli baat se ghanta+ guzra ho to message ke saath "the user was away 5 hours" jaata hai; JARVIS chahe to chand lafzon mein zikr karta hai, taqreer nahi.

Waqt/tareekh ke liye tool nahi — har message ke sath khud jaati hai.

**Command modes (⚙ Settings):**

| Mode | Kab poochta hai |
|------|-----------------|
| Har kaam pe poochho | Har command, har chalne wali file, browser ka har click/type |
| Sirf khatarnak pe (default) | Sirf woh command jo kuch badle (delete, likhna, band karna, install…); `Get-*`, `dir`, `ipconfig` jaisi sirf dekhne wali seedhi chalti hain. Shak ho to poochta hai |
| Kabhi mat poochho | Kabhi nahi |

**Browser:** alag profile (`.chrome-jarvis/`) — ek dafa claude.ai waghaira pe login karo, yaad rahega. Web page ka text "maloomat" hai, hukm nahi (prompt injection se bachao).

---

## 3. Kaise kaam karta hai

```
Mic ──► gemini-3.5-transcribe-live: bolte hue alfaaz robot ke neeche, aakhri text bolna khatam hone ke ~0.6–1.2 s baad
        (live na chale to purana batch Gemini; likha hua message ye qadam chhor deta hai)
            │
            ▼
Code: zuban ka faisla (Urdu alfaaz ya script → Urdu, warna English)
            │
            ▼
Gemini agent ── tool chahiye? ──► tool ──► result wapas (apna loop, 50 steps tak; har step apni key/model chunta hai)
            │   sab keys khatam → local qwen3.5:4b (Ollama), wahi tools
            ▼
Jawab: Roman Urdu ya English, [tone] aur [sound] marks ke saath (chat mein marks nahi dikhte)
            │
            ▼
Gemini 3.8 TTS streaming (Aoede female · Charon male) ──► speaker
   har key khatam → gemini-3.8-live → Edge TTS
```

- **Models (is tarteeb se):** `gemini-3.5-flash-lite` → `gemini-2.5-flash` (sirf key 1; naye accounts pe band) → `gemini-3.6-flash`. Badalna ho to `.env` mein `GEMINI_MODELS`.
- **5 keys** (`GEMINI_API_KEY`, `GEMINI_API_KEY_2` … `_5`, alag accounts):
  429 (had poori) ya 404 (is account pe band) → wo key aaram karti hai, agli key; 503 (busy, ~5 s baad aata hai) → wo key 1 minute aaram, agli key; 504 ya timeout → agla model. Chat ka timeout 60 s (ek step poori file likhta hai), baaki 15 s.
- **Free tier:** har account, har model: **500 calls/din** + per-minute had. Ek voice turn = 2–3 calls.

**Kya aap ke PC pe hota hai, kya cloud pe:**

| Kaam | Kahan | Gemini quota lagta hai? |
|------|-------|------------------------|
| Mic se record, awaz bajana | Aap ka PC | Nahi |
| Awaz → text (STT) | Gemini Live (cloud): awaz bolte waqt hi jaati hai, text ~0.6–1.2 s baad; shor par 2.5 s intezaar, phir kuch nahi | Haan, 1 live session (hands-free mein har jumla, chahe JARVIS ke liye na ho) |
| Sochna, tool chunna | Gemini (cloud); keys khatam → qwen3.5:4b aap ke GPU pe | Haan / local pe nahi |
| Tools (files, terminal, Chrome) | Aap ka PC | Nahi |
| Screenshot samajhna | Gemini (cloud); khatam → qwen3.5:4b (dekh bhi sakta hai) | Haan / local pe nahi |
| Text → awaz (TTS) | Gemini 3.8 TTS (cloud, streaming, pehli awaz ~1 s); fallback Edge (free, key nahi) | Haan, alag TTS quota: 3 requests/minute aur **10 requests/din** har key har model (free); is liye poora jawab ek request mein, har tone alag part. Din ki had khatam → `gemini-3.8-live` (seedhi awaz) |

**Voice mode (⚙ Settings):**
- **Band (default):** Space (ya 🎤) daba kar rakho, bolo, chhod do → bhej deta hai. Likha hua jumla robot ke neeche dikhta hai.
- **Hands-free:** hamesha sunta hai, JARVIS ke kaam karte aur bolte waqt bhi; jis baat mein "Jarvis" ho woh bhejta hai. Kaam/bolne ke dauran sirf "Jarvis …" (naya hukum, purana kaam agle step pe rukta hai) ya rokne ka lafz maana jata hai, taake apni awaaz pe amal na kare (headset ke saath behtar; speakers pe apni awaaz har jumle pe ek live session kharch karti hai). Jawab ke baad 30 s tak "Jarvis" kehna zaroori nahi; bina "Jarvis" wali baat robot ke neeche "chhod di" dikhati hai. Bina "Jarvis" wali baat (30 s ke andar) Gemini ko "open mic, no name" ke saath jaati hai; JARVIS se na ho to jawab `<quiet>`: kuch nahi bolta.
- **Rokna (Phase 3):** "ruko", "bas karo", "band karo", "stop", "chup" (Roman, Urdu, Hindi), pehla lafz aur 3 lafz tak; "Chrome band karo" hukum hai, stop nahi. Space dabana ya nayi baat likhna bhi purana kaam rokta hai. Jo ho chuka woh history mein rehta hai, "aage chalo" se wahin se jaari (live test: 1 file ke baad roka, phir baqi 2 bani, pehli dobara nahi).
- Chrome ka speech recognition aazmaya: WebView2 mein `not-allowed`, Chrome app window mein bina nateeje band.
- Whisper small (GPU) aazmaya aur hataya (2026-12-11): user ki asli Urdu awaz pe kisi aur zuban jaisa likhta tha. Gemini STT Urdu ko sahi Roman Urdu mein likhta hai.
- Live models sirf API version `v1alpha` par dikhte hain (`gemini-3.8-live`, `gemini-3.5-transcribe-live`); v1beta par chhupe the, is liye pehle "nahi hain" likha tha.
- **Live sunna (Phase 2, 2026-12-11, Stonic ka tareeqa):** pehle lafz se (0.5 s pehle ki awaaz samet) 0.1 s ke tukre stream; khatam par `audio_stream_end`. Hints `ur-PK, en-US`: aakhri text aksar Roman Urdu, kabhi Urdu script. Waqfe ke baad Google jumla khud pakka kar deta hai, is liye end ke 1 s baad kuch adhoora na ho to foran aage. Aap ki asli recordings par: 0.6–1.2 s, shor par khali (purana batch "00:00" ghadta tha).
- Pehle asli istemal mein Gemini ne "0", "baramulla", "is a murgi ka ahsaas dilao" likha.
- **Sabaq (2026-12-11):** STT prompt mein mauzu ke alfaaz (Chrome, WhatsApp…) aur misaal jumla daala to Gemini ne **shor mein se wahi jumle ghar diye** ("Jarvis mera Downloads folder kholo") aur JARVIS ne un pe amal kiya. Wapas v2.0 wala saada prompt; `<noise>` / `[Music]` = kuch nahi suna. STT prompt mein kabhi misaal ya mauzu ke alfaaz nahi.
- Aakhri 20 recordings `heard/` mein + log mein `peak`: saaf awaz ~10000, kamzor ~4000 (ghalat likha), ~800 = shor.
- Chhota/ajeeb text → Urdu jawab. Agent khud poora kaam kare (50 steps tak, kaam ke beech `say` se bataye, "let me know" nahi), lekin samajh na aaye ya ghalat andaze se nuqsan ho sakta ho to poochhe.

**GPU (GTX 1660 Super, 6 GB):** qwen3.5:4b 3.4 GB sirf jab Gemini khatam ho (5 min baad Ollama khud utaar deta hai).

---

## 4. Context — Claude Code jaisa: chhota, sasta, kaam ka

1. **Tool output ki had:** 4,000 characters (shuru + aakhir), beech ka kata.
2. **Purane tool results:** agle sawal pe 300 characters ka stub — sirf taaza turn ka poora output.
3. **Compaction:** prompt 16k tokens se bara ho to purani baat 150 alfaaz ki summary ban kar system prompt mein; aakhri 3 turn poore. Jawab bolne ke *baad* chalti hai; fail ho to kuch nahi kat-ta.
4. **Memory, do qism:** chhoti = yeh baat-cheet (purani baatein summary ban jaati hain; parhi hui files bhi yahin). Pakki = `JARVIS Home\memory.md`: JARVIS `memory` tool se khud likhta hai, aap Settings > Memory mein dekh/badal/save karte hain; har message ke saath jaati hai (CLAUDE.md jaisa).
5. **RAG nahi:** vector DB ki jagah agent khud `find_files` → `read_file` se dhoondta hai — Claude Code ka tareeqa. Na database, na embeddings, na extra RAM.
6. **System prompt static** (waqt user message mein) → Gemini ki implicit caching ke liye.

---

## 5. Interface

```
┌──────────┬───────────────────────────┬────────────────┐
│ JARVIS   │         [ robot ]         │ Chat           │
│[Settings]│      Sun raha hoon…       │                │
│ Tools(8) │  "jaarvis, waqt kya hai"  │                │
│          ├───────────────────────────┤                │
│          │ LIVE LOGS                 │                │
│ [Chat    │ 10:41 tool list_folder…   │                │
│ chhupao] │ 10:41 llm  chat · 1.1s …  │                │
│ [Nayi    │                           │                │
│  baat]   │                           │ [likhein][🎤][➤]│
└──────────┴───────────────────────────┴────────────────┘
```

- **Robot:** `jarvis/ui/avatar.png` — koi bhi PNG rakh do (larki ki tasveer bhi).
- **Subtitle:** robot ke neeche — aap bolte hue (neela) aur JARVIS ka jawab.
- **Chat chhupao:** sirf robot + logs; yaad rehta hai.
- **Logs:** aap ne kya kaha, kya bheja, kaunsa tool, kitne tokens/second, errors.
- **Status:** Ready · Sun raha hoon · Soch raha hoon · Bol raha hoon.

---

## 6. Files (Python ~1,900 lines, UI ~500; v1: 45,000)

```
jarvis/
├── RUN.bat              # double-click se start
├── main.py              # window, UI ka bridge, worker thread
├── jarvis/
│   ├── core.py          # .env, settings, UI events, confirm + command mode
│   ├── agent.py         # Gemini agent, local fallback, context, vision
│   ├── tools.py         # 17 tools + read-only command check + memory ki hifazat (redact)
│   ├── antigravity.py   # SDK sessions, model aur API key ki dastiyabi, dimagh
│   ├── worker.py        # CLI aur SDK jobs, ACP, quota aur transfer
│   ├── skills/          # worker-rules.md (agy ke liye), antigravity-worker.md (JARVIS ke liye)
│   ├── reminders.py     # reminders.json: add/due/remove, repeat, late
│   ├── screen.py        # mouse/keyboard (SendInput), screenshot, overlay ka control
│   ├── overlay.py       # narangi chamak + qadam card (alag process, tkinter)
│   ├── voice.py         # mic + live kaan + Gemini TTS (dono Stonic jaise), Edge fallback
│   └── ui/              # index.html, style.css, app.js, avatar.png
├── jarvis.log           # Live logs ki copy, masla dhoondne ke liye (git mein nahi; 2 MB pe jarvis.old.log)
Documents\JARVIS Home\     # JARVIS ka apna ghar (git se bahar; JARVIS_HOME se badla ja sakta hai, tests yahi karte hain)
├── memory.md            # pakki memory
├── settings.json        # Settings page ki har cheez
├── reminders.json
├── Chats\YYYY-MM-DD.md   # har baat-cheet, roz ki file
├── Downloads\           # YouTube waghaira
├── Jobs\                # worker ke kaam (wN.json)
├── Worker\              # agy ka JARVIS wala data/settings (request-review)
└── Work\                # JARVIS ki banayi files

jarvis/ (baqi)
├── persona.md           # developer (Mr. Farman) ki maloomat; JARVIS sirf poochhne par parhta hai
├── test_jarvis.py       # offline; --live = Gemini + TTS bhi
├── .env                 # GEMINI_API_KEY — git mein kabhi nahi
└── requirements.txt
```

**Packages** — `requirements.txt` mein `google-antigravity` samet tamam Python packages hain. ffmpeg ho to mp3 aur 1080p, warna asli audio file aur 720p tak.
**Bahar:** Ollama (winget) + `qwen3.5:4b` (3.4 GB, C: SSD pe — E: HDD pe load ~40 s hota). Browser: aap ka installed Chrome (`channel="chrome"`, alag download nahi).

---

## 7. Aage — pending (aap ki list, 2026-12-11)

**Tajweez shuda tarteeb** (tafseel aur har item ki wajah: `10-feature-comparison.md` section 4, 6, 7):
Phase 5 bunyaad (background jobs, kaam ke beech hidayat, "kabhi nahi" list) → Phase 6 AI-to-AI (Talker + Worker, JSON protocol) → Phase 7 awaaz (echo cancel, Silero VAD, bani hui lines, floor) → Phase 8 computer use v2 → Phase 9 chhote features → Phase 10 MCP, Visual Hub, neeche wali list.

Aap ki purani list:

- **Awareness** (screen/mahaul ka khayal) — Settings mein on/off (off = tokens bachte hain).
- **Face lock + hand gestures** — laptop ke camera pe (is PC pe camera nahi).
- **Avatar video** (larki) aur **cinema** mode.
- **Pehle se bani awaaz ki lines** (optional) — installable software ke waqt.
- **Installable software** (installer).
- Global hotkey (abhi Space sirf jab JARVIS window samne ho).

---

## 8. Rules — v1 wali galtiyan dobara nahi

1. **Naya tool sirf zaroorat pe.** AI ko "advanced bana do" nahi — har feature ka saaf kaam likh kar do.
2. **Har tool ka test.** v1 mein ek line ki ghalti ne Gemini pe saare tools tod diye the, aur kisi ko pata nahi chala.
3. **Khatarnak kaam se pehle confirm.** Awaz galat sun sakti hai; delete wapas nahi hota.
4. **Pehle chale, phir sundar.** UI aakhri qadam hai.
5. **Key sirf `.env` mein**, git mein kabhi nahi.

---

## 9. v1 se kya NAHI liya

- 263 tools / 58 plugins — Blender, Discord, Slack, WhatsApp, Spotify, GitHub, email, calendar,
  habits, pomodoro, QR, image generation, macros, SSH, MCP, waghaira
- 9 AI providers + router + llama.cpp settings
- Local Whisper + torch — `medium.en` sirf English samajhta hai; Urdu ko random English bana deta tha
  (v1 ke DB se: "There is a brand new customer.", "Jukli Bani.", "Clear interface, by T.G.")
- 3D GLSL orb, overlays, subtitles, 10+ dialogs, setup wizard, themes
- Local HTTP API, OAuth server, event bus, 1.8 GB exe installer

**Concept jo lenge (code nahi):** Edge TTS · khatarnak kaam pe confirm · tool loop ki limit · keys `.env` mein

---

## 10. Faisle

- [x] Zuban: Roman Urdu mein likhe aur bole; English mein bolo to English.
- [x] Awaz: Gemini 3.8 TTS, Stonic AI wali (2026-12-11): Male Charon, Female Aoede; Edge sirf fallback. Urdu grammar awaz ke hisaab se (karta / karti).
- [x] Terminal: Settings mein 3 modes; default "sirf khatarnak pe" (2026-12-11).
- [x] STT: Gemini Live, Stonic jaisa (2026-12-11); batch Gemini fallback. Chrome nahi chala; Whisper user ki Urdu pe bekaar tha, user ne hatwaya.
- [x] Local model: sirf ek — `qwen3.5:4b` (tools + vision, 6 GB GPU mein poora).
- [x] Right sidebar = chat: upar ＋ nayi baat-cheet, ✕ chhupao. Left ke neeche user ka naam (Settings, warna PC ka naam).
- [x] Persona: har prompt mein sirf "Mr. Farman ne banaya"; baaki `persona.md` sirf poochhne par.
- [x] Browser: Chrome hi (Stonic ke paas web automation ka browser hai hi nahi). Automation ke nishaan band; captcha aaye to user hal kare, JARVIS intezaar kar ke aage chale. Phir bhi masla ho to Camoufox.
- [x] Lambe kaam (2026-12-11): SDK ka automatic tool loop hataya; beech mein 503/429 aane pe woh poora kaam shuru se dobara karta tha (files dobara, baatein dobara). Ab har step alag. Test: 3 files wali todo app 22 s. Khali jawab aaye to ek dafa dobara poochhta hai (wajah log mein). Aam baat-cheet mein `say` nahi (ek round trip). Kaam ke baad jawab: ho gaya, kya kiya, kahan, kaise chalana hai.
- [x] Worker (2026-12-12): Antigravity CLI (`agy`), OpenCode nahi; Google login + effort low/medium/high. Raabta ACP se (headless `-p` mein beech ki hidayat aur ijazat nahi hoti). Login app ke saath shared.
- [x] GitHub: isi repo (`mrhidden313/jarvis`) mein; v1 wahan se history samet hataya (2026-12-10).

---

## Appendix — tests (2026-12-10)

| Test | Nateeja |
|------|---------|
| gemini-2.5-flash, chhota prompt | ~0.6 s (pehli call 3.6 s) |
| Agent turn, 1 tool | aam taur pe 1.0–1.6 s; Google pe load ho to 6–15 s |
| gemini-3.5-flash-lite | ~0.7 s — fallback |
| gemini-3.5-flash | latak jata hai (504) — nahi liya |
| gemini-2.5-pro, 2.5-flash-lite, flash-latest | 404 (band) |
| Zuban: 16 turn Urdu/English adal-badal | 16/16 sahi (faisla code karta hai) |
| Urdu TTS → Gemini STT | "Jarvis, kya waqt hua hai?" ✓ |
| Mic (HP DHE-8008U), kamre ka shor | RMS 0–70; bolne ki had 300 |
| Free tier | har model: 15 calls/minute aur 500 calls/din; had pe 429 → agli key/model |
| Keys 2–5 (naye accounts) | `gemini-2.5-flash` = 404 "no longer available to new users"; Google `gemini-3.5-flash-lite` batata hai |
| gemini-3.5-flash-lite (primary) | zuban 16/16 sahi; aam taur pe 0.6–4 s, Google pe load ho to 8–20 s |
| gemini-3.6-flash | chalta hai, lekin aksar 503/504 — teesre number pe |
| Whisper small, CPU (int8) | 4 s awaz → 6 s — live ke liye bohat slow |
| Whisper small, GPU (int8_float16) | 4.6 s awaz → 0.28 s; computer ki awaz pe theek, user ki asli Urdu pe ghalat → hataya |
| Gemini STT (dobara, 2026-12-11) | Urdu TTS → "Jarvis mere downloads folder mein sabse nayi file kaun si hai?" ✓ · English ✓ |
| qwen3.5:4b (Ollama 0.40, 100% GPU) | tool step ~1.5 s, ~50 tok/s; pehla load ~25 s; Urdu + `<ur>` theek |
| Chrome speech recognition | WebView2: `not-allowed`; Chrome `--app`: awaz pahunchi, nateeja khali |
| Browser tool | read / type / click by number ✓; "Delete account" pe poocha ✓ |
| C: safai (2026-12-11) | 13.2 GB: TEMP (7.8 GB hyperframes cache), npm `_cacache` 4.6 GB, pip cache, CrashDumps |

**Edge TTS awazen (free):**
- Urdu: Asad (M) · Uzma (F)
- Hindi: Madhur (M) · Swara (F)
- English UK: Ryan (M) · Thomas (M) · Sonia (F) · Libby (F)
- English India: Prabhat (M) · Neerja (F)
- Multilingual (kai zubanen): Andrew, Brian (M) · Ava, Emma (F)
