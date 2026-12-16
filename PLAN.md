# JARVIS v2 — Plan

> **16 Dec 2026 raat · Goal mode bana (user ka hukm "haan Goal mode bana do isi plan se"; v2.9 mein commit hua, user ka test baqi):** naya `jarvis/goal.py`: har goal apne thread par, `Jobs/g*.json` mein save. (1) **Parhna** `uia.said` (hissa = `span`) `uia.glimpse` ke andar: aam browser chhupi window ka page nahi banata (25 s purana matn), is liye ~1 s ke liye 2 pixel ki lakeer screen ke kinare (5/5 taaza). Pehle ka daawa "0.06 s mein parhi jati hai" ghalat tha: Playwright ke switches par naapa gaya. (2) **Faisla** `Agent.review(..., "goal")`, har chakkar ek call, thinking LOW; "done" ka saboot matn mein dhoonda jata hai. (3) **Likhna** `tools.put`: computer type wala hi raasta (`_point`, `_write(alone=True)`), phir user ki window aur mouse wapas; `tools.hands` lock dimagh aur goal ko ek waqt mein mouse/keyboard par nahi aane deta. (4) **Wohi chat hai ya nahi:** `goal._ours` (aakhri bheja hua message wahan ho, warna tab). (5) **Worker:** `worker.taken` report goal ko deta hai. (6) `main.py`: "ruko", Esc, mini bar Stop, `running()`, `goal.wake()`. Settings: `goals`, `goal_rounds`, `goal_minutes`. Asli Edge par poora chakkar 3/3 (nakli dimagh); asli Gemini aur asli keyboard se abhi nahi.

> **16 Dec 2026 raat · Faisle (user): Goal mode aur Mobile; (tafseel features.txt "GOAL MODE" aur "12"):** (1) **Goal mode chahiye:** goal dein aur JARVIS peeche laga rahe (intezar, parhna, tolna, agla input) jab tak mukammal na ho; default hadd 20 chakkar / 1 ghanta. (Ban gaya, upar.) (2) **Mobile:** Android app (PWA nahi), user ka apna VPS (Tailscale nahi), chat + call + baat-cheet ka sync; matn VPS par taale mein. Baqi: PC band ho to dimagh kahan, VPS ki tafseel, ghanti, phone ki ijazat. (3) Gemini ka quota khatam: user ke saare test 17 Dec par.

> **16 Dec 2026 · Aadhi baat, shak, aur doosri app ka mic (user ka hukm; v2.8 mein commit hua, user ka test baqi):** (1) **Dobara sunna:** `voice.Ears.whole` = Google ne jumla mukammal kiya ya nahi; `main._half` (adhoora / khali / `THIN` 1.5 lafz per second awaaz se kam) par `main._again`: `agent.transcribe` aur adhoore par `voice.hear` (poori recording ek saath live model ko, peeche 1 s khamoshi, warna mukammal nahi karta). Pakka sirf jab doosra model bhi sune: `voice.agree` (lafz ki awaaz se, `history.sound`; ek hi baat 50–100%, alag baatein 44% tak). Live model ka apna doosra jawab saboot nahi: dabi awaaz par har dafa wohi 3–4 alfaaz deta hai. (2) **Pehle poochna:** `_read` ab (matn, dB, pakka?) deta hai; shak = kind `unclear`; `tools.meant` pehle badalne wale qadam par ek dafa `core.confirm`, dekhne wale (`LOOKS`, `LOOK_ACTIONS`) azaad; engine ke apne tools par bhi. Chalte kaam mein shamil baat par `tools.UNCLEAR`. Khula sawal nayi baat se khatam (`main._heard` `instead`). (3) **Doosri app ka mic:** `bar_call` ka default `pause`, `presence.mic_user` (kis ne kab khola, aur kya woh zinda hai), `main._theirs` (us app se kahi recording phenko), `_speaker` `waits` (awaaz mic khali hone tak ruke), `_called` (typed ya F9 wale ka jawab nahi rukta).

> **16 Dec 2026 · Khirki ke hisse (user ka hukm; v2.8 mein commit hua, user ka test baqi):** ek window mein do chats hon to JARVIS ghalat wali mein likhta tha. (1) `uia._facts`: combobox jis mein likha ja sakta ho (TextPattern, read-only nahi) ab `field` hai. (2) `uia._split` / `_parted`: panels ki jagah se window ke hisse, `Control.part` ("right, narrow part ..."). (3) `tools._look` list hisson mein deta hai, aur `_places` batata hai kahan kahan likha ja sakta hai aur har dabbe ke paas kya hai. (4) `_write`: keyboard doosre hisse mein ho to inkaar; "abhi bheja hai" ki yaad mein hissa bhi. (5) `_unseen`: wohi alfaaz ek dafa aur nazar aayen to naye gine jate hain, aur nateeja saaf kehta hai ke chala gaya (is se bhejne ke baad ke faltu click gaye: 3–19 sawal se 2–7). Asli Gemini se: purana 5 mein se 1, naya 12 mein se 12.

> **16 Dec 2026 · Raftaar aur mazbooti (user ka hukm; v2.8 mein commit hua, user ka test baqi):** (1) **Gemini ka intezar:** `agent.SLOW = (2, 4)` (pehle 5, 9): 35 naape hue sawalon mein har chautha 4–9 s atka, magar sirf us key par. (2) **Kam qadam:** `open_chrome(work=True)` nateeje mein page ki list deta hai (`tools._shown_page`), aur `type`/`key` ke baad page ghaib ho kar abhi na aaya ho to `_outcome` 4 s tak (`COMING`) rukta hai. Nakli chat par poora message 37 s → 18 s, 7–8 sawal → 5. (3) **Mic:** `voice._mic` chup hone wala mic 1 s mein dobara kholta hai, `record` pehle kahi baat nahi phenkta. Sabab maloom nahi; log mein Windows ka haal likha jata hai. (4) **Helper crash:** `bar.never_active` ka hook ab `atexit` par wapas liya jata hai (mini bar aur glow har band hone par crash hote the). **Mobile:** sirf plan, features.txt section 12; faisle user ke baqi.

