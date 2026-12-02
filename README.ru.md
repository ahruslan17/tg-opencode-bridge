# Telegram ↔ OpenCode bridge

Бот для Telegram, который прокидывает сообщения в OpenCode, запущенный на этой же машине. Агент работает с локальными файлами, ответы стримятся в чат.

В супергруппе с топиками каждая тема — отдельная сессия OpenCode. Можно вести несколько задач параллельно и возвращаться к ним через список тем Telegram.

## Что нужно

- Python 3.11+
- OpenCode с выполненным `opencode auth login` и подпиской OpenCode Go
- Бот в Telegram и супергруппа с включёнными топиками
- `ffmpeg` и установленный Voicium с рабочим GPU-бэкендом для голосовых

## Настройка Telegram

1. Создай бота у [@BotFather](https://t.me/BotFather) командой `/newbot`, сохрани токен.
2. Создай супергруппу, включи в её настройках **Topics**.
3. Добавь бота в группу и сделай администратором с правом **Manage topics**. Без этого `/new` не сможет создавать темы, но писать в уже созданные темы бот сможет.
4. Узнай свой numeric user id через [@userinfobot](https://t.me/userinfobot).

Бот отвечает только пользователям из `ALLOWED_USER_IDS`. Остальные сообщения игнорируются.

## Установка

```sh
cd ~/tg-opencode-bridge
cp .env.example .env
$EDITOR .env
uv sync
uv run python -m bridge
```

Минимальный `.env`:

```dotenv
TELEGRAM_BOT_TOKEN=123456:ABC...
ALLOWED_USER_IDS=123456789
WORKSPACE_DIR=~/projects
OPENCODE_MODEL=opencode-go/deepseek-v4.1-flash
OPENCODE_VARIANT=max
OPENCODE_AGENT=build
AGENTS_MD_PATH=~/.config/opencode/AGENTS.md
CAVEMAN_LEVEL=ultra
```

Модель задаётся в формате `provider/model`. По умолчанию бот использует `opencode-go/deepseek-v4.1-flash` с вариантом `max` по подписке OpenCode Go, агент `build`. При старте модель, агент и стиль применяются и к уже созданным сессиям, `/status` показывает фактическую модель и вариант.

Бот читает `~/.config/opencode/AGENTS.md` и прикрепляет его к каждой сессии. Поэтому правила, скиллы и память проекта те же, что у локального агента OpenCode. Путь задаётся `AGENTS_MD_PATH`.

Стиль по умолчанию — caveman ultra: максимум 3 предложения или 60 слов, без списков без прямой просьбы. Пошаговые планы остаются явными. `CAVEMAN_LEVEL=off` отключает сжатие.

С пустым `OPENCODE_PASSWORD` бот сам запускает `opencode serve` на `127.0.0.1:4097` и читает сгенерированный пароль из вывода. Если сервер уже запущен, укажи `OPENCODE_URL` и `OPENCODE_PASSWORD`.

`WORKSPACE_DIR=~/projects` ограничивает агента этой папкой. Если поставить `~`, он получит весь домашний каталог, включая `.env`, ключи и личные файлы. `ALLOWED_USER_IDS=*` пускает любого участника группы к агенту, используй только на локальном тесте.

English documentation: [README.md](README.md).

## Как пользоваться

- Напиши сообщение в личку боту: создастся сессия, агент начнёт работу.
- В супергруппе с топиками напиши в любую тему: для неё создастся отдельная сессия.
- Пришли скриншот или картинку: файл скачается в `$WORKSPACE_DIR/.tg-uploads/`, подпись станет запросом. Альбом склеивается в один запрос, лимит 20 МБ.
- Пришли голосовое: бот скачает OGG, сконвертирует в WAV, расшифрует через локальный Voicium на GPU, покажет текст с `🎙` и отправит его агенту.
- `/new [название]` в General создаёт новую тему и сессию. Внутри темы — пересоздаёт сессию для этой темы.
- `/sessions` показывает привязки чата.
- `/status` показывает сессию, папку, стоимость и токены.
- `/debug` присылает JSON-дамп сессии и логов.
- `/stop` прерывает выполнение.

Запросы разрешений приходят отдельным сообщением с кнопками «Разрешить», «Всегда», «Отклонить». `AUTO_APPROVE_PERMISSIONS=1` отключает кнопки и разрешает всё автоматически, это опасно.

Ответы стримятся в одно сообщение с интервалом `STREAM_INTERVAL`. Длинные ответы делятся на части по 3800 символов.

Формат ответов — обычный текст. Каждая сессия получает инструкцию не использовать Markdown, а бридж дополнительно убирает `**`, обратные кавычки, заголовки и ссылки перед отправкой в Telegram.

Для голосовых используется локальный Voicium:

```dotenv
VOICE_ENABLED=1
VOICE_LANG=ru
VOICIUM_LIB=~/.local/lib/voicium
```

`VOICE_LANG` задаёт язык распознавания. Voicium вызывается как `voicium transcribe <wav> --lang <lang> --backend auto`; аудиофайлы удаляются после расшифровки.

## Проверка без Telegram

E2E-тест поднимает фейковый Bot API, настоящий `opencode serve` и проверяет личку и группу с топиками. Тратит токены модели.

```sh
uv run python -m tests.e2e
```

Отдельные проверки:

```sh
uv run python -m tests.test_plain
uv run python -m tests.test_voice
```

`test_voice` берёт `jfk.wav` из репозитория Voicium, конвертирует в OGG и прогоняет полный путь через ffmpeg и Voicium. Занимает около секунды на GPU.

Ожидаемый вывод:

```
bot connected to fake API
private ok: sendMessage -> 'pong'
model: opencode-go/deepseek-v4.1-flash
instructions: ['telegram-plain']
debug ok
topic created: {'chat_id': '-1001234567890', 'name': 'smoke topic'} -> thread N
topic ok: sendMessage -> 'topic42'
photo ok: sendMessage -> 'imageok'
voice ok: sendMessage -> '🎙 And so my fellow Americans...'
```

## systemd

```sh
mkdir -p ~/.config/systemd/user
cp deploy/tg-opencode-bridge.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now tg-opencode-bridge
systemctl --user status tg-opencode-bridge
journalctl --user -u tg-opencode-bridge -f
```

Перезапуск и остановка:

```sh
systemctl --user restart tg-opencode-bridge
systemctl --user stop tg-opencode-bridge
```

Чтобы сервис работал без активной сессии:

```sh
loginctl enable-linger ruslan
```

## Прокси

- Telegram Bot API: `TELEGRAM_PROXY=http://host:port` (HTTP-прокси).
- Трафик модели: переменная `HTTPS_PROXY` для процесса бриджа, её наследует дочерний `opencode serve`. Если Bun её не подхватит, надёжнее WireGuard/tun на весь хост.

## Отладка

`/debug` в чате или теме присылает JSON-файл:

- `session` — модель, статус, стоимость, токены, время;
- `export` — полный транскрипт с сообщениями и вызовами инструментов;
- `instructions` — инструкции сессии, включая `telegram-plain`;
- `bridge_log_tail` — последние 200 строк лога бриджа.

Логи пишутся в `data/bridge.log` с ротацией 5 МБ × 3 и дублируются в journalctl. Для событий OpenCode:

```dotenv
LOG_LEVEL=DEBUG
```

Сессии общие с локальным OpenCode. Пока бот не выполняет задачу, сессию можно открыть на машине:

```sh
opencode session list
opencode --session ses_...
opencode session export ses_...
```

В TUI видно всю историю, вызовы инструментов и ошибки. Это удобнее, чем разбирать ответ в Telegram.

## Ограничения текущей версии

- Текст, изображения и голосовые. PDF, видео и стикеры пока не передаются.
- Список тем Telegram боту недоступен, привязки хранятся в `data/bridge.sqlite3`.
- При обрыве SSE-потока события не переигрываются; незавершённый ответ может остаться без финального обновления.
- Одна активная задача на сессию. Второе сообщение во время работы отклоняется с просьбой подождать или `/stop`.

## Структура

```
bridge/config.py    настройки из .env
bridge/db.py        привязки chat/thread -> session
bridge/opencode.py  HTTP-клиент, SSE, запуск opencode serve
bridge/app.py       aiogram-хендлеры, стрим, разрешения
tests/e2e.py        проверка через фейковый Bot API
```
