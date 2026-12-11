"""Connect the Telegram bot:  python -m hunter.telegram_setup
Paste the bot's token from @BotFather when asked (it is hidden as you type). This finds the group the bot is in,
sends a test message there, and saves TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID as GitHub secrets of this repo.
Before running it: add the bot to your group and send any message in the group."""
import getpass
import json
import subprocess
import sys
import urllib.parse
import urllib.request

from .sync import repo


def call(token, method, **params):
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = urllib.parse.urlencode(params).encode() if params else None
    with urllib.request.urlopen(url, data=data, timeout=30) as f:
        return json.load(f)


def main():
    from .common import env
    token = env("TELEGRAM_BOT_TOKEN") or getpass.getpass("Paste the bot token from BotFather (hidden), then press Enter: ").strip()
    try:
        me = call(token, "getMe")["result"]
    except Exception:
        sys.exit("That token didn't work. Copy it again from BotFather (the long line after 'Use this token').")
    chats = {}
    for u in call(token, "getUpdates").get("result", []):
        for k in ("message", "my_chat_member", "chat_member"):
            c = (u.get(k) or {}).get("chat")
            if c and c.get("type") in ("group", "supergroup"):
                chats[c["id"]] = c.get("title", "")
    if not chats:
        sys.exit(f"@{me['username']} hasn't seen a group yet. Send a message in the group, then run this again.")
    named = [i for i, t in chats.items() if t.lower() == "internsearch"]
    chat = named[-1] if named else list(chats)[-1]
    call(token, "sendMessage", chat_id=chat,
         text="✅ InternSearch is connected. Job updates for both of you will come here.")
    r = repo()
    for name, value in (("TELEGRAM_BOT_TOKEN", token), ("TELEGRAM_CHAT_ID", str(chat))):
        subprocess.run(["gh", "secret", "set", name, "-R", r], input=value.encode(), check=True)
    from .common import ROOT  # also keep the group id in your local .env (for local runs and test builds)
    envf = ROOT / ".env"
    lines = envf.read_text(encoding="utf-8").splitlines() if envf.exists() else []
    lines = [x for x in lines if not x.startswith("TELEGRAM_CHAT_ID=")] + [f"TELEGRAM_CHAT_ID={chat}"]
    envf.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Done: @{me['username']} posts to '{chats[chat]}'. Check the group for the test message.")


if __name__ == "__main__":
    main()
