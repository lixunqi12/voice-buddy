# voice-buddy

> [中文](README.zh.md) | English

A **Clicky-style screen-aware desktop voice assistant** for Windows. Hold a hotkey, ask anything, and an AI answers out loud — using everything currently visible on your monitors (including which screen your cursor is on).

Built as a pair-programming experiment with [Claude Code](https://claude.com/claude-code) in a few sessions. Runs entirely on your own machine except for the LLM call, which you can point at one of six different providers via a single `.env` switch.

```
You hold a hotkey → speak → release
    ↓
Whisper STT (faster-whisper large-v3, GPU)
    ↓
Screen capture (one image per monitor) + cursor crosshair overlay
    ↓
LLM call (Xiaomi MiMo-V2-Omni / GPT-4o / Claude / DeepSeek / MiniMax / Ollama)
   - with tool calling: web_search / fetch_url / open_url / list_dir / read_file
   - text-only providers (DeepSeek V4 / MiniMax M2.x) auto-fall-back to OCR
    ↓
edge-tts → speaker
```

End-to-end latency: ~5–15 s for vision queries, <1 s for hard-coded keyword rules.

## Features

- **6-provider LLM router** — switch by editing one line in `.env`:
  - `claude` (Anthropic, vision)
  - `openai` (GPT, vision)
  - `minimax` (MiniMax-M2.x, China endpoint, text-only → OCR path)
  - `deepseek` (DeepSeek-V4-Flash/Pro, text-only-at-preview → OCR path)
  - `xiaomi` (Xiaomi MiMo-V2-Omni, real native multimodal, 262K context)
  - `ollama` (any local OpenAI-compatible model, e.g. Qwen2.5-VL)
  - `custom` (any OpenAI-compatible endpoint)
  - `skip` (no LLM, just echoes the transcript via TTS — for audio pipeline tests)
- **Multi-monitor capture** — each monitor sent to the model as its own image, preserving aspect ratio (so a portrait secondary monitor doesn't get squished into a wide composite).
- **Cursor visibility** — a high-contrast red crosshair is drawn on whichever screenshot contains the mouse, with the absolute coordinates passed in text too. Vision models can answer "what's near my cursor?" reliably.
- **Read-only tool calling** with OpenAI function-calling format:
  - `web_search` — DuckDuckGo search results
  - `fetch_url` — silent HTTP GET + HTML strip (no browser window)
  - `open_url` — opens a visible browser tab (used only when user explicitly asks)
  - `list_dir`, `read_file` — file-system reads gated by a whitelist + a blacklist of credential paths (`.env`, `*.key`, `.ssh/`, `Cookies`, ...). Out-of-whitelist requests trigger a voice confirmation flow.
  - Tool-call loop is bounded at 6 rounds; the final round strips tools to force a text answer (no "tool budget exhausted" dead air).
- **OCR fallback** for providers that don't support image input — uses RapidOCR (ONNX, no PaddlePaddle dep) for fast bilingual Chinese/English OCR.
- **Push-to-talk hotkey** — default `Pause` (chosen to avoid F-key clashes with IDEs and Office). Configurable via `HOTKEY` env var.
- **System tray client** — gray = disconnected, blue = idle, red = recording, amber = thinking, green = speaking. Right-click → Quit cleans up the server it auto-spawned.
- **One-click launcher** — `start.cmd` runs the GUI client via `pythonw.exe` (no console flash); the client auto-spawns the heavyweight bridge server in the background and kills it on quit.
- **Custom rules** (`rules.py`) — pattern → local action shortcuts that bypass the LLM entirely. Comes empty by default; one example (pinyin-fuzzy phonetic matching + local file playback) is included as a comment.
- **Silence + hallucination guards** — audio with peak < 0.01 is rejected before Whisper sees it, preventing the well-known "请不吝点赞订阅" hallucination on silent input. Reasoning models' `<think>...</think>` chains are stripped before TTS.

## Quick start

Requires Python 3.12, a CUDA-capable GPU (recommended), and a working microphone.

```powershell
# 1. Install deps
$py = "C:\Path\To\Python312\python.exe"
cd pc-bridge
& $py -m pip install -r requirements.txt

# 2. Set up env
copy .env.example .env
notepad .env
#   - set LLM_PROVIDER + the corresponding *_API_KEY
#   - tweak HOTKEY, MULTI_MONITOR, MAX_SCREEN_DIM if needed

# 3. Run
& $py voice_buddy.py     # tray app, auto-launches server
```

For a one-click experience: edit `start.cmd` to point at your `pythonw.exe`, then double-click. Drop a shortcut into `shell:startup` to launch on Windows boot.

## Layout

```
voice-buddy/
├── README.md              (this file)
├── README.zh.md           (Chinese)
├── pc-bridge/
│   ├── server.py          WebSocket bridge — Whisper, screen capture, LLM router, OCR, tool calling
│   ├── voice_buddy.py     Tray client — hotkey, mic, audio playback, auto-spawn server
│   ├── tools.py           Tool implementations (web_search / fetch_url / open_url / list_dir / read_file)
│   ├── rules.py           Hardcoded keyword rules — bypass LLM. Empty by default; add your own.
│   ├── start.cmd          Silent launcher (pythonw)
│   ├── requirements.txt
│   ├── .env.example
│   ├── test_client_pc_mic.py     Mic-driven CLI client (debug)
│   ├── test_client_synth.py      Mic-less client — synthesizes audio for E2E test
│   ├── probe_*.py                Per-provider sanity probes (text + vision)
│   ├── diag_mic.py / list_mics.py
│   └── probe_cursor.py           Verify cursor crosshair lands on your actual mouse
└── docs/
    ├── protocol.md        WebSocket protocol (control JSON + binary frames)
    └── wiring.md          (Historical) ESP32-S3-KORVO-2 hardware notes
```

## Why "korvo-voice-buddy" in the path?

This project started targeting an **ESP32-S3-KORVO-2** dev board (dual-mic far-field array + speaker amp) as the front-end. After verifying the hardware was healthy, an architecture review showed the board would only contribute far-field mic + optional wake word — every "smart" component already lived on the PC. Pivoted to PC-first; the folder name is the ghost of the original direction.

## Security notes

- Read-only by design. No `Bash`, `Write`, `Edit`, or anything that mutates state outside the whitelisted directories.
- `read_file` / `list_dir` are gated by:
  - a path whitelist (`ALLOWED_READ_DIRS` in `.env`)
  - a hard blacklist (`.env`, `*.key`, `.ssh`, `Cookies`, `Login Data`, ...) — applied **even inside the whitelist**
  - a per-file size cap (`MAX_READ_BYTES`)
  - a text-extension allowlist (no `.db`, `.pdf`, browser profile files, ...)
  - **voice confirmation** for paths outside the whitelist
- API keys live only in `.env`, which is `.gitignore`d.

## License

MIT.
