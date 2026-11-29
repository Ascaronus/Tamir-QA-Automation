"""Офлайн-проверки троттлера стартов регистрации.

Сеть не используется: проверяется арифметика часового окна, разбор ``429`` и
поведение клиента на подменённом сетевом слое. Именно эта арифметика красила
прогоны в ``main``: лимит стенда на ``start`` считается по IP хоста, а не по
процессу, поэтому журнал лежит в файле и переживает перезапуск jobs.
"""

from __future__ import annotations

import json
import time

import pytest
import requests

from qa.config import QaError
from qa.http import QaHttpClient
from qa.rate_limit import (
    CODE_COOLDOWN,
    CODE_TOO_MANY_REQUESTS,
    MAX_WAIT_ENV,
    MIN_INTERVAL_ENV,
    STARTS_PER_HOUR_DEFAULT,
    STARTS_PER_HOUR_ENV,
    RateLimited,
    book_slot,
    is_ip_throttle,
    is_registration_start,
    max_wait_seconds,
    min_interval_seconds,
    next_slot,
    read_ledger,
    starts_per_hour,
    throttle_wait,
    wait_before_registration_start,
    write_ledger,
)

pytestmark = pytest.mark.unit

#: Момент «сейчас», кратный часу: часовые окна в тестах считаются ровно.
NOW = 1_764_000_000.0


def _hour_starts(count: int, gap: float = 60.0) -> list[float]:
    """Брони текущего часа: ``count`` стартов с интервалом ``gap``."""
    return [NOW + index * gap for index in range(count)]


def _response(status: int, code: str = "", headers: dict[str, str] | None = None) -> requests.Response:
    """Ответ стенда с кодом в теле — как у реального ``429``."""
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps({"code": code} if code else {}).encode("utf-8")
    response.headers.update(headers or {})
    return response


class _FakeSession:
    """Подменяет сетевой слой клиента и считает ушедшие запросы."""

    def __init__(self, responses: list[requests.Response]) -> None:
        self.responses = responses
        self.urls: list[str] = []

    def request(self, method: str, url: str, **_kwargs) -> requests.Response:
        self.urls.append(url)
        return self.responses[min(len(self.urls) - 1, len(self.responses) - 1)]


class _Recorder:
    """Записывает паузы вместо сна."""

    def __init__(self) -> None:
        self.pauses: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.pauses.append(seconds)

    def pacer(self) -> float:
        self.pauses.append(-1.0)
        return 0.0


@pytest.fixture()
def ledger(tmp_path, monkeypatch):
    """Журнал в временном каталоге теста и предсказуемые настройки окна."""
    path = tmp_path / "rate.json"
    monkeypatch.setenv("QA_RATE_LEDGER", str(path))
    monkeypatch.setenv(MIN_INTERVAL_ENV, "120")
    monkeypatch.setenv(STARTS_PER_HOUR_ENV, "3")
    monkeypatch.setenv(MAX_WAIT_ENV, "900")
    return path


def test_start_route_recognized_with_and_without_prefix():
    """Троттлер знает путь `start` и с префиксом прокси, и без него."""
    assert is_registration_start("/store/registration/start")
    assert is_registration_start("/api/medusa/store/registration/start/")
    assert not is_registration_start("/store/registration/verify")
    assert not is_registration_start("/store/auth/customer/emailpass")


def test_first_start_in_empty_window_does_not_wait(ledger):
    """Пустой журнал: старт уходит сразу, пауза нулевая."""
    recorder = _Recorder()
    assert wait_before_registration_start(ledger, sleep=recorder.sleep) == 0.0
    assert recorder.pauses == []


def test_start_reserves_slot_in_ledger_before_request(ledger):
    """Бронь уходит в журнал до запроса, а не после ответа."""
    wait_before_registration_start(ledger, sleep=lambda _s: None)
    assert len(read_ledger(ledger)["starts"]) == 1


def test_start_waits_for_interval_after_previous_start(ledger, monkeypatch):
    """Старт раньше интервала: пауза досчитывается до конца интервала."""
    monkeypatch.setattr(time, "time", lambda: NOW + 600.0)
    write_ledger({"hour": "", "starts": [NOW + 570.0]}, ledger)
    recorder = _Recorder()
    waiting = wait_before_registration_start(ledger, sleep=recorder.sleep)
    assert waiting == pytest.approx(90.0)
    assert recorder.pauses == [pytest.approx(90.0)]


