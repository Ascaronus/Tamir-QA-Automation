"""E2E-18. Cookie-баннер нового посетителя: без согласия он виден, а кнопки ставят tamir_consent_v1."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

import allure
import pytest

from qa.ui import (
    CONSENT_COOKIE_NAME,
    COOKIE_ACCEPT_BUTTON,
    COOKIE_BANNER,
    COOKIE_BANNER_LINKS,
    COOKIE_REJECT_BUTTON,
    COOKIE_SETTINGS_TRIGGER,
    Storefront,
)

pytestmark = [pytest.mark.e2e]


def _intercept_analytics(context):
    """Сохраняем только хосты и блокируем запросы даже при регрессии защиты стенда."""
    requests = []

    def intercept(route):
        requests.append(urlsplit(route.request.url).hostname)
        route.abort()

    pattern = re.compile(r"^https?://(?:[\w-]+\.)*(?:googletagmanager\.com|google-analytics\.com|analytics\.google\.com)/")
    context.route(pattern, intercept)
    return requests


def _check_no_analytics(page, requests):
    assert page.locator("#tamir-google-tag").count() == 0
    assert page.evaluate("typeof window.gtag === 'undefined'")
    assert not requests, f"Запросы аналитики со стенда: {requests}"


def _fresh_visitor(browser, base_url: str):
    """Контекст нового посетителя — без согласия на аналитику.

    ``browser_context_args`` из ``tests/conftest.py`` заранее ставит
    ``tamir_consent_v1=accepted``, поэтому контекст берём прямо из ``browser`` и только
    свои параметры задаём.
    """
    return browser.new_context(
        service_workers="block",
        locale="sr-RS",
        viewport={"width": 1440, "height": 900},
        base_url=base_url,
    )


def _consent_value(context) -> str | None:
    """Значение cookie согласия (``None`` — посетитель ещё не выбирал)."""
    for cookie in context.cookies():
        if cookie["name"] == CONSENT_COOKIE_NAME:
            return str(cookie["value"])
    return None


@allure.severity(allure.severity_level.NORMAL)
def test_new_visitor_rejects_analytics_cookie(browser, base_url, steps):
    """Первый визит: баннер виден, «Odbij analitiku» ставит rejected и закрывает баннер."""
    context = _fresh_visitor(browser, base_url)
    analytics = _intercept_analytics(context)
    page = context.new_page()
    shop = Storefront(page)
    try:
        with steps("открыть каталог новым посетителем",
                   f"{COOKIE_BANNER} виден, cookie {CONSENT_COOKIE_NAME} ещё не выставлен"):
            shop.goto("/rs/catalog")
            banner = page.locator(COOKIE_BANNER)
            banner.first.wait_for(state="visible", timeout=15_000)
            _check_no_analytics(page, analytics)
            assert banner.count() == 1, (
                f"баннеров cookie {banner.count()!r}, ожидался один ({COOKIE_BANNER})"
            )
            assert _consent_value(context) is None, (
                f"новый посетитель пришёл уже с согласием: {CONSENT_COOKIE_NAME}="
                f"{_consent_value(context)!r}"
            )

        with steps("сверить текст и ссылки баннера",
                   "текст про kolačiće непустой, есть ссылка на Politika kolačića"):
            text = " ".join(banner.first.inner_text().split())
            assert "kola" in text.lower(), f"в тексте баннера нет слова про cookie: {text[:200]!r}"
            links = page.locator(COOKIE_BANNER_LINKS)
            assert links.count() > 0, f"в баннере нет ни одной ссылки ({COOKIE_BANNER_LINKS})"
            allure.attach(text, "текст cookie-баннера", allure.attachment_type.TEXT)

        with steps("отказаться от аналитики кнопкой COOKIE_REJECT_BUTTON",
                   f"cookie {CONSENT_COOKIE_NAME}=rejected, баннер убран из DOM"):
            page.locator(COOKIE_REJECT_BUTTON).first.click()
            assert shop.wait_until(lambda: page.locator(COOKIE_BANNER).count() == 0, 10.0), (
                f"после «Odbij analitiku» баннер {COOKIE_BANNER} остался в DOM "
                f"(count={page.locator(COOKIE_BANNER).count()})"
            )
            assert _consent_value(context) == "rejected", (
                f"после отказа {CONSENT_COOKIE_NAME}={_consent_value(context)!r}, "
                "ожидался rejected"
            )

        with steps("перезагрузить страницу", "выбор сохранён: баннер не появляется заново"):
            page.reload(wait_until="domcontentloaded")
            assert page.locator(COOKIE_BANNER).count() == 0, (
                f"после перезагрузки баннер {COOKIE_BANNER} появился снова "
                f"(count={page.locator(COOKIE_BANNER).count()})"
            )
            assert _consent_value(context) == "rejected", (
                f"после перезагрузки {CONSENT_COOKIE_NAME}={_consent_value(context)!r}, "
                "ожидался rejected"
            )
            page.locator(COOKIE_SETTINGS_TRIGGER).click()
            page.locator(COOKIE_BANNER).wait_for(state="visible")
            _check_no_analytics(page, analytics)
    finally:
        context.close()


@allure.severity(allure.severity_level.NORMAL)
def test_new_visitor_accepts_analytics_cookie(browser, base_url, steps):
    """Стенд не загружает GA4 после принятия cookie, перезагрузки и отзыва согласия из подвала."""
    context = _fresh_visitor(browser, base_url)
    analytics = _intercept_analytics(context)
    page = context.new_page()
    shop = Storefront(page)
    try:
        with steps("открыть каталог новым посетителем",
                   f"{COOKIE_BANNER} виден, cookie {CONSENT_COOKIE_NAME} ещё не выставлен"):
            shop.goto("/rs/catalog")
            banner = page.locator(COOKIE_BANNER)
            banner.first.wait_for(state="visible", timeout=15_000)
            _check_no_analytics(page, analytics)
            assert _consent_value(context) is None, (
                f"новый посетитель пришёл уже с согласием: {CONSENT_COOKIE_NAME}="
                f"{_consent_value(context)!r}"
            )

        with steps("принять аналитику кнопкой COOKIE_ACCEPT_BUTTON",
                   f"cookie {CONSENT_COOKIE_NAME}=accepted, баннер убран из DOM"):
            page.locator(COOKIE_ACCEPT_BUTTON).first.click()
            assert shop.wait_until(lambda: page.locator(COOKIE_BANNER).count() == 0, 10.0), (
                f"после «Prihvati analitiku» баннер {COOKIE_BANNER} остался в DOM "
                f"(count={page.locator(COOKIE_BANNER).count()})"
            )
            assert _consent_value(context) == "accepted", (
                f"после принятия {CONSENT_COOKIE_NAME}={_consent_value(context)!r}, "
                "ожидался accepted"
            )

            _check_no_analytics(page, analytics)

        with steps("перезагрузить страницу", "согласие сохранено: баннер больше не показывается"):
            page.reload(wait_until="domcontentloaded")
            assert page.locator(COOKIE_BANNER).count() == 0, (
                f"после перезагрузки баннер {COOKIE_BANNER} появился снова "
                f"(count={page.locator(COOKIE_BANNER).count()})"
            )
            assert _consent_value(context) == "accepted", (
                f"после перезагрузки {CONSENT_COOKIE_NAME}={_consent_value(context)!r}, "
                "ожидался accepted"
            )

        with steps("Открыть настройки в подвале", "После загрузки с сохранённым согласием GA4 на стенде отключён"):
            # Видимый баннер подтверждает, что компонент обработал cookie после гидратации.
            page.locator(COOKIE_SETTINGS_TRIGGER).click()
            page.locator(COOKIE_BANNER).wait_for(state="visible")
            _check_no_analytics(page, analytics)

        with steps("Отозвать согласие", "Выбор сохранён, обращений к Google Analytics нет"):
            page.locator(COOKIE_REJECT_BUTTON).click()
            page.locator(COOKIE_BANNER).wait_for(state="detached")
            assert _consent_value(context) == "rejected"
            _check_no_analytics(page, analytics)
    finally:
        context.close()
