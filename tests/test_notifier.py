import logging

import pytest
import requests

import config
from bot import notifier


class FakeResp:
    def __init__(self, code, body):
        self.status_code, self._body, self.text = code, body, str(body)

    def json(self):
        return self._body


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "123:ABC")
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "42")


def test_no_token_is_silent_noop(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "")
    assert notifier.send("hi") is False


def test_success(configured, monkeypatch):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResp(200, {"ok": True}))
    assert notifier.send("hi") is True


def test_telegram_error_is_explained(configured, monkeypatch, caplog):
    monkeypatch.setattr(requests, "post",
                        lambda *a, **k: FakeResp(400, {"ok": False, "description": "Bad Request: chat not found"}))
    with caplog.at_level(logging.WARNING):
        assert notifier.send("hi") is False
    assert "chat not found" in caplog.text


def test_network_error_never_raises(configured, monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("no internet")
    monkeypatch.setattr(requests, "post", boom)
    assert notifier.send("hi") is False


def test_token_not_leaked_in_logs(configured, monkeypatch, caplog):
    def boom(*a, **k):
        raise requests.ConnectionError("https://api.telegram.org/bot123:ABC/sendMessage failed")
    monkeypatch.setattr(requests, "post", boom)
    with caplog.at_level(logging.INFO):
        notifier.send("hi")
    assert "123:ABC" not in caplog.text


def test_diagnose(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "")
    assert "TOKEN is empty" in notifier.diagnose()
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "123:ABC")
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "@myname")
    assert "number" in notifier.diagnose()
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "42")
    assert notifier.diagnose() == "OK"
