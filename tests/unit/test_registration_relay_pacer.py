"""Офлайн-проверка: очередь стартов не живёт внутри ``page.route``.

Прогон 118 (30.11.2026): E2E-33 красный при живом стенде. ``start`` ответил
``200`` через 98,8 с после начала шага, потому что пауза троттлера
(``QA_REG_START_MIN_INTERVAL=100`` в CI) вызывалась из обработчика
``page.route``, а браузер в этот момент ждал ответ витрины и его
``wait_for_selector`` истёк раньше. Ремонт держится на двух инвариантах, и оба
проверяются здесь без сети:

* обработчик ``page.route`` отвечает без сна — ни очереди, ни повторов после
  ``429`` (``pace=False`` + неспящий ``pacer``);
* место в очереди берёт кейс до ``callback`` капчи и записывает паузу в журнал,
  а случай ``200`` без экрана кода называется причиной, а не «голым» таймаутом.
"""

from __future__ import annotations

import pytest
import requests

import qa.http
from qa.config import QaConfig
from tests.e2e import test_registration_ui as relay

pytestmark = pytest.mark.unit


class _FakeUpstreamResponse:
    """Кусочек ``requests.Response`` в том объёме, который читает ретранслятор."""

    def __init__(self, status_code: int = 200, text: str = '{"challenge_id":"x"}') -> None:
        self.status_code = status_code
        self.text = text
        self.content = text.encode("utf-8")
        self.headers = {"content-type": "application/json"}
        self.url = "https://api.test.tamir.rs/store/registration/start"
        self.raw = _FakeRawHeaders()


class _FakeRawHeaders:
    def getlist(self, name: str) -> list[str]:
        return []


class _FakeRequest:
    url = "https://test.tamir.rs/api/medusa/store/registration/start"
    post_data = '{"email":"qa@example.com"}'


class _FakeRoute:
    def __init__(self) -> None:
        self.request = _FakeRequest()
        self.fulfilled: dict[str, object] = {}

    def fulfill(self, **kwargs: object) -> None:
        self.fulfilled = kwargs


class _FakePage:
    """Минимум интерфейса Playwright: ``route`` + ``context.add_cookies``."""

    def __init__(self) -> None:
        self.handler = None
        self.context = self

    def route(self, _pattern: str, handler) -> None:
        self.handler = handler

    def add_cookies(self, _jar: list[dict[str, str]]) -> None:
        pass


def _config() -> QaConfig:
    return QaConfig(env="staging", web_url="https://test.tamir.rs",
                    api_url="https://api.test.tamir.rs")


def _forbid_queue(monkeypatch) -> None:
    """Любое обращение к настоящей очереди из обработчика — сразу ошибка."""

    def _boom(**_kwargs):
        raise AssertionError("обработчик page.route не имеет права вставать в очередь")

    monkeypatch.setattr(qa.http, "wait_before_registration_start", _boom)
    monkeypatch.setattr(relay, "wait_before_registration_start", _boom)


def test_relay_client_has_a_sleepless_pacer() -> None:
    """Клиент handler'а не спит: его ``pacer`` возвращает нулевую паузу."""
    client = relay._relay_http_client(_config())
    assert client.pacer() == 0.0


def test_relay_handler_answers_without_queueing(monkeypatch) -> None:
    """``start`` из ``page.route`` уходит на стенд без очереди и без повторов.

    ``requests.Session.request`` подменён, поэтому тест офлайновый. Если в
    обработчик вернутся и очередь, и повтор после ``429``, проверка поймает это
    на ``_forbid_queue`` или на зависшей паузе — и прогон 118 вернётся.
    """
    _forbid_queue(monkeypatch)
    monkeypatch.setattr(requests.Session, "request",
                        lambda self, method, url, **kwargs: _FakeUpstreamResponse())

    page = _FakePage()
    relay_log = relay._relay_registration_requests(page, _config())
    route = _FakeRoute()
    page.handler(route)

    assert route.fulfilled["status"] == 200
    assert "start: 200" in relay_log["responses"]
    assert "throttled" not in relay_log and "relay_error" not in relay_log


def test_relay_handler_reports_stand_throttle_without_sleeping(monkeypatch) -> None:
    """``429`` стенда уходит витрине и записывается в журнал, пауз нет."""
    _forbid_queue(monkeypatch)
    monkeypatch.setattr(__import__("requests").Session, "request",
                        lambda self, method, url, **kwargs:
                        _FakeUpstreamResponse(429, '{"code":"TOO_MANY_REQUESTS"}'))

    page = _FakePage()
    relay_log = relay._relay_registration_requests(page, _config())
    route = _FakeRoute()
    page.handler(route)

    assert route.fulfilled["status"] == 429
    assert "throttled" in relay_log


def test_case_reserves_slot_before_the_browser_asks(monkeypatch) -> None:
    """Очередь берёт кейс и пишет паузу в журнал ретранслятора."""
    booked: list[bool] = []

    def _fake_wait(**_kwargs) -> float:
        booked.append(True)
        return 12.5

    monkeypatch.setattr(relay, "wait_before_registration_start", _fake_wait)
    relay_log: dict[str, str] = {}

    relay._reserve_registration_start(relay_log)

    assert booked == [True]
    assert "12.5" in relay_log["pacer"]


def test_two_hundred_without_code_screen_is_named(monkeypatch) -> None:
    """``start`` ответил ``200``, экрана кода нет — падение с объяснением."""
    monkeypatch.setattr(relay, "_attach_relay_log", lambda _log: None)
    relay_log = {
        "responses": 'start: 200 {"challenge_id":"767d241eec"}\n',
        "pacer": "бронь start: пауза 98.7 с до запроса витрины",
    }

    with pytest.raises(pytest.fail.Exception) as caught:
        relay._explain_missing_code_screen(relay_log)

    message = str(caught.value)
    assert "start: 200" in message
    assert f"за {relay.CODE_SCREEN_TIMEOUT_MS // 1000} с" in message
    assert "пауза 98.7 с" in message


def test_missing_request_is_named_too(monkeypatch) -> None:
    """Ни одного запроса от витрины — тоже объяснение, а не молчаливый таймаут."""
    monkeypatch.setattr(relay, "_attach_relay_log", lambda _log: None)

    with pytest.raises(pytest.fail.Exception) as caught:
        relay._explain_missing_code_screen({"pacer": "бронь start: пауза 0.0 с"})

    assert "не отправила ни одного запроса" in str(caught.value)
