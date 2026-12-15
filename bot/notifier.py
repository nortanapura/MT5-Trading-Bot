"""Optional Telegram messages. Silently does nothing if no token is configured.

Test your setup with:   python -m bot.notifier
Find your chat id with: python -m bot.notifier --find-id
"""
import logging

import requests

import config

log = logging.getLogger("notify")


def send(text: str) -> bool:
    """Send a Telegram message. Returns True on success. Never raises: a failed alert must not stop trading."""
    log.info(text.replace("\n", " | "))
    if not (config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID):
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                          data={"chat_id": config.TELEGRAM_CHAT_ID, "text": text}, timeout=10)
    except requests.RequestException as e:
        log.warning("Telegram: could not reach api.telegram.org (%s)", type(e).__name__)
        return False
    if r.status_code != 200:
        try:
            why = r.json().get("description", r.text)
        except ValueError:
            why = r.text[:200]
        log.warning("Telegram rejected the message (HTTP %s): %s", r.status_code, why)
        return False
    return True


def diagnose() -> str:
    """Human-readable explanation of what is wrong with the Telegram setup (or 'OK')."""
    if not config.TELEGRAM_BOT_TOKEN:
        return "TELEGRAM_BOT_TOKEN is empty. Is it in your .env file (in the project folder, named exactly .env)?"
    if not config.TELEGRAM_CHAT_ID:
        return "TELEGRAM_CHAT_ID is empty. Fill it in .env (get it from @userinfobot)."
    if not config.TELEGRAM_CHAT_ID.lstrip("-").isdigit():
        return "TELEGRAM_CHAT_ID should be a number like 987654321, not a name or @username."
    if ":" not in config.TELEGRAM_BOT_TOKEN or " " in config.TELEGRAM_BOT_TOKEN:
        return "TELEGRAM_BOT_TOKEN looks wrong: it should look like 123456789:ABCdef... with no spaces or quotes."
    return "OK"


def find_chat_ids() -> None:
    """Print the chat ids of people who have messaged your bot (so you can copy the right one into .env)."""
    if not config.TELEGRAM_BOT_TOKEN:
        raise SystemExit("PROBLEM: TELEGRAM_BOT_TOKEN is empty in .env")
    try:
        r = requests.get(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/getUpdates", timeout=10)
        data = r.json()
    except (requests.RequestException, ValueError) as e:
        raise SystemExit(f"Could not ask Telegram ({type(e).__name__}). Check your internet connection.")
    if not data.get("ok"):
        raise SystemExit(f"Telegram says: {data.get('description')}")
    seen = {}
    for u in data.get("result", []):
        msg = u.get("message") or u.get("channel_post") or {}
        chat = msg.get("chat")
        if chat:
            seen[chat["id"]] = chat.get("first_name") or chat.get("title") or chat.get("username") or "?"
    if not seen:
        raise SystemExit("No messages found. Open YOUR bot in Telegram (search its username), press Start, "
                         "send it 'hello', then run this again.")
    print("Chats that have messaged your bot:")
    for cid, name in seen.items():
        print(f"  TELEGRAM_CHAT_ID={cid}   ({name})")
    print("Copy the line for yourself into .env, then run: python -m bot.notifier")


def main() -> None:
    import sys
    if "--find-id" in sys.argv:
        find_chat_ids()
        return
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    problem = diagnose()
    if problem != "OK":
        raise SystemExit("PROBLEM: " + problem)
    if send("Test message from your MT5 trading bot"):
        print("Sent! Check Telegram.")
    else:
        print("Not sent. Common reasons:\n"
              " - 'chat not found': you have not pressed Start in your bot's chat yet, or the chat id is wrong\n"
              "     -> run:  python -m bot.notifier --find-id\n"
              " - 'Unauthorized': the token is wrong or was revoked\n"
              " - 'could not reach': no internet, or a firewall/VPN is blocking api.telegram.org")


if __name__ == "__main__":
    main()