> **16 Dec 2026 · Password ka dabba, aur 5 designs (user ka hukm; commit nahi hua, user ka test baqi):** (1) **Password:** model hamesha `{{naam}}` likhta hai, save ho ya na ho; `tools._secret` value `[SECRET]` bracket se lagata hai, warna `core.password` JARVIS ki window mein dabba kholta hai (type ya bol kar; `core.give`, `core.reply`, `_spoken`). Usi turn mein dobara likhna = pehla ghalat tha, dobara poochta hai. "Yaad rakho" na ho to `core._told` mein, kisi file mein nahi. `core.hide` value ko tool ke nateeje, jawab, awaz aur chat se nikalta hai; `memory reveal` khatam. Dabba khula ho to suni baat log aur `heard/` mein nahi jati. (2) `agent._doubtful`: "controls can't be read" par khatam hone wala kaam bhi ek dafa wapas (lab mein na parhi gayi raqam bana di thi). (3) **Designs:** `design/index.html`, 5 self-contained HTML, sirf shakal; fonts khule licence (OFL) ke, `design/fonts`.

> **16 Dec 2026 · Feature 06, aur 04 + 11 ka baqi hissa (user ka hukm; commit nahi hua, user ka test baqi; tafseel features.txt mein):** **06 Transcripts** (`jarvis/history.py`, `core.transcript`): har baat-cheet ki apni file `Chats/tareekh-waqt.md`, qadam bhi; `history` tool (search / open / list / resume / private); SQLite FTS5 index `chat-index.db`, lafz ki awaaz se (`sound`); restart par `agent.recall`. **04 Rokna:** `voice.hushes` (chup), `voice.stops_all` (sab kaam rok do), `main.running / stop_one / stop_all`, settings `interrupt`, `wake`; `worker._meant`. **11 Computer use:** Esc (`hotkey.Escape`, `screen.halt`), `computer_scope / apps / ask`, `wait`, ek monitor ki tasveer (`uia.monitor`). Settings mein do naye tabs: Baat-cheet, Rokna aur ijazat. Ek hi naam ke do tabs: jo baj raha ho wohi.

> **16 Dec 2026 · Gyarhwan round: soch aur teen rok (user ki haan; user ka test baqi):** (1) **Soch:** dimagh ke sawal `thinking_level=LOW` par (`agent._call`, sirf `chat=True`), log mein `soch N`; key ka intezar `SLOW = (5, 9)`. (2) **Tabs wali window** (`tools._keeps_tabs`): X par click (number, naam ya tasveer se), `alt+f4`, `ctrl+shift+w` aur `close <app>` tab tak nahi chalte jab tak user ke apne alfaz (`ALL_OF_IT`) poora band karne ko na kahen; pehli dafa wapas, dobara par user se sawal. (3) **Naam se pause/resume** (`tools._tab_player`, `youtube pause query=`): us tab ka apna button, nateeja button ke naam se, phir pehle wala tab wapas. Tabs ki list mein "plays sound" (`uia.tab_name`, Chrome ke "Audio playing" se). (4) **Kaam se pehle "kar diya" nahi bolta** (`agent.EARLY`).

> **16 Dec 2026 subah · Daswan round: browser, profile, YouTube, stop, sach (user ki haan; commit nahi hua, user ka test baqi):** (1) **"Google Chrome" = normal Chrome** (`tools.PLAIN`), sirf "Chrome" = Settings wala. Lite model browser ka naam aksar tool ko nahi deta, is liye `tools._where` usay user ke apne alfaz se leta hai (`tools.hear`, `NAMED`: Roman, Urdu, Hindi). (2) **Profile naam se** (`open_chrome`/`youtube` ka `profile`, `--profile-directory`): poora lafz milna chahiye; na mile ya kai milein to naam wapas jate hain aur poochna parta hai, usi turn mein doosri profile nahi khulti (`_request`). Khuli window tabhi li jati hai jab us ke button par wahi naam ho. (3) **YouTube play hamesha naye tab mein** (pehle khule YouTube tab ki jagah le leta tha). (4) **"Stop karo …", "ruko, …"** (`voice.stops_first`): chalte kaam mein shamil nahi hota, use khatam karta hai, aur poori baat naya message banti hai (`agent.HALT`); "stop wala button", "ruko mat" is se bahar. (5) **Sach:** jawab mein woh browser ho jo nateeje mein hai, warna ek dafa wapas (`agent._other_browser`). **Naap, tools ka ghalat istemal:** history mein clicks hon to `thinking_level=MINIMAL` 10 mein se 2 dafa andhe clicks karta hai; LOW/MEDIUM 12 mein 0 aur aadhe qadam. `gemini-3.6-flash` free par sirf 20 sawal din/key. Soch barha di gayi: upar dekhein.

> **16 Dec 2026 · Features 03, 05, 07, 09 (user ka hukm; commit nahi hua, user ka test baqi; tafseel aur test features.txt mein):** **03 Smart Turn** (`jarvis/turn.py`, `models/smart-turn-v3.2-cpu.onnx`): baat khatam hone ka faisla lehje (model, 0.2 s khamoshi par ek dafa), Gemini ke interim text aur khamoshi se: 0.9 / 1.2 / 3 s; `voice.record(over=...)`, sirf hands-free. User ki 2.0–2.4 s ki soch ab baat nahi kaatti. **05 Memory dekh bhaal** (`jarvis/notes.py`): topic notes `JARVIS Home/Memory/*.md`, idle review ek call, JSON tajweez jis ki har line app khud jaanchti hai (message number, secrets filter, bhulwayi baat ke nishan, pin), backup/undo; `agent.review`. Memory OFF par prompt mein bhi kuch nahi. **07 Mini bar** (`jarvis/bar.py`, alag Tk process, stdin/stdout): `core.watchers` se wohi events jo page ko; `never_active()` = WH_CBT hook jo is process ki kisi window ko active nahi hone deta (Tk apni pehli window khud active karta hai; `overlay.py` mein bhi laga); `screen.Overlay.aside` se mouse ke kaam mein hat jati hai. **09 Awareness** (`jarvis/aware.py`, default OFF): bina tools ke, sirf `main._remark` se ek jumla; `presence.py` (mic registry = call, full screen, idle, samne wali app). Window ka text alag ijazat; PC ka chhota model window nahi parhta kyun ke page mein chhupe hukm ko maan gaya tha; `aware.BAIT` link/password wali baat rokta hai. `main._watch` har 2 s: call, bar, awareness.

