"""Optional Telegram messages. Silently does nothing if no token is configured."""
import logging

import requests

import config

log = logging.getLogger("notify")


def send(text: str) -> None:
    log.info(text.replace("\n", " | "))
    if not (config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID):
        return
    try:
        requests.post(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                      data={"chat_id": config.TELEGRAM_CHAT_ID, "text": text}, timeout=10)
    except requests.RequestException as e:
        log.warning("Telegram failed: %s", e)
