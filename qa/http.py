"""Тонкая обёртка над `requests.Session` для QA-запросов.

Никакой бизнес-логики: базовый URL, таймаут, проверка цели запроса и
опциональная подстановка publishable-ключа из переменной окружения.

Единственное исключение из «никакой логики» — троттлер роута регистрации
(см. `qa/rate_limit.py`): у `POST /store/registration/start` на стенде лимиты
на адрес и общее часовое окно на IP соединения; запросы, которые в них
упираются, делают прогон красным без всякой связи с продуктом. Клиент —
единственное место, где бывают все эти запросы (в том числе Playwright-
релей в `tests/e2e/test_registration_ui.py`),
поэтому пауза перед стартом и повторы после `429` `TOO_MANY_REQUESTS` живут здесь.
"""

from __future__ import annotations

import os
import time
from functools import lru_cache
from urllib.parse import urlsplit
from typing import Any, Callable

import requests

from qa.config import require_allowed_target
from qa.rate_limit import (
    THROTTLE_ATTEMPTS,
    is_ip_throttle,
    is_registration_start,
    throttle_wait,
    wait_before_registration_start,
)

# Имя переменной окружения и заголовок Medusa. Значение нигде не логируется
# и не имеет значения по умолчанию: без переменной запрос уходит без заголовка
# (это нужно для негативной проверки контракта).
PUBLISHABLE_KEY_ENV = "MEDUSA_PUBLISHABLE_API_KEY"
PUBLISHABLE_KEY_HEADER = "x-publishable-api-key"

DEFAULT_TIMEOUT = 15.0

#: Поле запроса и переменная окружения QA-обхода Turnstile.  Стенд включает
#: Turnstile на трёх формах (регистрация, сброс пароля, отзыв), а автоматизация
#: не может пройти виджет, поэтому бэкенд принимаем короткую опцию: если в теле
#: есть ``_qa_captcha_bypass`` с токеном из ``QA_CAPTCHA_BYPASS_TOKEN``, капча не
#: требуется.  Бэкенд применяет это только для хостов из белого списка стенда и
#: никогда для боевого домена, поэтому здесь просто одно поле в теле.
CAPTCHA_BYPASS_ENV = "QA_CAPTCHA_BYPASS_TOKEN"
CAPTCHA_BYPASS_FIELD = "_qa_captcha_bypass"

# Cloudflare на staging отдаёт 403 (code 1010) запросам с «библиотечным»
# User-Agent, поэтому клиент ходит под обычным браузерным UA.
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"
)


STAGING_API = "https://test-api.tamir.rs"
GUARD_COOKIE = "tamir_guard"