> **16 Dec 2026 · Beech mein bolna + naam le kar browser (user ka hukm; commit nahi hua, user ka test baqi):** Hands-free mein user ke **nazdeek** se bolte hi JARVIS ki awaaz rukti hai (`main._record` → `_held`; 5 mein se 2 tukre 0.1 s ke, aam awaaz se `NEAR_DB` 12 dB tak halke), phir `main._heard` faisla karta hai: haami (`voice.is_nod`), shor ya door ki awaaz = wahin se jaari (`voice.say` pichle waqfe se); chalte kaam ki baat = line khatam, kaam jaari; nayi baat = naya message, aur dimagh ko bataya jata hai ke kya nahi suna gaya (`agent.CUT_OFF`). "Ruko" ke baad "aage bolo" = bacha hua hissa dimagh ke baghair (`voice.is_go_on`, `_unheard`). JARVIS ke sawal par "haan" jawab hai, haami nahi. **Aam awaaz** har mic ki `JARVIS Home/loudness.json` mein, sirf yaqeeni user ki baat se badalti hai (nazdeek, button, ya naam le kar). Door ka "ruko" ab nahi chalta, "Jarvis ruko" chalta hai. **Echo cancellation ka asal nuqs:** naya canceller pehle 5–7 s mic ki har awaaz ko echo samajhta tha (user ki 66 dB "ruko" → 22); ab 10 s ki hisaabi mashq (`echo._practised`, 0.12 s) ke baad 66 → 66, asli echo phir bhi 1 s mein khatam. **Mic khula rehta hai** jab pichli baat samjhi ja rahi ho (`_understand` alag thread). **Browser:** `open_chrome` aur `youtube play` mein `browser=` user ke lafzon mein; `_browser_named` usi waqt PC ke browsers dekhta hai, "normal Chrome" = Beta ke ilawa wala, akela "Chrome" = Settings wala. Asli Gemini se 6/6 hukm sahi (kuch khola nahi gaya). Asli JARVIS 16 Dec 00:34 se isi code par.

> **16 Dec 2026 · Secret bracket (user ka hukm; commit nahi hua, user ka test baqi):** memory.md mein `[SECRET]` … `[/SECRET]`: har line "- kis cheez ka: value". Sada text, sirf is PC par (user ne yehi kaha). **Gemini ko sirf naam** milte hain (`agent._system`); type karte waqt text `{{naam}}` hota hai aur value app khud dalti hai (`tools._secret`). **Jagah ki jaanch** (`tools._fits`): password field ho aur site ka apna domain (ya app ka naam) secret ke naam se mile; warna user se poocha jata hai. Koi aur tool jis mein value ja rahi ho (search, worker, file, command) pehle poochta hai (decorator). **Email + password ek sath** sirf ijazat se, chahe email aam memory mein ja raha ho (`_with_email`). Ijazat card par button se ya "haan/nahi" bol kar (`core.confirm(voice=True)`, `reply`); baqi khatarnak kaamon ke cards sirf button se. User apna password pooche to `memory reveal`. Log aur nayi Chats mein saved value hamesha chhupti hai. Limit: jo is PC par yeh file khol sakta hai woh parh sakta hai; SDK wale dimagh ke apne file tools is jaanch se nahi guzarte. **Lock screen test** (apni khaali Chrome, asli mouse aur Gemini): sawal, password, phir message sahi chat mein, 11 calls, 36 s. Asli JARVIS 16 Dec 00:01 se isi code par.

> **15 Dec 2026 raat · Aathwan round: video na gayi, password, Mute, "ruk" (22:34–23:13 ke log ke baad, user ki haan; commit nahi hua, user ka test baqi):** (1) **Anjaan window mein kuch nahi dabta:** jis window ki list model ne parhi thi woh band ho gayi, ya us ke aage file window/sawal aa gaya, to qadam ruk jata hai aur nayi window ki poori list wapas milti hai; koi aur window samne ho to "switch karo". Pehle "OK" chat mein aur "Hide" user ke editor mein dab gaya tha, aur preview ka Send model ko kabhi dikha hi nahi (`tools._in_hand`, naam se click par bhi). (2) **Der se aane wali file window:** menu band hone ke baad 2.5 s aur intezar, chahe doosre button ka naam badal jaye (`LATE`). File lene ke baad app ko preview banane ka waqt (`_calm`). (3) **Ghalat path:** file maujood na ho to likha hi nahi jata, naye downloads ke naam bataye jate hain; Save wali window is se bahar. (4) **Password:** "Show" dabne par bhi field secret rehti hai (`uia.SECRET_FIELD`); `core.redact` ab har log line aur Chats par; memory password wala note leti hi nahi aur saaf batati hai; prompt: ek dafa, phir user khud khole. Purane log se bhi chhupaya. Limit: akela bola gaya password ("739164", lafz password ke baghair) pehchana nahi ja sakta. (5) **Mute** settings mein (`muted`), restart par mic band hi rehta hai; hands-free dobara on = sunna. (6) **"Garmi, ruk ruk stop":** naam jaisa suna gaya lafz (`voice._called`) ke baad sirf rukne ke lafz hon to ruk jao; "gaana roko" aur "service band karo" hukm hi rehte hain.

