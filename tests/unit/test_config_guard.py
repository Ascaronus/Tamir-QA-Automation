"""Юнит-проверки guard'а по хостам (без сети).

Здесь проверяется единственное правило M1: запросы только на стенд
(`test.tamir.rs`, `test-api.tamir.rs`, `192.168.1.143`), прод Tamir — запрещён.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import requests

from qa.config import (
    QaConfig,
    is_allowed_target,
    load_config,
    require_allowed_target,
    site_origin_for,
)
from qa.http import GUARD_COOKIE, STAGING_API, QaHttpClient, StagingApiAdapter, staging_guard_cookie

pytestmark = pytest.mark.unit

ALLOWED_URLS = [
    "https://test.tamir.rs/rs",
    "https://test-api.tamir.rs/store/products",
    "http://192.168.1.143:8025/api/messages",
    # Сервисы самого QA-стека на staging: Kiwi TCMS (JSON-RPC в M2) и отчёты.
    "https://tcms.tamir.rs/xml-rpc/",
    "https://qa.tamir.rs/latest/",
]

PRODUCTION_URLS = [
    "https://tamir.rs/",
    "https://www.tamir.rs/",
    "https://api.tamir.rs/",
    "https://tamir.rs/admin",
]

FOREIGN_URLS = [
    "https://example.com/",
]

# Хосты внутри домена Tamir, но не staging: это не «просто чужой хост», а
# прод-подобное направление, поэтому ожидаем RuntimeError, а не False.
LOOKALIKE_URLS = [
    "https://evil-test.tamir.rs/",
    "https://shop.tamir.rs/",
]


@pytest.mark.parametrize("url", ALLOWED_URLS)
def test_allowed_targets(url: str) -> None:
    """Адреса стенда и QA-стека проходят проверку целей как разрешённые."""
    assert is_allowed_target(url) is True


@pytest.mark.parametrize("url", PRODUCTION_URLS)
def test_production_targets_are_forbidden(url: str) -> None:
    """Прод-адреса Tamir никогда не должны попадать в список разрешённых целей."""
    with pytest.raises(RuntimeError) as error:
        is_allowed_target(url)
    assert "production" in str(error.value)


@pytest.mark.parametrize("url", FOREIGN_URLS)
def test_foreign_targets_are_denied(url: str) -> None:
    """Адрес чужого домена не проходит проверку цели и отклоняется без ошибки."""
    assert is_allowed_target(url) is False


@pytest.mark.parametrize("url", LOOKALIKE_URLS)
def test_non_staging_tamir_hosts_are_forbidden(url: str) -> None:
    """Поддомены Tamir, не являющиеся стендом, запрещены так же строго, как прод."""
    with pytest.raises(RuntimeError):
        is_allowed_target(url)


def test_require_allowed_target_passes_staging() -> None:
    """Проверка разрешённой цели пропускает стендовый адрес без изменений."""
    assert require_allowed_target("https://test.tamir.rs/") == "https://test.tamir.rs/"


def test_require_allowed_target_rejects_foreign_host() -> None:
    """Требование разрешённой цели не пропускает чужой хост — сразу ошибка."""
    with pytest.raises(RuntimeError):
        require_allowed_target("https://example.com/")


def test_http_client_refuses_production_base_url() -> None:
    """HTTP-клиент нельзя создать с боевым базовым адресом Tamir."""
    with pytest.raises(RuntimeError):
        QaHttpClient("https://tamir.rs")


def test_http_client_refuses_production_path_after_construction() -> None:
    """Защита действует и после создания клиента: запрос на прод-путь отсекается."""
    client = QaHttpClient("https://test-api.tamir.rs")
    with pytest.raises(RuntimeError):
        client.get("https://tamir.rs/admin")


def test_http_client_guard_rejects_redirect_to_production() -> None:
    """Даже если стенд ответит редиректом на проду, запрос должен быть помечен как запрещённый."""
    client = QaHttpClient("https://test-api.tamir.rs")
    redirected = requests.Response()
    redirected.url = "https://tamir.rs/admin"
    with pytest.raises(RuntimeError):
        client._guard_redirect(redirected)


# --- Публичный origin для SEO-атрибутов (M2) ---------------------------------
# Запросы идут на стенд, а canonical/hreflang продукт ставит на публичный
# домен, поэтому ожидания берутся из таблицы, а не из хоста запроса.

SITE_ORIGIN_CASES = [
    ("https://test.tamir.rs", "https://tamir.rs"),
    # Для хостов вне таблицы (локальный прогон) ожидания нет — сравнение идёт
    # с самим адресом, поэтому None.
    ("http://localhost:3000", None),
    ("https://qa.tamir.rs", None),
    ("не url", None),
]


@pytest.mark.parametrize(("web_url", "expected"), SITE_ORIGIN_CASES)
def test_site_origin_lookup(web_url: str, expected: str | None) -> None:
    """Публичный origin ищется по таблице: у стенда — боевой домен, у остальных — нет."""
    assert site_origin_for(web_url) == expected


def test_config_site_origin_for_staging_is_public_domain() -> None:
    """Для стенда конфигурация ждёт публичный домен, а не стендовый хост."""
    config = QaConfig(env="staging", web_url="https://test.tamir.rs", api_url="https://test-api.tamir.rs")
    assert config.site_origin == "https://tamir.rs"


def test_config_site_origin_falls_back_to_own_origin() -> None:
    """Если адреса нет в таблице, публичным origin становится его собственный адрес."""
    config = QaConfig(env="dev", web_url="http://localhost:3000", api_url="http://localhost:9000")
    assert config.site_origin == "http://localhost:3000"


def test_config_expects_noindex_on_staging() -> None:
    """Стенд закрыт от индексации — конфигурация ждёт именно этого."""
    config = QaConfig(env="staging", web_url="https://test.tamir.rs", api_url="https://test-api.tamir.rs")
    assert config.expects_noindex is True


# --- Пустые переменные окружения (CI) ---------------------------------------
# Запись `WEB_URL: ${{ vars.WEB_URL }}` в workflow при незаполненной переменной
# репозитория выставляет пустую строку. `os.getenv(name, default)` вернул бы её# как значение, и прогон ушёл бы на пустой адрес (так и случилось в первом
# e2e-прогоне), поэтому пустое значение читается как «переменной нет».

EMPTY_ENV_CASES = ["", "   ", "\t"]


@pytest.mark.parametrize("value", EMPTY_ENV_CASES)
def test_blank_url_env_falls_back_to_staging_default(monkeypatch, value: str) -> None:
    """Пустые переменные адресов в CI читаются как «переменной нет»: дефолт — стендовые адреса."""
    for name in ("WEB_URL", "API_URL", "TCMS_URL", "REPORTS_URL"):
        monkeypatch.setenv(name, value)
    config = load_config()
    assert config.web_url == "https://test.tamir.rs"
    assert config.api_url == "https://test-api.tamir.rs"
    assert config.tcms_url == "https://tcms.tamir.rs"
    assert config.reports_url == "https://qa.tamir.rs"


def test_blank_env_name_falls_back_to_staging(monkeypatch) -> None:
    """Пустые имена окружения тоже откатываются к стендовым значениям."""
    for name in ("QA_ENV", "QA_BUILD_NAME"):
        monkeypatch.setenv(name, "  ")
    config = load_config()
    assert config.env == "staging"
    assert config.build_name == "staging"


def test_filled_env_wins_and_trailing_slash_is_trimmed(monkeypatch) -> None:
    """Заполненные переменные важнее дефолтов, а пробелы и слэш на конце срезаются."""
    monkeypatch.setenv("WEB_URL", " https://test.tamir.rs/ ")
    monkeypatch.setenv("API_URL", "https://test-api.tamir.rs/")
    config = load_config()
    assert config.web_url == "https://test.tamir.rs"
    assert config.api_url == "https://test-api.tamir.rs"


def test_production_url_in_env_is_still_refused(monkeypatch) -> None:
    """Защита от проду важнее дефолтов: даже заполненная переменная не пройдёт."""
    monkeypatch.setenv("WEB_URL", "https://tamir.rs")
    with pytest.raises(RuntimeError):
        load_config()


def test_login_uses_staging_and_keeps_the_medusa_session_separate(monkeypatch):
    """Пароль вводится на точном origin стенда, cookie приходит от штатной формы."""
    monkeypatch.setenv("QA_STAGING_GUARD_PASSWORD", "fixture-only")

    def check(session, url, **options):
        assert url == STAGING_API + "/guard/check" and options["allow_redirects"] is False
        return SimpleNamespace(status_code=200, json=lambda: {"enabled": True, "allowed": False})

    def login(session, url, **options):
        assert url == STAGING_API + "/guard/login" and options["allow_redirects"] is False
        assert options["json"] == {"password": "fixture-only"}
        return SimpleNamespace(status_code=200, cookies={GUARD_COOKIE: "fixture-cookie"})

    monkeypatch.setattr(requests.Session, "get", check)
    monkeypatch.setattr(requests.Session, "post", login)
    assert staging_guard_cookie.__wrapped__() == "fixture-cookie"


def test_gate_requires_a_secret_only_if_access_is_denied(monkeypatch):
    """Отсутствующий пароль останавливает прогон только при активном барьере."""
    monkeypatch.delenv("QA_STAGING_GUARD_PASSWORD", raising=False)
    monkeypatch.setenv("QA_CHECK_STAGING_GUARD", "1")
    check = SimpleNamespace(status_code=404, json=lambda: {"enabled": True, "allowed": False})
    monkeypatch.setattr(requests.Session, "get", lambda *a, **kw: check)
    assert staging_guard_cookie.__wrapped__() is None
    check.status_code = 200
    with pytest.raises(RuntimeError, match="QA_STAGING_GUARD_PASSWORD"):
        staging_guard_cookie.__wrapped__()


@pytest.mark.parametrize("url,expected", [
    (STAGING_API + "/store/regions", "session=abc; tamir_guard=fixture-cookie"),
    ("https://test.tamir.rs/", "session=abc"),
    ("https://api.tamir.rs/", "session=abc"),
    ("http://test-api.tamir.rs/", "session=abc"),
])
def test_guard_cookie_only_goes_to_staging_api(monkeypatch, url, expected):
    """Cookie барьера прикладывается только к HTTPS API стенда."""
    monkeypatch.setattr("qa.http.staging_guard_cookie", lambda: "fixture-cookie")
    req = requests.Request("GET", url, headers={"Cookie": "session=abc"}).prepare()
    StagingApiAdapter().add_headers(req)
    assert req.headers["Cookie"] == expected