def test_full_hour_pushes_start_into_next_window(ledger):
    """Бюджет окна исчерпан: следующий старт забронирован в следующем часе."""
    window = {"hour": "", "starts": _hour_starts(3)}
    slot = next_slot(window, NOW)
    assert slot >= (int(NOW // 3600) + 1) * 3600


def test_queue_longer_than_max_wait_fails_fast(ledger, monkeypatch):
    """Очередь длиннее `QA_REG_START_MAX_WAIT` — ошибка, а не вечный сон."""
    monkeypatch.setattr(time, "time", lambda: NOW)
    write_ledger({"hour": "", "starts": _hour_starts(3)}, ledger)
    with pytest.raises(RateLimited) as err:
        wait_before_registration_start(ledger, sleep=lambda _s: None)
    message = str(err.value)
    assert STARTS_PER_HOUR_ENV in message
    assert str(ledger) in message


def test_refusal_does_not_burn_slot_in_hour(ledger, monkeypatch):
    """Отказ ждать не тратит бронь: окно остаётся ровно тем, что было."""
    monkeypatch.setattr(time, "time", lambda: NOW)
    booked = _hour_starts(3)
    write_ledger({"hour": "", "starts": booked}, ledger)
    with pytest.raises(RateLimited):
        wait_before_registration_start(ledger, sleep=lambda _s: None)
    assert read_ledger(ledger)["starts"] == booked


def test_broken_ledger_starts_window_from_scratch(ledger):
    """Битый журнал не роняет прогон: окно считается пустым."""
    ledger.write_text("{ не json", encoding="utf-8")
    recorder = _Recorder()
    assert wait_before_registration_start(ledger, sleep=recorder.sleep) == 0.0
    assert len(read_ledger(ledger)["starts"]) == 1


def test_booking_keeps_only_current_hour(ledger):
    """Журнал хранит текущее окно: старые часы вычищаются при брони."""
    previous = NOW - 3600.0
    window = {"hour": "", "starts": [previous, NOW + 300.0]}
    booked = book_slot(window, NOW + 600.0)
    assert booked["starts"] == [NOW + 300.0, NOW + 600.0]
    assert booked["hour"] == time.strftime("%Y-%m-%dT%H", time.gmtime(NOW))


def test_defaults_respect_the_staging_budget():
    """Дефолты укладываются в лимиты стенда: 100 с, 10/час, ожидание до 15 мин."""
    monkeypatch = pytest.MonkeyPatch()
    for name in (MIN_INTERVAL_ENV, STARTS_PER_HOUR_ENV, MAX_WAIT_ENV):
        monkeypatch.delenv(name, raising=False)
    assert min_interval_seconds() == 100.0
    assert starts_per_hour() == 10
    assert max_wait_seconds() == 900.0
    monkeypatch.undo()


def test_hourly_budget_stays_under_the_stand_window():
    """Квота на час не доходит до окна стенда `registration-send-ip` (30/час)."""
    assert STARTS_PER_HOUR_DEFAULT <= 30
    # Окно общее на весь стенд, поэтому квота берётся с запасом вниз: часть часа
    # тратят соседние прогоны и ручные проверки с того же IP соединения.
    assert STARTS_PER_HOUR_DEFAULT * 2 <= 30
    # Но её хватает на полный прогон: qa-e2e делает 8 стартов.
    assert STARTS_PER_HOUR_DEFAULT >= 8


def test_knobs_are_read_from_environment(monkeypatch):
    """Настройки лимита читаются из переменных окружения."""
    monkeypatch.setenv(MIN_INTERVAL_ENV, "45")
    monkeypatch.setenv(STARTS_PER_HOUR_ENV, "10")
    monkeypatch.setenv(MAX_WAIT_ENV, "600")
    assert min_interval_seconds() == 45.0
    assert starts_per_hour() == 10
    assert max_wait_seconds() == 600.0


def test_garbage_knob_fails_with_variable_name(monkeypatch):
    """Мусор в настройке — ошибка с именем переменной, а не тихий дефолт."""
    monkeypatch.setenv(MIN_INTERVAL_ENV, "минуты")
    with pytest.raises(QaError) as err:
        min_interval_seconds()
    assert MIN_INTERVAL_ENV in str(err.value)
    monkeypatch.setenv(STARTS_PER_HOUR_ENV, "0")
    with pytest.raises(QaError):
        starts_per_hour()


def test_ip_throttle_recognized_by_body_code():
    """429 по IP-лимиту определяется по коду в теле ответа."""
    throttled = _response(429, CODE_TOO_MANY_REQUESTS)
    assert is_ip_throttle(throttled)
    assert not is_ip_throttle(_response(429, CODE_COOLDOWN))
    assert not is_ip_throttle(_response(200))
    assert not is_ip_throttle(_response(500))


def test_throttle_wait_uses_retry_after_or_grows_by_itself():
    """Пауза повтора: есть `Retry-After` — берём его, нет — растим сами."""
    assert throttle_wait(_response(429, CODE_TOO_MANY_REQUESTS, {"Retry-After": "15"}), 1) == 15.0
    plain = _response(429, CODE_TOO_MANY_REQUESTS)
    assert throttle_wait(plain, 1) < throttle_wait(plain, 2)


def test_client_paces_only_start_requests():
    """Клиент встает в очередь только на `start`, `verify` идёт без паузы."""
    recorder = _Recorder()
    client = QaHttpClient("https://test-api.tamir.rs", pacer=recorder.pacer)
    client.session = _FakeSession([_response(200)])
    client.post("/store/registration/start", json={"email": "qa@example.com"})
    client.post("/store/registration/verify", json={"challenge_id": "x"})
    assert recorder.pauses == [-1.0]


def test_client_retries_start_after_ip_throttle():
    """После 429 по IP клиент ждёт и повторяет старт, а не красит кейс."""
    recorder = _Recorder()
    client = QaHttpClient("https://test-api.tamir.rs", pacer=recorder.pacer, sleep=recorder.sleep)
    client.session = _FakeSession(
        [_response(429, CODE_TOO_MANY_REQUESTS), _response(200, "ok")]
    )
    response = client.post("/store/registration/start", json={"email": "qa@example.com"})
    assert response.status_code == 200
    assert len(client.session.urls) == 2
    assert recorder.pauses[:2] == [-1.0, pytest.approx(60.0)]


def test_client_gives_up_after_third_ip_throttle():
    """Третий 429 по IP отдаётся как есть: стенд правда лежит."""
    recorder = _Recorder()
    client = QaHttpClient("https://test-api.tamir.rs", pacer=recorder.pacer, sleep=recorder.sleep)
    client.session = _FakeSession([_response(429, CODE_TOO_MANY_REQUESTS)])
    response = client.post("/store/registration/start", json={"email": "qa@example.com"})
    assert response.status_code == 429
    assert len(client.session.urls) == 3


def test_client_passes_cooldown_through_without_retry():
    """429 CODE_COOLDOWN возвращается тесту без повторов: это поведение продукта."""
    recorder = _Recorder()
    client = QaHttpClient("https://test-api.tamir.rs", pacer=recorder.pacer, sleep=recorder.sleep)
    client.session = _FakeSession([_response(429, CODE_COOLDOWN)])
    response = client.post("/store/registration/start", json={"email": "qa@example.com"})
    assert response.status_code == 429
    assert client.json_of(response)["code"] == CODE_COOLDOWN
    assert len(client.session.urls) == 1


def test_pace_can_be_switched_off_for_cooldown_check():
    """`pace=False` отключает и очередь, и повтор: кулдаун виден сырым."""
    recorder = _Recorder()
    client = QaHttpClient("https://test-api.tamir.rs", pacer=recorder.pacer, sleep=recorder.sleep)
    client.session = _FakeSession([_response(429, CODE_COOLDOWN), _response(200)])
    response = client.post("/store/registration/start", json={"email": "qa@example.com"}, pace=False)
    assert response.status_code == 429
    assert recorder.pauses == []
    assert len(client.session.urls) == 1
