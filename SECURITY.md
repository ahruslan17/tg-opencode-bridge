# Security policy

This project exposes an OpenCode agent running on your machine to a Telegram
chat. Anyone who controls an allowed Telegram account can execute commands as
your operating-system user.

## Reporting

Do not open a public issue for a leaked token, an authentication bypass, or a
path that lets an unauthorized Telegram user reach the agent. Use GitHub's
private vulnerability reporting for this repository instead.

## Operational requirements

- Keep `ALLOWED_USER_IDS` narrow.
- Bind the OpenCode server to `127.0.0.1`.
- Leave `AUTO_APPROVE_PERMISSIONS=0` unless the risk is understood.
- Use a dedicated `WORKSPACE_DIR` instead of the entire home directory.
- Revoke a leaked bot token with BotFather `/revoke` and update `.env`.
- Treat `/debug` exports as sensitive: they contain prompts, tool output, paths,
  and local file contents.

There is no supported multi-tenant mode. Run one bridge per user and machine.
