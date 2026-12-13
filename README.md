# J.A.R.V.I.S.

A personal AI assistant for Windows and Android, Iron Man-style. Say **"Hey Jarvis"** to
the PC or the phone and it can control the computer, read and reply to messages, play
music, track projects, and look after your day.

## What it can do

**Talking to it**
- "Hey Jarvis" on the PC (full-screen HUD) or the phone (a floating card over whatever you're doing)
- Voice approvals: say "OK" / "go ahead" or "no" / "stop"
- Locked phone: safe things are answered straight away; private ones ask for your face or fingerprint first
- Memory: "remember that…" - used later on both PC and phone

**On the PC** - open apps, files and websites; read and search files; run commands and control
the screen (with approval); web search and page reading; hand coding jobs to Claude Code;
track projects against a `PLAN.md` checklist and deadline.

**Messages** - read WhatsApp, SMS, Instagram, Messenger, Signal, Gmail and Snapchat notifications;
reply through each app's Reply button; send SMS. Every send needs approval. Telegram is blocked.

**The phone** - battery, storage, location, screen time, photos and files, calendar, sleep
tracking, reminders, alarms, timers, Do Not Disturb, torch, volume, music, nudges and a morning brief.
Quick commands (time, torch, alarms…) are answered on the phone instantly, and it falls back to
Gemini directly when the PC is off.

**Music** - "play <song>" finds it (checking your YouTube history first), reuses the open YouTube
tab and pauses anything else; "what's playing?", "stop the music".

**PC HUD** - live weather, battery, CPU/RAM, disk, now playing, today's events, project progress,
and working buttons for apps, folders, media and search.

**Modes** - "Let's get to work" opens the workspace; "research <topic>" runs live research with
numbered sources; "devil mode" / "back to normal"; "what can you do" shows the commands card;
"change the background" (Classic / Nebula); "shut down?" asks first, "shut down now" doesn't.
Keys on the HUD: Ctrl+K commands, Ctrl+W workspace, Ctrl+D Devil mode, Ctrl+B background, Esc close.

**Gesture mode** - "Jarvis, gesture mode" (or the HUD's Gestures tab) turns on the webcam: pinch the
energy orb to grab it, let go to throw it, pinch with both hands to stretch it. It burns orange
while it moves and while Jarvis speaks. Esc or "gesture mode off" stops the camera.

**Phones plugged in by USB** - "unlock all the phones", "play Never Gonna Give You Up on the phones":
wakes them, types the PIN (`PHONE_PIN` in `.env`) and opens YouTube, links or apps over adb.
Each phone needs USB debugging on (Developer options) and "Allow" tapped once. Unlocking asks first.

## How it fits together

```
Phone: Jarvis Link (android/)  <-- Tailscale (private) -->  PC: jarvis.py
  "Hey Jarvis", floating card,                               brain (Gemini or Claude) + tools,
  notifications, phone tools                                 voice, HUD, phone link (remote.py)
```

| File | What it does |
|---|---|
| `jarvis.py` | Starts everything; the brain, its tools and the voice loop |
| `gemini_brain.py` | The free Gemini brain (Claude is built into `jarvis.py`) |
| `groq_brain.py` | The fast brain: Groq answers quick requests in under a second (optional, `GROQ_API_KEY`) |
| `hybrid_brain.py` | Groq + Gemini as one: quick → Groq, hard or on-screen → Gemini, each covers for the other |
| `thinking.py` | Fast or deep? Instant answers (time, date) and speaking each sentence as it's written |
| `modes.py` | Workspace, Devil mode (red HUD, blunt, "boss"), commands card, backgrounds, shutdown check - instant, no AI |
| `research.py` | "Research <topic>": queries → Google search → reads the pages → cited findings, live on the HUD |
| `voice.py` | "Hey Jarvis" (offline), speech-to-text (Groq Whisper large-v3, offline Whisper as backup; `STT_ENGINE`) and the speaking voice |
| `remote.py` | The phone link: a small web server on your Tailscale network |
| `messaging.py` | Reading and replying to phone messages |
| `phone_life.py` | Phone data and controls: sleep, calendar, location, files, alarms… |
| `media.py` | Playing songs, YouTube history, what's playing |
| `memory.py` | Long-term memory (`memory.json`) |
| `project_tracker.py` | Project progress from `PLAN.md` |
| `control.py` | Screen, mouse and keyboard control |
| `gestures.py` | Hand tracking for gesture mode (webcam + MediaPipe) |
| `usb_phones.py` | Phones plugged in by USB: unlock, lock, YouTube, links, apps (adb) |
| `coding_tasks.py` | Background coding jobs via Claude Code |
| `permissions.py` | Approvals, blocked apps and locked-phone rules |
| `hud.py`, `hud_info.py`, `hud_actions.py`, `assets/hud.html` | The pop-up HUD |
| `android/` | The Jarvis Link phone app (Kotlin) |

## Setting it up on a new PC

1. Install **Python 3.14** and **Git**, then:
   ```
   git clone https://github.com/olisurf/jarvis.git
   cd jarvis
   python -m venv .venv
   .venv\Scripts\pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill it in (at least `GEMINI_API_KEY` - free at aistudio.google.com).
3. Download the offline voice into `voices\`: `en_GB-alan-medium.onnx` and `.onnx.json` from the
   [Piper voices](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_GB/alan/medium).
   (Without it Jarvis uses the online Edge voice.)
4. Install **Tailscale** on the PC and phone and sign both into the same account.
5. Run `.venv\Scripts\python phone_setup.py` - it creates the phone link key and notification topic.
6. Start Jarvis:
   - Typing: `.venv\Scripts\python jarvis.py`
   - Voice: `.venv\Scripts\python jarvis.py --voice`
   - Pop-up HUD with no window: `.venv\Scripts\pythonw jarvis.py --hud`
   - Start with Windows: `.venv\Scripts\python install_startup.py`

## The phone app

Needs Android Studio's SDK (or `ANDROID_HOME` pointing at one) and JDK 17+.

```
cd android
gradlew assembleDebug
adb install -r app\build\outputs\apk\debug\app-debug.apk
```

Then on the phone: open the Jarvis page (from `phone_setup.py`), tap **Connect it**, and work
through the steps in Jarvis Link's settings (⚙). If Android says "Restricted setting", open
App info → ⋮ → **Allow restricted settings**.

## Not in this repository (on purpose)

| What | Why |
|---|---|
| `.env` | API keys and the phone link key - **keep your own copy somewhere private** |
| `phone_setup.png` | Its QR code contains the phone link key |
| `memory.json`, `voice_samples/`, `tasks/`, `jarvis.log` | Personal data |
| `.venv/`, `voices/`, `android/app/build/` | Downloaded or rebuilt automatically |