> **15 Dec 2026 raat · Saatwan round: 21:06 ke user test ke 5 fixes (user ki haan; commit nahi hua, user ka test baqi):** (1) **Gemini ka intezar:** 4 s chup ho to wohi model doosri key par bhi poocha jata hai, 8 s par agla model; pehla jawab chalta hai. Sirf woh key 60 s aaram karti hai jo sach mein 4 s chup rahi, abhi abhi poochi gayi nahi (`agent.SLOW`, `_call`). (2) **Ghalat suna naam:** prompt: pehle dekho kaun si chat khuli hai, naam ko awaaz se milao, ek search ke baad na mile to poocho. (3, 4) **Search box:** naya naam purane ki jagah, Enter ke baad "message gaya?" wala 2.5 s intezar nahi (`tools.SEARCH_BOX`). (5) **Log** batata hai F9, Space ya Mic button. **Test mein mila jhoot:** koi tool chalaye baghair "keh diya hai"; ab kaam ho jane ka har dawa jis turn mein koi tool na chala ho ek dafa wapas jata hai (`agent.DONE`, `NOT_DONE`); purane 110 bina-tool jawabon par chala kar dekha: 3 pakre, ek asli jhoot tha. Asli Gemini, naqli screen: khuli chat sahi pehchani; ghalat naam par jhoot ki jagah poocha; na milne wala naam 18 ki jagah 6 calls.

> **15 Dec 2026 · Feature 10, Global push-to-talk (user ka hukm; commit nahi hua; user ne F9 asli awaaz se chala liya, minimized aur key badalna baqi):** Kisi bhi app mein F9 daba kar rakhein, bolein, chhor dein; JARVIS minimized ho tab bhi. `jarvis/hotkey.py`: Windows `RegisterHotKey` (sirf chuni hui key ka pata chalta hai, baqi typing ka nahi), chhorna `GetAsyncKeyState` se har 20 ms. `main.Api._claim`: Space, mic button aur key mein se ek waqt mein ek recording; kho gaya release 30 s baad khud saaf. JARVIS khud wohi key dabaye (computer use) to ginti nahi hoti. Settings > Aam > Global shortcut (`hotkey`, `hotkey_on`). Limit: admin window samne ho to nahi chalti. Saath theek hua: Space dabi ho aur doosri window samne aa jaye to mic band hota hai (pehle 30 s tak khula rehta).

> **15 Dec 2026 · Mute button (user ka hukm; commit nahi hua, user ka test baqi):** Hands-free on ho to robot ke hisse mein ooper baayein "🎤 Mute"; dabane par laal "🔇 Unmute" aur "Mute · sun nahi raha hoon". Mute mein mic stream band hoti hai (sirf jawab na dena nahi), kaam, awaaz aur likhna chalta rehta hai. Dabane se pehle kahi baat jaati hai. Mute yaad nahi rakha jata: hands-free dobara on ya JARVIS restart = sunna shuru. `main.Api.mute`, `_handsfree`; `app.js showMute`.

> **15 Dec 2026 · "Attach nahi mila, doosri WhatsApp tab khul gayi" (18:03–18:22 ke user test ke baad; commit nahi hua, user ka test baqi):** (1) **Doosri tab:** naye Chrome ne tabs ka andar ka naam `Tab` se `TabView` kar diya; code naam se dhoondta tha, 17 mein se 0 tabs mileen. Ab `uia.tabs` control ki qism se pehchanta hai (page ke bahar wali tabs), naye/purane Chrome aur Edge teeno mein. Naye layout mein X button bhi nahi: tab samne la kar Ctrl+W, phir pehle wali tab wapas. Address bar ka doosra masla: cursor andar ho to Chrome ka "Search icon" bhi khud ko page kehta hai; asli page woh hai jis ka link ho (`uia._page`). (2) **Attach/Open na milna:** list 90 par kat jaati thi aur 39 jagah Chrome ki tabs le leti theen. Ab sab kuch parha jaata hai, model ko `tools._listing` chhoti tarteeb deta hai (buttons aur fields hamesha, tabs ek line mein). Ek naam ki kai cheezein hon to andaza nahi: numbers bata kar wapas. (3) **File window:** path purane naam ki jagah aata hai, nateeja sach: window band hui ya kya keh rahi hai. Tareeqa prompt mein: `read_file` se picture dekho, Attach, qism, path + Enter, Send, chat mein dekho; copy-paste nahi (user ka hukm). (4) **Sach:** "bhej diya" tab hi maana jata hai jab is turn mein sach mein kuch bheja gaya ho (`agent.SENT`/`SENDS`); aakhir ka wada ("bhej deti hoon") ek dafa wapas; nakaam ya mana kiya qadam ek dafa wapas. (5) **Do dafa bhejna:** wohi message 2 minute mein dobara ek dafa roka jaata hai; kaam khatam hote waqt kahi baat " · late" nishan ke saath jaati hai. (6) Adhoori baat par koi tool nahi, sawal. (7) Model 8 s chup rahe to agla model bhi poocha jata hai, pehla jawab chalta hai. (8) Rokne wale lafz: har lafz rokne wala ho tab hi. (9) `run_command` se SendKeys/pyautogui band. Faisla (user, tareeqa A): saaf baat foran bhejo, adhoori par poocho. Test: offline; asli Gemini (23 calls) apne naqli chat page par: message, hari picture, "aur", dohrayi baat, doosre shakhs ko neeli picture, sab ka sach page se dekha. **Baqi:** asli WhatsApp; Hifazat mode on ho aur user "na" kahe to flash-lite doosre raaste se wohi kaam karne ki koshish karta hai (user ke mode "none" mein nahi hota).

