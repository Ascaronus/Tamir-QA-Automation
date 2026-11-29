"""Троттлер запросов, которые упираются в лимиты стенда.

Стенд ограничивает ``POST /store/registration/start`` дважды; значения видно в
коде собранной на стенде версии — ``backend/src/api/store/registration/start/route.ts``
и ``rateLimit`` в ``backend/src/utils/review-http.ts``:

* **на адрес** — ``rateLimit(req, "registration-send-email", 5, email)``, то есть
  5 стартов на адрес за час, плюс кулдаун в ``sendCode``: повторный ``start``
  раньше 60 с отвечает ``429`` с кодом ``CODE_COOLDOWN`` и полем ``retry_after``
  (60 секунд);
* **на IP соединения** — ``rateLimit(req, "registration-send-ip", 30)``: 30
  стартов на скользящий час. Ключ счётчика — HMAC от ``"<действие>:<req.ip>"`` в
  таблице ``tamir_review_rate``, окно считается от первого попадания, ответ —
  ``429`` ``TOO_MANY_REQUESTS`` **без** ``Retry-After``. ``trust proxy`` в Medusa
  выключен, nginx проксирует запросы с того же хоста, поэтому ``req.ip`` — адрес
  соединения с backend: ``X-Forwarded-For`` на ключ не влияет и окно одно на весь
  стенд, а не на IP отправителя.

Ранняя оценка «потолок ~11 стартов на IP в час» была замером остатка этого окна:
к моменту зонда соседний прогон уже потратил часть из 30 (в БД стенда за тот же
час видны счётчики до 18 и 15 попаданий).

Второй лимит и есть причина красно-зелёных прогонов: один прогон ``qa-e2e`` делает
8 стартов, а несколько прогонов подряд (мержи в ``main`` один за другим, rerun,
запуск с ноутбука) выжигают часовое окно, и следующий прогон получает ``429`` уже
на первом старте. Поэтому перед каждым стартом ждём по журналу в файле.

Журнал — файл, а не переменная процесса: часовое окно стенда общее для всех
процессов и прогонов с этого хоста (pytest, Playwright-релей, cron, rerun,
локальный запуск). Файл лежит в системном временном каталоге, а не в ``.tmp``
репозитория: ``actions/checkout`` сносит untracked-файлы воркспейса в начале
каждого jobs, и журнал в ``.tmp`` терял бы историю между прогонами.

Бронь читается и пишется без межпроцессной блокировки: на один раннер приходится
один процесс pytest, а редкая гонка двух процессов стоит ровно один повтор после
``429`` — его делает цикл повтора в ``qa.http``.

Файл журнала переживает и обратную ситуацию: если прогон упал на середине,
брони уже потраченного часа остаются видимыми следующему прогону, и он не
полезет в переполненное окно.

Пути настройки (переменные окружения, значения по умолчанию безопасны):
``QA_REG_START_MIN_INTERVAL`` — интервал между стартами; ``QA_REG_STARTS_PER_HOUR``
— бюджет стартов в час; ``QA_REG_START_MAX_WAIT`` — сколько готовы ждать;
``QA_RATE_LEDGER`` — путь журнала.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from qa.config import QaError

#: Роут витрины, у которого лимиты: сверяется по окончанию пути запроса.
REGISTRATION_START_PATH = "/store/registration/start"

#: Код тела ``429`` при кулдауне на адрес — его тесты ищут намеренно.
CODE_COOLDOWN = "CODE_COOLDOWN"

#: Код тела ``429`` при лимите на IP — вот его и не должно быть видно тестам.
CODE_TOO_MANY_REQUESTS = "TOO_MANY_REQUESTS"

#: Кулдаун на адрес: повторный ``start`` раньше отвечает 429 CODE_COOLDOWN.
EMAIL_COOLDOWN_SECONDS = 60.0

#: Минимальный интервал между ``start``-запросами с одного IP. 60 с не подходит —
#: это ровно кулдаун на адрес, и стенд отвечал ``CODE_COOLDOWN``. 100 с оставляет
#: запас: девять интервалов это 15 минут, что совпадает с бюджетом ожидания
#: очереди и оставляет запас под ``timeout-minutes`` джобы.
MIN_INTERVAL_ENV = "QA_REG_START_MIN_INTERVAL"
MIN_INTERVAL_DEFAULT = 100.0

#: Бюджет стартов в час. Окно стенда ``registration-send-ip`` — 30 стартов на
#: скользящий час, и оно общее на весь стенд (см. docstring модуля), поэтому
#: бюджет берётся с запасом вниз и покрывает один прогон ``qa-e2e`` (8 стартов):
#: второй прогон в том же часу обязан ждать, а не получать ``429``.
STARTS_PER_HOUR_ENV = "QA_REG_STARTS_PER_HOUR"
STARTS_PER_HOUR_DEFAULT = 10

#: Сколько готовы ждать своей очереди. Больше — ошибка с объяснением: часовое
#: окно не рассосётся внутри jobs, а ``qa-e2e`` живёт под ``timeout-minutes``.
MAX_WAIT_ENV = "QA_REG_START_MAX_WAIT"
MAX_WAIT_DEFAULT = 900.0

#: Переменная с путём журнала (нужна тестам и CI, если путь хотят другой).
LEDGER_ENV = "QA_RATE_LEDGER"

#: Файл журнала в временном каталоге хоста: один на все процессы машины.
LEDGER_FILENAME = "tamir-qa-rate-limit.json"

#: Пауза повтора при ``429`` без ``Retry-After`` (стенд его не отдаёт).
THROTTLE_BACKOFF_SECONDS: tuple[float, ...] = (60.0, 120.0)

#: Сколько раз отправляем ``start`` при ``429`` по IP (первый + два повтора).
THROTTLE_ATTEMPTS = 3

_HOURS_CHECKED = 6


class RateLimited(QaError):
    """Очередь на ``start`` длиннее ``QA_REG_START_MAX_WAIT``: ждём осмысленный отказ."""


def _env_number(name: str, default: float) -> float:
    """Число из переменной окружения; пустая строка — дефолт, мусор — ошибка.

    Диапазон проверяется здесь, а не через ``max(...)``, иначе опечатка в
    ``.env`` (``QA_REG_START_MIN_INTERVAL=минуты``) тихо превращается в дефолт,
    и по логу прогона непонятно, с какими настройками жил троттлер.
    """
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise QaError(f"{name} должна быть числом секунд, получено {raw!r}") from exc
    if not value > 0:
        raise QaError(f"{name} обязана быть больше нуля, получено {raw!r}")
    return value


def min_interval_seconds() -> float:
    """Интервал между ``start``-запросами с одного IP (секунды)."""
    return _env_number(MIN_INTERVAL_ENV, MIN_INTERVAL_DEFAULT)


def starts_per_hour() -> int:
    """Бюджет ``start``-запросов на IP в одном часовом окне."""
    return int(_env_number(STARTS_PER_HOUR_ENV, STARTS_PER_HOUR_DEFAULT))


def max_wait_seconds() -> float:
    """Самая длинная ожидание очереди, которую ещё имеет смысл ждать."""
    return _env_number(MAX_WAIT_ENV, MAX_WAIT_DEFAULT)


def is_registration_start(path: str) -> bool:
    """True, если путь запроса — роут старта регистрации (у него лимиты).

    сверяется окончание пути, а не вся строка: витрина отвечает и на
    ``/api/medusa/store/registration/start``, и на ``/store/registration/start``.
    """
    return path.rstrip("/").endswith(REGISTRATION_START_PATH)


def ledger_path() -> Path:
    """Путь журнала стартов: ``QA_RATE_LEDGER`` или файл в temp-каталоге хоста."""
    raw = (os.getenv(LEDGER_ENV) or "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path(tempfile.gettempdir()) / LEDGER_FILENAME


def _hour_key(moment: float) -> str:
    """Ключ часового окна по UTC: ``2026-11-29T18``."""
    return time.strftime("%Y-%m-%dT%H", time.gmtime(moment))


def read_ledger(path: Path | None = None) -> dict[str, Any]:
    """Читает журнал стартов; битый или отсутствующий файл — пустое окно.

    Битый JSON не должен ронять прогон: журнал — вспомогательный файл, и
    честнее начать с чистого окна, чем уронить 147 кейсов.
    """
    target = path or ledger_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"hour": "", "starts": []}
    if not isinstance(raw, dict):
        return {"hour": "", "starts": []}
    starts = raw.get("starts")
    if not isinstance(starts, list):
        starts = []
    return {"hour": str(raw.get("hour") or ""), "starts": [float(s) for s in starts if isinstance(s, (int, float))]}


def write_ledger(window: dict[str, Any], path: Path | None = None) -> None:
    """Пишет журнал атомарно: второй процесс не должен увидеть полфайла."""
    target = path or ledger_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(window)
    payload["updated"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, target)


def next_slot(window: dict[str, Any], now: float) -> float:
    """Момент, когда следующий ``start`` не нарушит ни интервал, ни бюджет окна."""
    starts = list(window.get("starts") or [])
    slot = now
    for _ in range(_HOURS_CHECKED):
        in_window = [s for s in starts if _hour_key(s) == _hour_key(slot)]
        if in_window:
            slot = max(slot, max(in_window) + min_interval_seconds())
        if len(in_window) < starts_per_hour():
            return slot
        # Окно уже забито бронями — перескакиваем на следующий час.
        slot = (int(slot // 3600) + 1) * 3600
    return slot


def book_slot(window: dict[str, Any], slot: float) -> dict[str, Any]:
    """Добавляет бронь в журнал и оставляет только её часовое окно."""
    starts = list(window.get("starts") or [])
    starts.append(slot)
    hour = _hour_key(slot)
    return {"hour": hour, "starts": [s for s in starts if _hour_key(s) == hour]}


#: Кросс-процессная очередь строится на файле; поток в одном процессе один.
_plan_lock = threading.Lock()


def wait_before_registration_start(path: Path | None = None, sleep: Callable[[float], None] = time.sleep) -> float:
    """Ждёт, пока ``start`` не выйдет за интервал и бюджет окна; вернул паузу.

    Бронь уходит в журнал до запроса: второй процесс (rerun, cron, локальный
    прогон) встанет в очередь за первым, а не полезет в то же часовое окно.
    Отказ ждать бронь не тратит — запрос-то не ушел.

    Если очередь длиннее ``QA_REG_START_MAX_WAIT``, ждать бессмысленно: jobs
    всё равно упрётся в ``timeout-minutes``. Поэтому бросаем ``RateLimited`` с
    текстом, из которого видно окно, путь журнала и что подкрутить.
    """
    target = path or ledger_path()
    with _plan_lock:
        window = read_ledger(target)
        slot = next_slot(window, time.time())
        waiting = max(0.0, slot - time.time())
        limit = max_wait_seconds()
        if waiting > limit:
            raise RateLimited(
                f"Старт регистрации: очередь {waiting:.0f} с, а ждать готовы не больше {limit:.0f} с. "
                f"Окно стенда registration-send-ip — 30 start-запросов на скользящий час, бюджет QA — "
                f"{starts_per_hour()}/час, в текущем окне уже {len(window.get('starts') or [])} "
                f"(окно {window.get('hour') or _hour_key(slot)}, журнал {target}). "
                f"Прогон дойдёт до старта, когда окно освободится; если лимит стенда "
                f"поднял команду — поднимите и {STARTS_PER_HOUR_ENV}."
            )
        write_ledger(book_slot(window, slot), target)
    if waiting > 0:
        sleep(waiting)
    return waiting


def throttle_wait(response: Any, attempt: int) -> float:
    """Пауза перед повтором ``start`` после ``429`` по IP.

    ``Retry-After`` стенд при ``TOO_MANY_REQUESTS`` не отдаёт (проверено зондом),
    поэтому считаем свою паузу и растим её: окно IP-бана длиннее минуты.
    """
    header = ""
    try:
        header = str(response.headers.get("Retry-After") or "")
    except AttributeError:
        pass
    if header.strip().isdigit():
        return float(header.strip())
    index = min(max(attempt - 1, 0), len(THROTTLE_BACKOFF_SECONDS) - 1)
    return THROTTLE_BACKOFF_SECONDS[index]


def is_ip_throttle(response: Any) -> bool:
    """True для ``429`` по IP-лимиту; ``CODE_COOLDOWN`` — не он.

    Кулдаун на адрес — продуктовое поведение, которое тесты проверяют намеренно
    (``test_registration_end_to_end``). Различать их по коду тела обязательно:
    ``Retry-After`` стенд не отдаёт, а по одному статусу коды неразличимы.
    """
    if getattr(response, "status_code", 0) != 429:
        return False
    body: Any = None
    try:
        body = response.json()
    except (ValueError, AttributeError):
        body = None
    if not isinstance(body, dict):
        return False
    return str(body.get("code") or "") == CODE_TOO_MANY_REQUESTS
