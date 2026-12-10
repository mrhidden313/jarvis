# JARVIS v2 — Plan

> **Status (2026-12-10):** v2.0 ban gaya aur test ho gaya — `test_jarvis.py` (offline + `--live`) pass.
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

## 2. Tools — sirf 7

| # | Tool | Kaam | Hifazat |
|---|------|------|---------|
| 1 | `run_command` | PowerShell command | **Har** command pehle window mein dikhegi, **Haan** pe hi chalegi |
| 2 | `list_folder` | Folder mein kya hai (size, tareekh) | Sirf parhna |
| 3 | `read_file` | Text file, 150 lines ek dafa | Sirf parhna; 20 MB se bari nahi |
| 4 | `find_files` | Naam se dhoondna (10 s / 50 nateejay tak) | Sirf parhna |
| 5 | `open_item` | File, folder ya app kholna | .exe/.bat/.ps1 jaisi chalne wali file pe confirm |
| 6 | `open_chrome` | Chrome mein link ya Google search | — |
| 7 | `screenshot` | Screen dekh kar sawal ka jawab | Tasveer history mein nahi jaati |

Waqt/tareekh ke liye tool nahi — har message ke sath khud jaati hai.

---

## 3. Kaise kaam karta hai

```
Mic ──► Gemini: awaz → Roman Urdu text   (likha hua message ye qadam chhor deta hai)
            │
            ▼
Code: zuban ka faisla (Urdu alfaaz ya script → Urdu, warna English)
            │
            ▼
Gemini agent ── tool chahiye? ──► tool ──► result wapas (max 8 round)
            │
            ▼
Jawab: Roman Urdu (screen) + <ur>اردو</ur> (awaz)   ya   English
            │
            ▼
Edge TTS (Asad/Uzma Urdu · Ryan/Sonia English) ──► speaker
```

- **Model:** `gemini-2.5-flash`, thinking off (~1 s/call). **Fallback:** `gemini-3.5-flash-lite`.
- **Fallback kab:** 500/503 (ek retry ke baad), 429 (free limit), 404 (model band), 504 (15 s timeout).
- **Free tier:** har model ki per-minute/per-day limit hai; ek voice turn = 2–3 calls.

---

## 4. Context — Claude Code jaisa: chhota, sasta, kaam ka

1. **Tool output ki had:** 4,000 characters (shuru + aakhir), beech ka kata.
2. **Purane tool results:** agle sawal pe 300 characters ka stub — sirf taaza turn ka poora output.
3. **Compaction:** prompt 16k tokens se bara ho to purani baat 150 alfaaz ki summary ban kar system prompt mein; aakhri 3 turn poore. Jawab bolne ke *baad* chalti hai; fail ho to kuch nahi kat-ta.
4. **Memory:** `memory.md` mein jo likho (comment ke bahar), har baat-cheet mein yaad (CLAUDE.md jaisa).
5. **RAG nahi:** vector DB ki jagah agent khud `find_files` → `read_file` se dhoondta hai — Claude Code ka tareeqa. Na database, na embeddings, na extra RAM.
6. **System prompt static** (waqt user message mein) → Gemini ki implicit caching ke liye.

---

## 5. Interface

```
┌──────────┬───────────────────────────┬────────────────┐
│ JARVIS   │         [ robot ]         │ Chat           │
│ Awaz     │      Sun raha hoon…       │                │
│ [M] [F]  ├───────────────────────────┤                │
│ Tools(7) │ LIVE LOGS                 │                │
│          │ 10:41 you  Downloads…     │                │
│ [Nayi    │ 10:41 tool list_folder…   │                │
│  baat]   │ 10:41 llm  chat · 1.1s …  │ [likhein][🎤][➤]│
└──────────┴───────────────────────────┴────────────────┘
```

- **Robot:** `jarvis/ui/avatar.png` — koi bhi PNG rakh do (larki ki tasveer bhi).
- **Logs:** aap ne kya kaha, kya bheja, kaunsa tool, kitne tokens/second, errors.
- **Status:** Ready · Sun raha hoon · Soch raha hoon · Bol raha hoon.

---

## 6. Files (~610 lines; v1: 45,000)

```
jarvis/
├── RUN.bat              # double-click se start
├── main.py              # window, UI ka bridge, worker thread
├── jarvis/
│   ├── core.py          # .env, settings, UI events, confirm
│   ├── agent.py         # Gemini agent, context, STT, vision
│   ├── tools.py         # 7 tools
│   ├── voice.py         # mic + Edge TTS
│   └── ui/              # index.html, style.css, app.js, avatar.png
├── memory.md            # aap ki yaadein (git mein nahi)
├── test_jarvis.py       # offline; --live = Gemini + TTS bhi
├── .env                 # GEMINI_API_KEY — git mein kabhi nahi
└── requirements.txt
```

**Packages (5):** `google-genai` · `edge-tts` · `sounddevice` · `pywebview` · `pillow` — `.venv` 99 MB (v1: 1.6 GB).

---

## 7. Aage — sirf zaroorat pe

- Memory: abhi `memory.md` khud likhni hai; baad mein "ye yaad rakho" wala tool.
- Cron / scheduled kaam.
- Wake word ("Hey Jarvis"), hotkey.
- Naye tools — ek ek kar ke, har ek ka test.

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

- [x] Zuban: Roman Urdu likhe + Urdu bole; English mein bolo to English.
- [x] Awaz: Male default (Asad / Ryan), Female (Uzma / Sonia) — window se badlo.
- [x] Terminal: har command pe confirm. Baad mein chahein to sirf khatarnak pe.
- [x] Right sidebar = chat.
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
| Free tier | 3.5-flash-lite: 15 calls/minute; had pe 429 → doosra model |

**Edge TTS awazen (free):**
- Urdu: Asad (M) · Uzma (F)
- Hindi: Madhur (M) · Swara (F)
- English UK: Ryan (M) · Thomas (M) · Sonia (F) · Libby (F)
- English India: Prabhat (M) · Neerja (F)
- Multilingual (kai zubanen): Andrew, Brian (M) · Ava, Emma (F)
