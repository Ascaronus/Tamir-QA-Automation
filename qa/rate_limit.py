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

Второй лимит и есть причина красно-зелёных прогонов: один прогон делает 8 стартов
(регистрационные UI-кейсы плюс API- и интеграционные сценарии — всё в одном
джобе ``pytest -m "e2e or scenario"``), а несколько прогонов подряд (мержи в ``main``
один за другим, rerun, запуск с ноутбука) выжигают окно, и следующий прогон
получает ``429`` уже на первом старте. Поэтому перед каждым стартом ждём по
журналу в файле.

Окно — скользящий час от первого запроса, а не календарный час: ``rateLimit``
пишет ``created_at`` и чистит строку условием ``created_at + 3600 <= now``
(``backend/src/utils/review-http.ts:33-36``). Троттлер обязан считать так же.
Первая версия журнала делила историю по календарным часам (``_hour_key``) и на
границе часов обнуляла брони — это оставлено как исправление корректности, а не
как объяснение чужих падений: ``429`` по исчерпанному окну был в прогоне 114
(его увидел ретранслятор Playwright — так сказала диагностика PR #40), а
прогон 118 упал без единого ``429`` — там пауза очереди стояла внутри
обработчика ``page.route`` и ``wait_for_selector`` витрины истёк раньше, чем
``start`` ушёл на стенд (подробности — пункт 5 ``docs/REPORTING.md``).

Журнал — файл, а не переменная процесса: окно стенда общее для всех
процессов и прогонов с этого хоста (pytest, Playwright-релей, cron, rerun).
Файл лежит в системном временном каталоге, а не в ``.tmp`` репозитория:
``actions/checkout`` сносит untracked-файлы воркспейса в начале каждого jobs,
и журнал в ``.tmp`` терял бы историю между прогонами.

Журнал привязан к хосту, и это его граница: запуск с ноутбука и снятые руками
зонды пишут (или не пишут ничего) в свой temp-каталог и в журнале раннера
невидимы. Разойтись с ними может только цикл повтора после ``429`` в
``qa.http`` — троттлер не всесильный: он видит старты только своего хоста.

Бронь читается и пишется без межпроцессной блокировки: раннер с лейблом
``tamir-qa`` один и выполняет задачи последовательно (в прогоне 120 ``qa-e2e``
закончился в 14:42:50, ``qa-smoke`` выехал в 14:43:02), поэтому в CI на раннер
приходится один процесс pytest, а редкая гонка двух процессов стоит ровно один
повтор после ``429`` — его делает тот же цикл повтора в ``qa.http``. Если
появится второй раннер с тем же лейблом и два процесса поедят параллельно,
бронь придётся защищать файловым локом (``fcntl``/``msvcrt`` или ``O_EXCL``),
иначе один процесс перезапишет бронь другого.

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


#: Длина окна лимита стенда: ``created_at + 3600 <= now`` в ``review-http.ts``.
#: Скользящий час от первого запроса, а не календарный час.
WINDOW_SECONDS = 3600.0

#: Запас к границе окна: наш журнал живёт на часах раннера, счётчик стенда — на
#: его собственных. Час расхождения = преждевременный ``429``.
WINDOW_SLACK_SECONDS = 60.0

#: Полная длина окна, которую держит троттлер.
EFFECTIVE_WINDOW_SECONDS = WINDOW_SECONDS + WINDOW_SLACK_SECONDS


def _starts_of(window: dict[str, Any]) -> list[float]:
    """Брони журнала как отсортированный список моментов."""
    raw = window.get("starts") or []
    return sorted(float(s) for s in raw if isinstance(s, (int, float)))


def starts_in_window(window: dict[str, Any], now: float) -> list[float]:
    """Брони, которые стенд ещё считает: скользящий час, а не календарный."""
    horizon = now - EFFECTIVE_WINDOW_SECONDS
    return [s for s in _starts_of(window) if s > horizon]


def read_ledger(path: Path | None = None) -> dict[str, Any]:
    """Читает журнал стартов; битый или отсутствующий файл — пустое окно.

    Битый JSON не должен ронять прогон: журнал — вспомогательный файл, и
    честнее начать с чистого окна, чем уронить 147 кейсов. Поле ``hour`` из
    старых журналов просто игнорируется: окно больше не календарное.
    """
    target = path or ledger_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"starts": []}
    if not isinstance(raw, dict):
        return {"starts": []}
    starts = raw.get("starts")
    if not isinstance(starts, list):
        starts = []
    return {"starts": [float(s) for s in starts if isinstance(s, (int, float))]}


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
    """Момент, когда следующий ``start`` не нарушит ни интервал, ни бюджет окна.

    Считается по скользящему часу, как у стенда: в бюджет попадают все брони
    позднее ``now - (3600 + запас)``. Если окно забито, ждать нужно не до
    календарного часа, а до момента, когда «протухнет» ровно столько старых
    броней, чтобы освободилось место.
    """
    budget = starts_per_hour()
    in_window = starts_in_window(window, now)
    if len(in_window) < budget:
        slot = now
        if in_window:
            slot = max(now, in_window[-1] + min_interval_seconds())
        # Освободившееся место могло появиться раньше: сверяемся с краем окна.
        return slot
    must_expire = len(in_window) - budget + 1
    return max(now, in_window[must_expire - 1] + EFFECTIVE_WINDOW_SECONDS)


