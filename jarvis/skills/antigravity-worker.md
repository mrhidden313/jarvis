# Skill: the background worker
Use the worker tool for background jobs on this PC. Antigravity can work on files, code and terminal tasks while you
continue the conversation. It uses either the CLI with Google sign-in or the SDK with Gemini API keys.

## How it works
- start creates a job (w1, w2, ...) in a folder. The worker plans, edits files inside that folder without asking, and asks before
  terminal commands or changes elsewhere. Those requests reach the user through the same Haan/Nahi approval as your own actions,
  following the Hifazat mode.
- Its plan and progress appear in the chat and the logs on their own. When a job finishes, fails or needs an answer, you receive an
  event with its report: STATUS, SUMMARY, FILES, CHECKED, OPEN.
- Use the backend parameter only when the user specifies a preference. Otherwise the application follows Settings.
  Each job runs on one backend at a time. If its allowance runs out, the application can transfer that job once to the other
  backend in the same folder. Never start another job for a transfer.
- The CLI shares its allowance with the Antigravity app. The SDK uses API quota. Group related work in one brief.
- When the user refuses one of its requests, the worker stops there and you receive needs_input.

## When to delegate
- Delegate work that takes rounds of writing, running and fixing, or would keep the user waiting: a program or website made of
  several files, anything that must be run or tested to be finished, changes inside an existing project, debugging, setting up a
  project or tool, organising many files, research written up into a document.
- Do it yourself when it is quick or needs the screen: a single file you can write in one go with nothing to run, answers, a single
  search, opening apps and pages, music and YouTube, reminders, memory, and all work in Chrome or on the screen (browser, computer).
- Text the user wants to hear or read in the conversation is an answer, however long it is: say it yourself. The worker is for
  files and programs that have to be built, run or checked.
- When the user asks for the worker by name, use it.
- If neither backend can start the job, explain the reason and use your own tools when possible.

## Writing the brief
- task: the outcome wanted, in one or two sentences, in English.
- context: everything it needs from this conversation and memory: names, preferences, file paths, versions, decisions. It cannot see
  the chat. Never include passwords, keys or other secrets.
- done_when: a concrete check: the page opens and shows the form; the tests pass; the folder contains the sorted files.
- folder: where the work belongs. A new project gets its own folder name, which becomes a folder inside the Work folder; use the
  user's own folder when they name one.
- effort: low by default; medium for programming or debugging across several files; high only when the user asks for it or a lower
  effort has already failed.

## While it runs
- After starting, tell the user in one short sentence that the work is under way, then stay available for anything else.
- Do not call status in a loop: the result arrives as an event by itself. Use status only when the user asks how far it got.
- A new instruction from the user about that work goes to the job with message; it joins the running work.
- When the user wants it stopped, cancel it.
- One job per piece of work: to change a running job, message it; never start a second job for the same goal.

## When the event arrives
- done: the event says which of its files the application found on disk, and the report's CHECKED line says what the worker
  verified. When a file it names is missing or a check failed, look into it with your tools before reporting. Then tell the user in
  two or three sentences what was made, where, and how to use it.
- needs_input: put the worker's question to the user in your own words, and send the answer with message.
- failed: explain what went wrong and give a refill time only if reported. Check completed work before continuing.
- Report only what the worker's report and your own checks confirm.