> **15 Dec 2026 · "jhoot bola ke message bhej diya" (17:39–17:45 ke user test ke baad; commit nahi hua, user ka test baqi):** Wajah log se: field ka number diye baghair `type` paanch dafa hua, paanchon dafa JARVIS ki apni window samne thi (user us ka mic dabata hai), to harf wahin gaye; `uia.front()` apni window ko chhor kar WhatsApp ka naam batata tha, is liye tool ne khud ghalat khabar di. Theek kiya (`tools._in_hand`, `_write`, `_arrived`, `uia.focus`): (A) type/key/scroll se pehle kaam wali window samne; koi aur window samne ho to kuch nahi likhta. (B) Keyboard text field mein na ho to nahi likhta. (C) Likhne ke baad field parhi jaati hai; text na pohanche to Error, aur Enter nahi dabta. (D) Enter ke baad: field khaali hui? text window mein nazar aaya? Nahi to "NOT sent" / "not certain". (E) Aakhri qadam nakaam ya be-tasdeeq ho aur model jawab de kar khatam kare to ek dafa wapas (`agent.UNSURE`). (F) `clear=True` field ka purana text badalta hai. (G) Lambi list mein text fields nahi kat-ti (chat ka likhne wala box neeche hota hai). (H) `screenshot` aur `look` JARVIS ki apni window ki jagah kaam wali window samne laate hain. (I) Prompt: agla hukm pichle shakhs/app ke baare mein hai; ilzaam par pehle dekho, phir karo, dobara bhejne se pehle poocho. **Test:** naqli chat page + JARVIS jaisi window samne, asli Gemini: 14 hukm, 50 calls; har message page se khud parh kar tasdeeq. Asli WhatsApp par Claude ne test nahi kiya (asli logon ko message jaata).

> **15 Dec 2026 · "pehle dekho kya khula hai" (user ka hukm; commit nahi hua, user ka test baqi):** (A) Browser: pehle khuli window aur us ke tabs dekhe jaate hain. Site khuli ho to wohi tab (naya page usi mein), na ho to usi window mein naya tab, window sirf tab nayi jab browser band ho. `new_tab=True` sirf user ke kehne par. Link address bar mein UIA `SetValue` se jaata hai aur Enter se pehle wapas parha jaata hai (Chrome history se lamba link bana deta tha). Do profiles hon to khali browser aakhri profile ke saath khulta hai, profile list nahi aati. (B) `computer close` tab ka naam le to sirf woh tab; list mein har X ke saath likha hai kis ka hai ("Close (tab …)", "Close (the whole window)"). Browser ko `run_command` se kholna ya maarna mana hai. (C) `youtube play` ab tasdeeq karta hai ke video waqai chali: Windows ki player list, mute video ke liye page ki seek bar; ruki ho to bada Play button khud dabata hai. `pause` / `resume` / `next` / `playing` ab alag alag hukm hain (pehle ulta-pulta media key thi). (D) Purani list context se katne par us ke number bhi khatam (`tools.forget_numbers`); aakhri list 3 baaton tak rehti hai. Pehle model list dekhe baghair number andaze se dabata tha. (E) Jawab ki zubaan: jumla saaf English na ho to Urdu (asli log mein 10 mein se 5 ghalat thay). (F) Chromium ki UIA tree kabhi ghoomti hai (purane tabs ke page sainkron dafa): `uia._parts` BrowserRootView se parhta hai. **Test:** apni khaali Chrome Beta par 12 qadam, aur asli Gemini dimagh (flash-lite) ke saath 46 hukm, 132 calls; do guftagu mein ghaltiyan niklin, wajah theek kar ke dono dobara chalayin (aakhri: 8 mein 7, phir 6 mein 6; 7 wali ki ghalti, "YouTube kholo" par video, us ke baad theek hui). Awaaz, WhatsApp login aur user ka asli profile is test mein nahi thay.

> **15 Dec 2026 · "kabhi andha click nahi" (doosre test 01:46–02:11 ke baad, commit nahi hua, user ka test baqi):** Wajah: ek purani list se 3 minute tak click; Mute aur Pause do do dafa dabe (har click pichla ulta karta raha), 100% volume ko "barhaya", "yaad rakhungi" kaha magar memory khali. (A) Har `computer` qadam ke baad window dobara parhi jaati hai aur JARVIS ko batata hai kya badla ("Mute" ab "Unmute"); number apne button ke saath rehta hai, aur badla, ghaib ya dhaka hua button dabaya nahi jaata; kai clicks mein beech ka masla ho to wahin rukta hai; on/off, expanded, selected, slider ki value list mein; browser ka page tayyar na ho to 4 s tak intezaar, phir saaf bata deta hai. "mute" likhne se "Unmute" nahi dabta. "Save As" jaise dialog aur menu ke buttons ab dabte hain (pehle "hidden" keh kar mana hote the). (B) Naya tool `volume` (`sound.py`, Windows Core Audio): pehle parhta, phir lagata, phir dobara parhta hai. (C) "Yaad rakhungi" baghair `memory` ke: ek dafa wapas bhej kar likhwaya jaata hai. (D) "uparrow", "page down", "spacebar" jaise key names. Asli test apni khaali Chrome par: mute/unmute, play/pause, purana number roka gaya, volume 100→95, menu, Save As, scroll; har qadam ~0.9 s (naya page ~1.8 s), parhna 0.12 s. PC volume 100→99→100. Asli Gemini dimagh ke saath baad mein chalaya (upar wala note).