def is_staging_api(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc.lower() == "test-api.tamir.rs"


@lru_cache(maxsize=1)
def staging_guard_cookie() -> str | None:
    """Use the staging gate's login form once per test process."""
    password = os.getenv("QA_STAGING_GUARD_PASSWORD")
    if not password and os.getenv("QA_CHECK_STAGING_GUARD") != "1":
        return None
    with requests.Session() as gate:
        gate.headers.update({"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"})
        check = gate.get(f"{STAGING_API}/guard/check", allow_redirects=False, timeout=DEFAULT_TIMEOUT)
        # Medusa handles this URL as an absent route when this runner already has access.
        if check.status_code == 404:
            return None
        if check.status_code != 200 or check.json().get("allowed") is not False:
            raise RuntimeError(f"Unexpected response from staging /guard/check (HTTP {check.status_code})")
        if not password:
            raise RuntimeError("Staging requires the QA_STAGING_GUARD_PASSWORD Actions secret")
        response = gate.post(f"{STAGING_API}/guard/login", json={"password": password},
                             allow_redirects=False, timeout=DEFAULT_TIMEOUT)
        cookie = response.cookies.get(GUARD_COOKIE)
        if response.status_code != 200 or not cookie:
            raise RuntimeError(f"Staging guard login failed (HTTP {response.status_code}); check QA_STAGING_GUARD_PASSWORD")
        return cookie


class StagingApiAdapter(requests.adapters.HTTPAdapter):
    def add_headers(self, request, **kwargs):
        super().add_headers(request, **kwargs)
        if is_staging_api(request.url):
            cookie = staging_guard_cookie()
            if cookie:
                existing = request.headers.get("Cookie")
                value = f"{GUARD_COOKIE}={cookie}"
                request.headers["Cookie"] = f"{existing}; {value}" if existing else value


def captcha_bypass_token() -> str:
    """Токен обхода капчи или пустая строка, если переменная не задана."""
    return (os.getenv(CAPTCHA_BYPASS_ENV) or "").strip()


def with_captcha_bypass(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Добавляет в тело запроса поле обхода Turnstile.

    Возвращает новый словарь; исходный не трогается.  Если токен не настроен,
    поле не добавляется: тесту честнее упасть на ``CAPTCHA_REQUIRED``, чем
    незаметно проверить не то, что задумано.
    """
    body = dict(payload or {})
    token = captcha_bypass_token()
    if token:
        body[CAPTCHA_BYPASS_FIELD] = token
    return body


class QaHttpClient:
    """HTTP-клиент с guard'ом по хостам и опциональным заголовком Medusa."""

    def __init__(
        self,
        base_url: str,
        timeout: float = DEFAULT_TIMEOUT,
        pacer: Callable[..., float] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        # Проверка цели выполняется и здесь, и перед каждым запросом.
        require_allowed_target(base_url)
        self.base_url: str = base_url.rstrip("/")
        self.timeout: float = timeout
        self.session: requests.Session = requests.Session()
        self.session.mount(STAGING_API + "/", StagingApiAdapter())
        self.session.verify = True
        self.session.headers.update({"User-Agent": DEFAULT_USER_AGENT})
        # Ретраев по умолчанию нет (transport adapter не меняем): smoke-проверки
        # должны падать честно, а не «самоизлечиваться».
        # Пауза перед стартом регистрации — единственное исключение, и оно
        # внятно выделено в pacer/sleep: офлайн-тесты подменяют их наблюдателем,
        # а проверка кулдауна отключает вовсе через pace=False.
        self.pacer: Callable[..., float] = pacer or wait_before_registration_start
        self.sleep: Callable[[float], None] = sleep

    def build_url(self, path: str) -> str:
        """Склеивает base_url и path (path может быть с ведущим слэшем)."""
        if path.startswith("http://") or path.startswith("https://"):
            return path
        return f"{self.base_url}/{path.lstrip('/')}"

    def _publishable_headers(self) -> dict[str, str]:
        value = os.getenv(PUBLISHABLE_KEY_ENV)
        if value is None or not value.strip():
            return {}
        return {PUBLISHABLE_KEY_HEADER: value.strip()}

    def _guard_redirect(self, response: requests.Response, *_args: Any, **_kwargs: Any) -> requests.Response:
        """Проверяет итоговый адрес после редиректов: стенд не должен «увести» на проду."""
        require_allowed_target(response.url)
        return response

    def request(
        self,
        method: str,
        path: str,
        *,
        publishable_key: bool = True,
        pace: bool = True,
        **kwargs: Any,
    ) -> requests.Response:
        """Один запрос витрины/админки с guard-ом цели.

        `publishable_key=False` — негативная ветка контракта (запрос без ключа).
        `pace=False` — выключить и очередь троттлера, и повтор после 429 по IP:
        так проверка кулдауна видит сырой ответ стенда, а не вычитается троттлером.
        """
        url = self.build_url(path)
        # Guard перед каждым запросом: случайный редирект/опечатка не уведёт на прод.
        require_allowed_target(url)

        headers = dict(kwargs.pop("headers", None) or {})
        if publishable_key:
            for name, value in self._publishable_headers().items():
                headers.setdefault(name, value)
        else:
            # Негативная ветка контракта: заголовка не должно быть, даже если
            # ключ задан в окружении (в CI он приходит как секрет).
            headers = {k: v for k, v in headers.items() if k.lower() != PUBLISHABLE_KEY_HEADER}

        kwargs.setdefault("timeout", self.timeout)
        hooks = dict(kwargs.pop("hooks", None) or {})
        on_response = hooks.get("response")
        if on_response is None:
            hooks["response"] = self._guard_redirect
        else:
            hooks["response"] = [on_response, self._guard_redirect]

        throttled = pace and is_registration_start(path)
        attempt = 0
        while True:
            attempt += 1
            if throttled:
                # Пауза берется из журнала на диске, поэтому она защищает и от
                # собственного перегруза, и от чужих прогонов на том же IP.
                self.pacer()
            response = self.session.request(method, url, headers=headers, hooks=hooks, **kwargs)
            if not throttled or not is_ip_throttle(response) or attempt >= THROTTLE_ATTEMPTS:
                return response
            # 429 по IP-лимиту значит, что бюджет окна потрачен не нами: ждем и
            # пробуем еще раз, иначе кейс красный без связи с продуктом. Кулдаун
            # на адрес (CODE_COOLDOWN) сюда не попадает — его тесты ждут намеренно.
            self.sleep(throttle_wait(response, attempt))

    def get(self, path: str, **kwargs: Any) -> requests.Response:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> requests.Response:
        return self.request("POST", path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> requests.Response:
        return self.request("DELETE", path, **kwargs)

    def json_of(self, response: requests.Response) -> Any:
        """Разбирает тело без падения: у Medusa ошибочные ответы не JSON."""
        try:
            return response.json()
        except ValueError:
            return {}

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "QaHttpClient":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
