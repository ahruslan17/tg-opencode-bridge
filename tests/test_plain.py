from __future__ import annotations

from bridge.app import telegram_plain


def main() -> None:
    cases = {
        "**bold** и `code`": "bold и code",
        "# Заголовок\nтекст": "Заголовок\nтекст",
        "- один\n- два": "• один\n• два",
        "[ссылка](https://example.com)": "ссылка (https://example.com)",
        "```python\nprint(1)\n```": "print(1)",
        "обычный текст": "обычный текст",
    }
    for source, expected in cases.items():
        actual = telegram_plain(source)
        assert actual == expected, (source, actual, expected)
    print("plain ok")


if __name__ == "__main__":
    main()