def book_slot(window: dict[str, Any], slot: float) -> dict[str, Any]:
    """Добавляет бронь в журнал и оставляет только её скользящее окно."""
    starts = _starts_of(window)
    starts.append(float(slot))
    horizon = float(slot) - EFFECTIVE_WINDOW_SECONDS
    return {"starts": [s for s in starts if s > horizon]}


#: Порядок «прочитал журнал — забронировал — записал» внутри одного процесса.
#: Межпроцессной блокировки здесь нет, её делает файл журнала (см. docstring
#: модуля): в CI раннер один и задачи идут последовательно.
_plan_lock = threading.Lock()


def wait_before_registration_start(path: Path | None = None, sleep: Callable[[float], None] = time.sleep) -> float:
    """Ждёт, пока ``start`` не выйдет за интервал и бюджет окна; вернул паузу.

    Бронь уходит в журнал до запроса: второй процесс (rerun, cron, локальный
    прогон) встанет в очередь за первым, а не полезет в то же окно.
    Отказ ждать бронь не тратит — запрос-то не ушел.

    Если очередь длиннее ``QA_REG_START_MAX_WAIT``, ждать бессмысленно: jobs
    всё равно упрётся в ``timeout-minutes``. Поэтому бросаем ``RateLimited`` с
    текстом, из которого видно окно, путь журнала и что подкрутить.
    """
    target = path or ledger_path()
    with _plan_lock:
        window = read_ledger(target)
        now = time.time()
        slot = next_slot(window, now)
        waiting = max(0.0, slot - now)
        limit = max_wait_seconds()
        if waiting > limit:
            in_window = starts_in_window(window, now)
            oldest = f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(in_window[0]))}" if in_window else "—"
            raise RateLimited(
                f"Старт регистрации: очередь {waiting:.0f} с, а ждать готовы не больше {limit:.0f} с. "
                f"Окно стенда registration-send-ip — 30 start-запросов на скользящий час от первого "
                f"запроса, бюджет QA — {starts_per_hour()}/час, в окне уже {len(in_window)} броней, "
                f"самая старая {oldest} (журнал {target}). "
                f"Окно освободится, когда у этой брони пройдёт {EFFECTIVE_WINDOW_SECONDS:.0f} с; "
                f"если команда поднимет лимит стенда — поднимите и {STARTS_PER_HOUR_ENV}."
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
