# Telegram ↔ OpenCode Bridge

[![CI](https://github.com/ahruslan17/tg-opencode-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/ahruslan17/tg-opencode-bridge/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

Telegram is the remote control for an OpenCode agent running on your own machine.
Each forum topic maps to one OpenCode session. Replies stream into Telegram, tool
requests become inline buttons, and your files stay local.

The bridge does not embed a model client. It talks to `opencode serve` over HTTP
and SSE, so sessions, tools, skills, MCP servers, and permissions behave exactly
as they do in the OpenCode TUI.

```
Telegram  ──long polling──▶  aiogram bridge  ──HTTP──▶  OpenCode server
   ▲                              │  ▲                      │
   └────── edits/buttons ─────────┘  └──────SSE─────────────┘
                                  │                         │
                           ffmpeg + Voicium          opencode-go / model
```

## Features

- **Topics as sessions.** A forum topic is a separate OpenCode session; the
  General topic and private chats use one default session.
- **Streaming replies.** Text deltas are edited into one Telegram message,
  throttled to respect Telegram limits.
- **Permissions in chat.** `permission.asked` events become inline buttons:
  allow once, always, or reject.
- **Screenshots and images.** Photos and image documents become OpenCode file
  attachments. Albums are debounced and sent together, up to 20 MB.
- **Voice messages.** OGG/Opus is converted to 16 kHz WAV and transcribed by a
  local [Voicium](https://github.com/ahruslan17/voicium) GPU backend before the
  text is sent to the agent. Optional.
- **Plain text output.** Every session receives a no-Markdown instruction and a
  defensive Markdown stripper runs before delivery.
- **Model pinning.** Sessions are created with a per-session model, default
  `opencode-go/deepseek-v4.1-flash`; existing bindings are migrated on startup.
- **Managed or external server.** The bridge can start its own
  `opencode serve` and read the generated password, or connect to an existing
  server with `OPENCODE_URL` and `OPENCODE_PASSWORD`.
- **Debug dumps.** `/debug` exports the full session transcript, instructions,
  model state, and the tail of the bridge log as a JSON file.
- **Durable bindings.** Chat/topic to session mappings live in SQLite and
  survive restarts.

## Requirements

- Python 3.11+
- [uv](https://docs.astral.sh/uv/)
- OpenCode V2 with a configured provider (`opencode auth login`)
- A Telegram bot and, for multiple sessions, a supergroup with Topics enabled
- Optional: `ffmpeg` and Voicium for voice messages

## Quick start

### 1. Create the bot

1. Open [@BotFather](https://t.me/BotFather), run `/newbot`, save the token.
2. Create a **supergroup** and enable **Topics** in its settings.
3. Add the bot and make it an administrator with **Manage topics**. Without
   that right `/new` cannot create topics, though the bot can still post in
   topics created by hand.

A private chat works too, but gives you a single session.

### 2. Install

```sh
git clone https://github.com/ahruslan17/tg-opencode-bridge.git
cd tg-opencode-bridge
cp .env.example .env
uv sync
```

Edit `.env`:

```dotenv
TELEGRAM_BOT_TOKEN=123456:replace-me
ALLOWED_USER_IDS=123456789
WORKSPACE_DIR=~/projects
OPENCODE_MODEL=opencode-go/deepseek-v4.1-flash
```

Get your numeric user id from [@userinfobot](https://t.me/userinfobot). The bot
ignores everyone outside `ALLOWED_USER_IDS`; `*` allows anyone, which is only
safe for a local test.

### 3. Run

```sh
uv run python -m bridge
```

With an empty `OPENCODE_PASSWORD`, the bridge starts `opencode serve` on
`127.0.0.1:4097` and reads the generated password from stdout. To reuse a
running server, set `OPENCODE_URL`, `OPENCODE_PASSWORD`, and
`OPENCODE_MANAGED=0`.

## Commands

| Command | What it does |
|---|---|
| `/new [name]` | Create a topic and session. Inside a topic, reset that topic's session. |
| `/sessions` | List chat/topic bindings for the current chat. |
| `/status` | Show session id, model, workspace, cost, and token usage. |
| `/stop` | Interrupt the current run. |
| `/debug` | Send a JSON dump: session info, full transcript, instructions, log tail. |
| `/help` | Show the command list. |

Any other text message is sent to the agent. A second message while a session
is running is rejected with a request to wait or use `/stop`.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | required | Bot token from BotFather. |
| `ALLOWED_USER_IDS` | required | Comma-separated numeric ids; `*` disables the allowlist. |
| `WORKSPACE_DIR` | current home | OpenCode session directory. The agent can reach anything this user can. |
| `OPENCODE_MODEL` | `opencode-go/deepseek-v4.1-flash` | Model in `provider/model` form. |
| `OPENCODE_URL` | `http://127.0.0.1:4097` | External server URL. |
| `OPENCODE_PASSWORD` | empty | Password for an external server. Empty starts a managed server. |
| `OPENCODE_MANAGED` | auto | Force managed/external mode. |
| `OPENCODE_PORT` | `4097` | Port for the managed server. |
| `OPENCODE_CMD` | `opencode` | OpenCode executable. |
| `DB_PATH` | `./data/bridge.sqlite3` | SQLite binding store. |
| `STREAM_INTERVAL` | `1.2` | Minimum seconds between Telegram edits. |
| `AUTO_APPROVE_PERMISSIONS` | `0` | Auto-approve every tool request. Dangerous. |
| `TELEGRAM_PROXY` | empty | HTTP proxy for the Telegram Bot API. |
| `VOICE_ENABLED` | `1` | Enable voice transcription. |
| `VOICE_LANG` | `ru` | Voicium language code. |
| `VOICIUM_CMD` | `voicium` | Voicium executable. |
| `VOICIUM_LIB` | `~/.local/lib/voicium` if present | Directory with `libggml-cuda.so`. |
| `FFMPEG_CMD` | `ffmpeg` | ffmpeg executable. |
| `VOICE_TIMEOUT` | `180` | Per-command timeout, seconds. |
| `LOG_LEVEL` | `INFO` | `DEBUG` logs every OpenCode event. |
| `LOG_FILE` | `./data/bridge.log` | Rotating log file, 5 MB × 3. |

## Voice setup

Voice is optional. Install Voicium and confirm that file transcription works:

```sh
voicium transcribe sample.wav --lang ru --backend auto
```

The CUDA build needs its library on `LD_LIBRARY_PATH`. The bridge prepends
`VOICIUM_LIB` automatically; the default is `~/.local/lib/voicium` when that
directory exists.

The bridge downloads the Telegram voice file, runs:

```sh
ffmpeg -i voice.oga -ar 16000 -ac 1 -c:a pcm_s16le voice.wav
voicium transcribe voice.wav --lang ru --backend auto
```

and shows the transcript with a 🎙 prefix before sending it to the agent. Audio
files are deleted after transcription.

## Debugging

From Telegram, `/debug` sends a JSON file containing:

- session metadata: model, outcome, cost, tokens, timestamps;
- the full projected transcript, including tool calls;
- session instruction entries;
- the last 200 lines of the bridge log.

Sessions share the local OpenCode database, so the same session can be opened on
the machine while the bot is idle:

```sh
opencode session list
opencode --session ses_...
opencode session export ses_...
```

The TUI shows the full tool history and errors. Bridge logs go to
`data/bridge.log` and, under systemd, to `journalctl --user -u tg-opencode-bridge`.
Set `LOG_LEVEL=DEBUG` for per-event logging.

`/debug` contains message text and tool output. Treat it as private data.

## Security

This project gives a Telegram chat the ability to run commands on your machine
as your user. Treat it like an SSH session:

- Keep `ALLOWED_USER_IDS` narrow and never use `*` outside a throwaway test.
- Bind the OpenCode server to `127.0.0.1`. Never expose it publicly.
- Keep `AUTO_APPROVE_PERMISSIONS=0` unless you understand the risk.
- Point `WORKSPACE_DIR` at a project directory, not your whole home.
- Do not commit `.env`; it is already in `.gitignore`.
- If a token leaks, revoke it with BotFather `/revoke` and update `.env`.

Skills, MCP servers, and plugins from your global OpenCode config are available
to the bot. Review them before giving the bot access to corporate credentials.

## Limitations

- One active run per session.
- SSE subscriptions are live-only; events are not replayed after a reconnect.
- No PDF, video, or sticker support.
- Markdown is intentionally flattened, so code blocks arrive as plain text.
- Telegram messages are capped at 4096 characters; long replies are split.

## Development

```sh
uv sync
uv run python -m compileall -q bridge tests
uv run python -m tests.test_plain
uv run python -m tests.test_voice   # needs ffmpeg + Voicium
uv run python -m tests.e2e          # needs OpenCode auth; spends model tokens
```

`tests.e2e` starts a fake Bot API and a real `opencode serve` in a temporary
workspace. It checks text, topics, images, voice, `/debug`, the pinned model, and
the plain-text instruction. CI only runs the syntax check and `test_plain`,
because the integration tests need a GPU, Voicium, and model credentials.

## Project layout

```
bridge/
  app.py        aiogram handlers, streaming, permissions, /debug
  config.py     environment configuration
  db.py         chat/topic to session bindings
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

Russian documentation: [README.ru.md](README.ru.md).

## License

MIT. See [LICENSE](LICENSE).
