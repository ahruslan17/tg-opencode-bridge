<div align="center">

# 📡 tg-opencode-bridge

**Telegram as the remote control for your local [OpenCode](https://opencode.ai) agent.**

One forum topic = one OpenCode session. Replies stream in, tool requests turn into buttons, voice notes are transcribed on your own GPU, and your files never leave your machine.

[![CI](https://github.com/ahruslan17/tg-opencode-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/ahruslan17/tg-opencode-bridge/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![aiogram 3](https://img.shields.io/badge/aiogram-3.x-26A5E4?logo=telegram&logoColor=white)](https://aiogram.dev/)
[![uv](https://img.shields.io/badge/managed%20with-uv-DE5FE9)](https://docs.astral.sh/uv/)

[Features](#-features) ·
[Quick start](#-quick-start) ·
[Commands](#-commands) ·
[Configuration](#%EF%B8%8F-configuration) ·
[Security](#-security) ·
[Русская версия](README.ru.md)

</div>

---

## 💡 Why

You start a long task in OpenCode, then leave the desk. With this bridge you keep driving the same agent from your phone: send a screenshot of the bug, dictate the next step by voice, approve a `bash` call with one tap, and come back later to find the whole history in the OpenCode TUI.

The bridge does **not** embed a model client. It talks to `opencode serve` over HTTP + SSE, so sessions, tools, skills, MCP servers and permissions behave exactly as they do in the terminal.

```text
 ┌─ # fix-login-bug ─────────────────────────────────────────────┐
 │ you  🖼 screenshot.png  "login button does nothing on mobile"  │
 │ bot  Looking at src/auth/LoginForm.tsx …                       │
 │ bot  🔐 Нужно разрешение: bash  npm test -- LoginForm           │
 │      [ Разрешить ]  [ Всегда ]  [ Отклонить ]                  │
 │ you  🎤 voice note                                              │
 │ bot  🎙 ok, also add a regression test                          │
 │ bot  Done. The handler was bound before hydration; fixed it    │
 │      and added LoginForm.mobile.test.tsx (3 passed).           │
 └────────────────────────────────────────────────────────────────┘
```

## ✨ Features

<table>
<tr>
<td width="50%" valign="top">

**🧵 Topics as sessions**<br>
Every forum topic is its own OpenCode session. Run several tasks in parallel and jump between them from the Telegram topic list. The General topic and private chats share a default session.

</td>
<td width="50%" valign="top">

**⚡ Streaming replies**<br>
Text deltas are edited into a single message, throttled to stay inside Telegram rate limits. Long answers are split automatically.

</td>
</tr>
<tr>
<td valign="top">

**🔐 Permissions in chat**<br>
`permission.asked` events become inline buttons: allow once, always, or reject. Nothing runs without your tap unless you opt in.

</td>
<td valign="top">

**🖼 Screenshots and images**<br>
Photos and image documents become OpenCode file attachments. Albums are debounced into one request, up to 20 MB.

</td>
</tr>
<tr>
<td valign="top">

**🎙 Local voice transcription**<br>
OGG/Opus → 16 kHz WAV → [Voicium](https://github.com/ahruslan17/voicium) on your GPU. The transcript is shown back to you, then sent to the agent. Audio is deleted afterwards. Optional.

</td>
<td valign="top">

**🧾 Debug dumps**<br>
`/debug` returns a JSON file with session metadata, the full transcript with tool calls, instructions, and the tail of the bridge log.

</td>
</tr>
<tr>
<td valign="top">

**🎯 Model pinning**<br>
Sessions use `opencode-go/deepseek-v4.1-flash` with `variant: max` and the `build` agent; existing bindings are migrated on startup.

</td>
<td valign="top">

**💾 Durable bindings**<br>
Chat/topic → session mappings live in SQLite and survive restarts. Sessions are shared with your local OpenCode, so you can resume any of them in the TUI.

</td>
</tr>
<tr>
<td valign="top">

**🪨 Caveman ultra by default**<br>
A hard session instruction caps replies at 3 sentences or 60 words, removes filler, and suppresses lists unless you ask. Step-by-step plans stay explicit. `CAVEMAN_LEVEL=off` turns it off.

</td>
<td valign="top">

**🧱 Plain text output**<br>
No Markdown in replies. The bridge also strips bold markers, headings, fences, and links before delivery.

</td>
</tr>
</table>

## 🧭 How it works

```mermaid
flowchart LR
    TG["📱 Telegram<br/>forum topics"] -- long polling --> BR["🐍 aiogram bridge"]
    BR -- edits · buttons · files --> TG
    BR -- "HTTP: prompt, permissions" --> OC["🤖 opencode serve<br/>127.0.0.1:4097"]
    OC -- "SSE: deltas, tool events" --> BR
    BR -. voice .-> VC["🎙 ffmpeg + Voicium<br/>(local GPU)"]
    BR --- DB[("SQLite<br/>topic → session")]
    OC --> LLM["🧠 model provider"]
```

The bridge can either **manage** its own `opencode serve` (it starts the server and reads the generated password from stdout) or **attach** to one you already run.

Every session also receives your global `AGENTS.md` as an instruction entry, so the bot follows the same rules, skills, and project-memory conventions as your local OpenCode agent.

## 🚀 Quick start

### Requirements

- Python 3.11+ and [uv](https://docs.astral.sh/uv/)
- [OpenCode](https://opencode.ai) with a configured provider (`opencode auth login`)
- A Telegram bot, and for multiple sessions a supergroup with **Topics** enabled
- *Optional:* `ffmpeg` and [Voicium](https://github.com/ahruslan17/voicium) for voice messages

### 1 · Create the bot

1. Open [@BotFather](https://t.me/BotFather), run `/newbot`, save the token.
2. Create a **supergroup** and enable **Topics** in its settings.
3. Add the bot as an administrator with the **Manage topics** right.
   Without it `/new` can't create topics, but the bot still answers in topics you create by hand.
4. Get your numeric user id from [@userinfobot](https://t.me/userinfobot).

> [!TIP]
> A private chat with the bot works too; you just get a single session.

### 2 · Install

```sh
git clone https://github.com/ahruslan17/tg-opencode-bridge.git
cd tg-opencode-bridge
cp .env.example .env
uv sync
```

Minimal `.env`:

```dotenv
TELEGRAM_BOT_TOKEN=123456:replace-me
ALLOWED_USER_IDS=123456789
WORKSPACE_DIR=~/projects
OPENCODE_MODEL=opencode-go/deepseek-v4.1-flash
OPENCODE_VARIANT=max
OPENCODE_AGENT=build
AGENTS_MD_PATH=~/.config/opencode/AGENTS.md
CAVEMAN_LEVEL=ultra
```

### 3 · Run

```sh
uv run python -m bridge
```

Write anything in a topic and the agent starts working. 🎉

To reuse an OpenCode server that is already running, set `OPENCODE_URL`, `OPENCODE_PASSWORD` and `OPENCODE_MANAGED=0`.

## 💬 Commands

| Command | What it does |
|---|---|
| `/new [name]` | In General: create a new topic with its own session. Inside a topic: reset that topic's session. |
| `/sessions` | List chat/topic → session bindings for this chat. |
| `/status` | Session id, model, workspace, cost and token usage. |
| `/stop` | Interrupt the current run. |
| `/debug` | Send a JSON dump of the session and the bridge log. |
| `/help` | Show the command list. |

Any other message (text, photo, album, voice) goes to the agent. One run per session at a time: a second message while the agent is busy is rejected with a hint to wait or `/stop`.

## ⚙️ Configuration

All settings come from `.env` (see [`.env.example`](.env.example)).

<details open>
<summary><b>Telegram</b></summary>

| Variable | Default | Purpose |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | **required** | Bot token from BotFather. |
| `ALLOWED_USER_IDS` | **required** | Comma-separated numeric ids. `*` disables the allowlist (local tests only). |
| `TELEGRAM_PROXY` | — | HTTP proxy for the Bot API. |
| `TELEGRAM_API_BASE` | — | Custom Bot API server, e.g. a local one or a test double. |
| `STREAM_INTERVAL` | `1.2` | Minimum seconds between message edits. |

</details>

<details>
<summary><b>OpenCode</b></summary>

| Variable | Default | Purpose |
|---|---|---|
| `OPENCODE_MODEL` | `opencode-go/deepseek-v4.1-flash` | Model in `provider/model` form. |
| `OPENCODE_VARIANT` | `max` | Reasoning variant: `low`, `high`, `max`. |
| `OPENCODE_AGENT` | `build` | Agent id used for sessions. |
| `AGENTS_MD_PATH` | `~/.config/opencode/AGENTS.md` | Instruction file attached to every session; empty disables. |
| `CAVEMAN_LEVEL` | `ultra` | Reply style: `lite`, `full`, `ultra`, `off`. |
| `WORKSPACE_DIR` | home directory | Session working directory. The agent can reach anything this OS user can. |
| `OPENCODE_URL` | `http://127.0.0.1:4097` | Server URL in external mode. |
| `OPENCODE_PASSWORD` | — | Server password. Empty → managed mode. |
| `OPENCODE_MANAGED` | auto | Force managed (`1`) or external (`0`) mode. |
| `OPENCODE_PORT` | `4097` | Port for the managed server. |
| `OPENCODE_CMD` | `opencode` | OpenCode executable. |
| `AUTO_APPROVE_PERMISSIONS` | `0` | Approve every tool request automatically. ⚠️ Dangerous. |

</details>

<details>
<summary><b>Voice</b></summary>

| Variable | Default | Purpose |
|---|---|---|
| `VOICE_ENABLED` | `1` | Enable voice transcription. |
| `VOICE_LANG` | `ru` | Voicium language code. |
| `VOICIUM_CMD` | `voicium` | Voicium executable. |
| `VOICIUM_LIB` | `~/.local/lib/voicium` if present | Directory with `libggml-cuda.so`, prepended to `LD_LIBRARY_PATH`. |
| `FFMPEG_CMD` | `ffmpeg` | ffmpeg executable. |
| `VOICE_TIMEOUT` | `180` | Per-command timeout, seconds. |

</details>

<details>
<summary><b>Storage and logging</b></summary>

| Variable | Default | Purpose |
|---|---|---|
| `DB_PATH` | `./data/bridge.sqlite3` | SQLite binding store. |
| `LOG_LEVEL` | `INFO` | `DEBUG` logs every OpenCode event. |
| `LOG_FILE` | `./data/bridge.log` | Rotating log, 5 MB × 3. |

</details>

## 🎙 Voice messages

Voice is optional. First make sure Voicium can transcribe a file on its own:

```sh
voicium transcribe sample.wav --lang ru --backend auto
```

For every voice note the bridge then runs

```sh
ffmpeg -i voice.oga -ar 16000 -ac 1 -c:a pcm_s16le voice.wav
voicium transcribe voice.wav --lang "$VOICE_LANG" --backend auto
```

echoes the transcript with a 🎙 prefix and sends it to the agent. Audio files are deleted right after.

## 🛠 Run as a service

A systemd user unit is included in [`deploy/`](deploy/tg-opencode-bridge.service). It expects the repo at `~/tg-opencode-bridge`.

```sh
mkdir -p ~/.config/systemd/user
cp deploy/tg-opencode-bridge.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now tg-opencode-bridge
systemctl --user status tg-opencode-bridge
journalctl --user -u tg-opencode-bridge -f
```

Restart and stop:

```sh
systemctl --user restart tg-opencode-bridge
systemctl --user stop tg-opencode-bridge
```

Keep it running after you log out:

```sh
loginctl enable-linger "$USER"
```

<details>
<summary><b>Behind a proxy</b></summary>

- **Telegram Bot API:** `TELEGRAM_PROXY=http://host:port`.
- **Model traffic:** set `HTTPS_PROXY` for the bridge process; the managed `opencode serve` inherits it. If the OpenCode runtime ignores it, a host-wide WireGuard/tun is more reliable.

</details>

## 🔍 Debugging

`/debug` in any chat or topic sends a JSON file with:

- `session`: model, outcome, cost, tokens, timestamps;
- `export`: the full transcript, including tool calls;
- `instructions`: session instruction entries;
- `bridge_log_tail`: the last 200 lines of the bridge log.

Sessions live in the same local OpenCode database, so while the bot is idle you can open any of them on the machine:

```sh
opencode session list
opencode --session ses_...
opencode session export ses_...
```

Bridge logs go to `data/bridge.log` and, under systemd, to `journalctl`. Set `LOG_LEVEL=DEBUG` for per-event logging.

## 🔒 Security

> [!WARNING]
> This bridge lets a Telegram chat run commands on your machine **as your user**. Treat it like an SSH session.

- Keep `ALLOWED_USER_IDS` narrow; never use `*` outside a throwaway test.
- Bind OpenCode to `127.0.0.1` and never expose it publicly.
- Leave `AUTO_APPROVE_PERMISSIONS=0` unless you understand the risk.
- Point `WORKSPACE_DIR` at a project folder, not your whole home directory.
- Never commit `.env` (it is already in `.gitignore`). If the token leaks, `/revoke` it in BotFather.
- `/debug` exports contain prompts, tool output, paths and file contents: treat them as private.
- Skills, MCP servers and plugins from your global OpenCode config are available to the bot. Review them before giving it access to sensitive credentials.

Found a vulnerability? Please report it privately, see [SECURITY.md](SECURITY.md).

## 🚧 Limitations

- One active run per session.
- SSE is live-only: events are not replayed after a reconnect, so an interrupted reply may miss its final update.
- No PDF, video or sticker support yet.
- The bot's own UI strings (buttons, status messages) are in Russian for now.
- Markdown is intentionally flattened to plain text; code blocks arrive as plain text too.
- Replies longer than 3800 characters are split into several messages.

## 🧪 Development

```sh
uv sync
uv run python -m compileall -q bridge tests
uv run python -m tests.test_plain   # Markdown stripping
uv run python -m tests.test_voice   # needs ffmpeg + Voicium
uv run python -m tests.e2e          # needs OpenCode auth, spends model tokens
```

`tests.e2e` starts a fake Bot API and a real `opencode serve` in a temporary workspace, then checks private chats, topics, images, voice, `/debug`, the pinned model and the plain-text instruction. CI runs only the syntax check and `test_plain`, since the rest needs a GPU, Voicium and model credentials.

<details>
<summary><b>Project layout</b></summary>

```text
bridge/
  app.py        aiogram handlers, streaming, permissions, /debug
  config.py     environment configuration
  db.py         chat/topic → session bindings
  opencode.py   HTTP client, SSE parser, managed server
  sse.py        text/event-stream decoder
  voice.py      ffmpeg + Voicium pipeline
tests/
  fake_bot_api.py  minimal Bot API double
  e2e.py           end-to-end integration test
  test_plain.py    Markdown stripping checks
  test_voice.py    local transcription check
deploy/
  tg-opencode-bridge.service
```

</details>

## 📄 License

[MIT](LICENSE) © ahruslan17