> **15 Dec 2026 · user ke pehle test ke baad (01:00–01:22 ka log, commit nahi hua):** chala: Chrome Beta + "Mr Hidden" profile, WhatsApp lock khola, group khola, reaction bheja (UIA, har click ~0.7 s), kaam ke dauran notes, door ki awaaz ek dafa chhodi. Theek kiya: (A) `click` mein kai number ek qadam mein ("51 51 42"); calculator ke 11 clicks 11 qadam (76 s) the. (B) `look` ko window ka naam do to wohi window aur us ki list (pehle screenshot jaata tha aur purani list ka number WhatsApp tab mein type hua); `type` sirf text box mein, tab/button par error. (C) Password box (UIA IsPassword, ya naam mein password/PIN) mein jo type ho woh log, qadam card aur sawal mein `•••`; prompt: password kabhi bolna/dohrana nahi. (D) Live transcript khali aaye magar Silero ko us mein 0.4 s+ baat mile aur awaaz door ki na ho to recording ek dafa batch Gemini se (asli recordings: 2 khoi baatein 0.48 aur 1.06 s, shor 0.4 s se kam). (E) Band features ki list prompt mein (worker band tha to C# "BackgroundWorker" bana diya tha). (F) `{ESC}` jaise key naam, `enter=True`, naam quotes mein. (G) `computer close`: window X button ki tarah band (app ka naam ho to us ki saari windows); prompt: process kill nahi (Stop-Process chrome ne Chrome aur Chrome Beta dono band kiye the). Dimagh ke qadam raat ko 3.7 s median (din mein 1.6 s): Google ki taraf se, prompt ka size wohi.

> **15 Dec 2026 · log se mile masle (user ka hukm, commit nahi hua, asli test baqi):** (1) Hands-free ab koi baat nahi phenkta: "Jarvis" kehna zaroori nahi, kaam ke dauran kahi baat chalte kaam mein "note" ban kar agle qadam se pehle Gemini ko jaati hai (live: flash-lite ne note par amal kiya), der se aayi baat agla message. Sirf door ki awaaz chhoot-ti hai: usi mic ki pichhli 10 baaton ke median se 18 dB ya zyada halki (pehli 3 baatein hamesha li jaati hain, mic badle to dobara seekhta hai). Headset par user 51–61 dB, shor 12–32 dB. 18 dB ek andaza hai, asli door ki awaaz se test baqi. (2) Short-term memory: aakhri 8 lines (user + JARVIS) har sawal ke system prompt mein, summary ke baad bhi; lambi memory alag. Correction par JARVIS usi waqt `memory` mein pasand likhe (prompt ka qaida). (3) Computer use: Windows UI Automation (`jarvis/uia.py`, comtypes 1.5.0, MIT): front window ke buttons/fields ki number wali list 0.14 s mein, click number se; screenshot + vision sirf jab list na mile. Windows-Use, Windows-MCP aur Microsoft UFO² wala tareeqa. `windows`/`switch` actions. Mouse hilaya to rukta nahi, mouse rukne tak (max 15 s) intezar. (4) Settings > Browser: browser aur profile (`open_chrome` aur YouTube play usi mein, Chrome Beta / Edge / Brave bhi). (5) Downloads: number, % aur MB, `downloads` se haal, `cancel` se rukna aur adhoori files delete. (6) TTS: Roman Urdu ko Pakistani Urdu lehje mein padhne ki hidayat (har TTS request mein). Live test nahi kiya (quota). Shor wala fix user ke kehne par nahi kiya.

> **13 Dec 2026 · Antigravity (Option C)** — Settings > Antigravity mein baat karne wala dimagh aur background worker alag chune jaate hain. Dimagh ke liye SDK default tha; **14 Dec se Classic default hai** (user ka faisla: wohi flash-lite, ek qadam ~1.3 s, SDK par 4–6 s). Worker Antigravity par hi hai. SDK jawab na de sake to Classic usi sawal ko sambhalta hai. Worker ke liye Auto pehle CLI dekhta hai, phir SDK. Dono ke quota, cancel aur kaam jaari rakhne ke offline tests `test_jarvis.py` mein hain. **14 Dec live tasdeeq (SDK):** dimagh tool ke saath, lambi kahani khud, stop 2 s mein; SDK worker ne file banai, chalai aur report di; cancel 0.5 s. CLI ne bhi ek asli job poori ki. Live mein mile aur theek hue: (1) chhote 8.3 folder naam (`SALARP~1`) pe engine file likhne nahi deta tha, ab asli lamba naam; (2) Google 503 pe engine kabhi chup ho jaata tha, ab 90 s ki khamoshi pe kaam agle model pe (Haan/Nahi ya JARVIS ka tool chal raha ho to khamoshi nahi ginti); 503 pura model aaram karta hai, sirf ek key nahi; worker ka teesra model `gemini-2.5-flash`; (3) wada pakar sirf chhote (40 lafz tak) jawab pe, lambi kahani ab nahi katti; (4) chat wala jawab (kahani, wazahat) worker ko nahi jaata. Baqi: asli quota khatam hone pe CLI↔SDK transfer (sirf offline test); "ruko" ke waqt pehle se chalta tool (jaise worker start) poora ho jaata hai: Feature 04 mein.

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

## 2. Tools — 19

| # | Tool | Kaam | Hifazat |
|---|------|------|---------|
| 1 | `run_command` | PowerShell command; 2 min tak intezaar; fail ho to `(exit code N)` saath aata hai. App/window/server `Start-Process` se (warna JARVIS app band hone tak atka rehta tha, 2026-12-11) | Command mode ke mutabiq (neeche) |
| 2 | `list_folder` | Folder mein kya hai (size, tareekh) | Sirf parhna |
| 3 | `read_file` | Text file, aur PDF (scanned bhi: Gemini parhta hai), Word `.docx`, Excel `.xlsx`, aur **web page URL se** (docs, article: Tavily extract, saaf text, 10 min cache); 150 lines ek dafa. Parha hua sirf is baat-cheet mein rehta hai, memory.md mein nahi | Sirf parhna; 20 MB se bari nahi; purani `.doc/.xls` pe "docx mein save karein" |
| 4 | `find_files` | Naam se dhoondna (10 s / 50 nateejay tak) | Sirf parhna |
| 5 | `open_item` | File, folder ya app kholna; browser ka naam ho to `open_chrome` wala raasta (khula ho to wohi window) | .exe/.bat/.ps1 jaisi chalne wali file pe poochta hai ("Kabhi mat poochho" ke ilawa) |
| 6 | `open_chrome` | Pehle khuli window aur tabs dekhta hai: site khuli ho to wohi tab, warna usi window mein naya tab, browser band ho to nayi window; `new_tab` kehne par. Aap ke apne browser aur profile mein link ya Google search (Settings > Browser: Chrome, Chrome Beta, Edge, Brave…; na chuna ho to Chrome, woh bhi na ho to Windows default). Wahan aap signed-in hain, is liye WhatsApp jaisi sites isi mein, phir `computer` | Argument hamesha http(s) link, flag nahi ban sakta |
| 7 | `web_search` | Peeche peeche **Tavily** se (`TAVILY_API_KEY` `.env` mein, 1000/mahina free): chhota jawab + top 5 results; user ko sirf nateeja. `show=True` ("Chrome khula rakho"): JARVIS ki Chrome window mein Google search, khuli rehti hai, aage `browser` se. Tavily key khatam → Tavily keyless → Gemini Google Search (sirf paid key) → Chrome. Filters: `recent` (day/week/month/year), `site` (ek domain), `thorough` (gehri search), `images` (tasveerein: kis page se, kya dikhati hai, link). Prompt ka tareeqa: search → asal source (`read_file` URL) → primary aur naya source maana jaata hai → code se pehle version aur docs ki tasdeeq | Switch: Settings > Features (web pages parhna bhi isi se) |
| 8 | `youtube` | play (aap ke chune browser mein), search (top 5), download_video (1080p mp4) / download_audio (mp3) `JARVIS Home\Downloads` mein, peeche chalta hai aur khatam pe batata hai; `downloads` (har download ka number, %, MB), `cancel` (number ya sab; adhoori .part files delete); play batata hai ke video waqai chali ya nahi; pause / resume / next / playing Windows ki apni player list se, kisi bhi tab ya app ke liye | Switch |
| 9 | `browser` | JARVIS ka apna Chrome (Playwright): open, read, click, type, screenshot, scroll, back, images (screen ki tasveerein un ke links ke saath, bari pehle) | Send/Buy/Delete/Post jaise button pe poochta hai |
| 10 | `screenshot` | Screen dekh kar sawal ka jawab | Tasveer history mein nahi jaati |
| 11 | `computer` | **15 Dec:** `look` front window ke controls ki number wali list deta hai (Windows UI Automation, `uia.py`), click/type number se, kai number ek qadam mein; `type` sirf text box mein (`enter=True`; `clear=True` purana text badalta hai), likha hua field se wapas parha jaata hai, password `•••` log mein; `windows` khuli windows, `switch` / `look <window>` kisi window ko aage, `close` X button ki tarah band: tab ka naam ho to sirf woh tab, warna window ya poori app. Har qadam ka nateeja window se dobara parh kar aata hai (kya badla, kya naya, kya ghaib); badla hua button purane number se nahi dabta. List na mile (game, canvas) to purana tareeqa: Mouse aur keyboard: look, click, double/right click, move, type, key, scroll, drag. Cheez lafzon mein batata hai ("neela Save button"), Gemini screenshot pe 0-1000 grid mein dhoondta hai (Gemini ka computer-use model free keys pe 429), click Windows `SendInput` se (DPI/monitors ka asar nahi). Kaam ke dauran screen ke kinare narangi chamakte hain + upar qadam (`overlay.py`: clicks aar-paar, screenshots mein nazar nahi aata) | **Default band.** Mouse hilaya to rukne tak intezaar, phir khud aage. Send/Delete/Buy jaisa click Hifazat mode ke mutabiq |
| 12 | `write_file` | Text file banana ya badalna (code, notes, html); folder khud banta hai | Purani file badalne pe poochta hai ("sirf khatarnak pe" mode mein) |
| 13 | `memory` | add / remove: pakki baat ek line mein `JARVIS Home\memory.md` mein (aadat, pasand, log, jagah). Khud, bina poochhe; har message ke saath brain ko jaati hai | Password, API key, PIN/OTP/CVV, card number khud `[hidden]`; CNIC/phone nahi chhupte. Switch |
| 14 | `reminder` | add (waqt + baat, once/hourly/daily/weekdays/weekly) / list / remove. Waqt aane pe JARVIS batata hai ya kaam karta hai ("har subah 9 baje mausam batana") | Switch |
| 15 | `say` | Kaam ke beech ek line bolna: shuru mein plan, phir sirf bare qadam pe | 20 s se pehle doosri line nahi bolti (har click pe bolna TTS quota kha gaya tha) |
| 16 | `download` | Web se file (tasveer, PDF, zip, installer) `JARVIS Home\Downloads` mein; naam file ki asli qism se; tasveer ho to Gemini ek jumle mein batata hai us mein kya hai, taake JARVIS ghalat tasveer ko sahi na kahe | Sirf woh link jo search result, parhe page ya user ke message mein aaya (yaad se ghara link mana); web page ya kharab tasveer mana; 300 MB had; purani file nahi mitti, (2) lagta hai |
| 17 | `worker` | Antigravity CLI ya SDK ko lamba kaam dena. `start` mein task, context, done_when, folder, effort aur backend. `message` se hidayat, `cancel` se rokna aur `status` se haal maloom karna. | Settings > Antigravity mein switch default band hai. Terminal commands par Hifazat mode lagta hai. |
| 19 | `volume` | PC ki volume bilkul theek: khali = parhna, `40`, `+10`, `-10`, `mute`, `unmute`. Jawab woh jo Windows baad mein batata hai; pehle se 100% ho to yehi kehta hai. Video/app ki apni volume alag hai (`computer look` mein slider) | Bina poochhe; mute se JARVIS ki awaaz bhi band |
| 18 | `edit_file` | Maujooda file ka sirf ek hissa badalna (`old` → `new`, jo file mein ek hi dafa ho); file ki line endings wahi rehti hain. SDK dimagh wali khoobi, Classic mein (2026-12-14) | Badalne se pehle poochta hai ("Kabhi mat poochho" ke ilawa) |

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
- **Hands-free (15 Dec se):** koi baat nahi phenkta, "Jarvis" zaroori nahi; kaam ke dauran baat note ban kar chalte kaam mein, sirf door ki awaaz (median se 18 dB halki) chhoot-ti hai; `<quiet>` hata diya. Neeche purana tareeqa (history ke liye):
- **Hands-free (purana):** hamesha sunta hai, JARVIS ke kaam karte aur bolte waqt bhi; jis baat mein "Jarvis" ho woh bhejta hai. Kaam/bolne ke dauran sirf "Jarvis …" (naya hukum, purana kaam agle step pe rukta hai) ya rokne ka lafz maana jata hai, taake apni awaaz pe amal na kare (headset ke saath behtar; speakers pe apni awaaz har jumle pe ek live session kharch karti hai). Jawab ke baad 30 s tak "Jarvis" kehna zaroori nahi; bina "Jarvis" wali baat robot ke neeche "chhod di" dikhati hai. Bina "Jarvis" wali baat (30 s ke andar) Gemini ko "open mic, no name" ke saath jaati hai; JARVIS se na ho to jawab `<quiet>`: kuch nahi bolta.
- **Rokna (Phase 3):** "ruko", "bas karo", "band karo", "stop", "chup" (Roman, Urdu, Hindi), pehla lafz aur 3 lafz tak; "Chrome band karo" hukum hai, stop nahi. Space dabana ya nayi baat likhna bhi purana kaam rokta hai. Jo ho chuka woh history mein rehta hai, "aage chalo" se wahin se jaari (live test: 1 file ke baad roka, phir baqi 2 bani, pehli dobara nahi).
- Chrome ka speech recognition aazmaya: WebView2 mein `not-allowed`, Chrome app window mein bina nateeje band.
- **Echo cancellation (Feature 01, 14 Dec, bana, asli test baqi):** `jarvis/echo.py`. Chrome wala WebRTC AEC3 (`pywebrtc-audio` 0.2.0, Apache-2.0, 1.3 MB). JARVIS jo awaaz speaker ko deta hai (`voice.say`) woh waqt ke saath likhi jaati hai. Mic ka har 0.1 s tukra us waqt chalti awaaz ke muqable saaf hota hai. JARVIS chup ho (aakhri awaaz ke 1 s baad tak) to mic ki awaaz bilkul pehle jaisi. Mic aur speaker Windows ka "Sound Mapper": har dafa wohi device jo Windows mein default ho, headset badalne par restart nahi. Hands-free 30 s khamoshi ke baad mic dobara kholta hai. Mic ruk jaye (device nikla) to saaf error aur 3 s baad dobara. Edge awaaz page mein bajti hai (echo ko us ki copy nahi milti): us dauran hands-free sirf "ruko" maanta hai. Settings > Aam mein ON/OFF (default ON), mic/speaker ka naam, status aur Test (3 s halki hiss, cloud nahi). Offline: 25–36 dB echo kam; aadhe second se zyada der par kaam nahi karta (yahan ~0.2 s). User ki asli recordings par speaker pe JARVIS akela = mic khamosh; headset par user ki awaaz jaisi thi. CPU ~1.2% (sirf bolte waqt), RAM +14 MB. Pehle ka saboot: 11 Dec hands-free mein headset mic ne JARVIS ki awaaz kabhi nahi pakdi.
- **Speech detection (Feature 02, 14 Dec, bana, asli test baqi):** `jarvis/vad.py`. Silero VAD v6.3 (MIT, 2.2 MB, `jarvis/models/`) `onnxruntime` 1.32 par, ek core, ~0.2 ms har 32 ms tukra (CPU ~0.6%), RAM +34 MB, load 0.22 s (start par background mein). Recording tab shuru hoti hai jab 2 tukre lagataar (~64 ms) baat hon (Stonic: 60 ms); hassasiyat Zyada 0.35 / Darmiyana 0.5 (Stonic) / Kam 0.65. Khatam pehle ki tarah 0.9 s bina baat ke; pehle ki 0.5 s saath. Model na chale ya band ho to purana volume (RMS > 300) tareeqa, Settings mein wajah. Offline: aap ki 20 asli recordings 20/20 (10 guna halki bhi 20/20; volume wala 10/20); pankha, hum, typing, khansi, music: 0/6 (volume wala 5/6). Purani push-to-talk recordings mein volume wala tareeqa halki awaaz ko khamoshi samajh kar baat beech mein kaat deta tha (20.7 s → 5.2 s); Silero poori leta hai.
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
│   ├── tools.py         # 19 tools + read-only command check + memory ki hifazat (redact)
│   ├── antigravity.py   # SDK sessions, model aur API key ki dastiyabi, dimagh
│   ├── worker.py        # CLI aur SDK jobs, ACP, quota aur transfer
│   ├── skills/          # worker-rules.md (agy ke liye), antigravity-worker.md (JARVIS ke liye)
│   ├── reminders.py     # reminders.json: add/due/remove, repeat, late
│   ├── screen.py        # mouse/keyboard (SendInput), screenshot, overlay ka control
│   ├── uia.py           # Windows UI Automation: khuli windows, front window ke controls ki list, window aage karna
│   ├── sound.py         # PC volume (Windows Core Audio): parhna, lagana, mute
│   ├── overlay.py       # narangi chamak + qadam card (alag process, tkinter)
│   ├── voice.py         # mic + live kaan + Gemini TTS (dono Stonic jaise), Edge fallback
│   ├── echo.py          # echo cancellation (WebRTC AEC3): JARVIS ki apni awaaz mic se nikaalna
│   ├── vad.py           # speech detection (Silero): baat aur shor mein farq; model jarvis/models/silero_vad.onnx (v6.3, MIT)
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
