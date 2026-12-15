"""E2E админки Medusa v2: вход, списки товаров и заказов, отмена заказа, права покупателя.

Зонды probe_admin1/2/3 (27.11.2026, headless Chromium 1440x900) и
probe_admin_orders/cancel/menu/confirm (28.11.2026, для E2E-36). Админка
``medusa-admin`` (Next.js) живёт **на хосте API**, а не витрины: ``/app/*`` на
``test-api.tamir.rs`` отдают её, а на витрине ``test.tamir.rs/app`` — Next.js 404.
Всё, что asserts ниже, — реальное поведение стенда; кандидаты в баги помечены
«КАНДИДАТ В БАГИ» в докстрингах, дефекты не чиним и не закрепляем падающими
тестами. Модерация отзывов (``/app/reviews``, заморожена TB-28), возвраты и
выбор способа оплаты здесь не трогаются. Первые пять тестов — только навигация
и чтение. E2E-36 отменяет свой заказ через UI. E2E-38 выдаёт права своему
временному покупателю, проверяет вход и журнал, затем отзывает права. E2E-39 проверяет плашку привязки
к существующему QA-администратору и снимает связь после проверки.

Зафиксированные зондом факты:

* анонимный вход: ``/app``, ``/app/products``, ``/app/orders`` → редирект на
  ``{API_URL}/app/login`` с ``h1`` «Welcome to Medusa»; форма —
  ``input[name=email]`` + ``input[name=password]`` (``type=password``) и кнопка
  ``Continue with Email``;
* неверный пароль: остаёмся на ``/app/login``, на странице текст
  «Invalid email or password», форма цела. КАНДИДАТ В БАГИ: сообщения нет ни в
  ``[role=alert]``, ни в ``[role=status]``, и оно к тому же всплывает как
  необработанное JS-исключение (единственный ``pageerror`` = это сообщение);
  поэтому тест ждёт текст, а не роль;
* успешный вход прилетает на ``/app/orders`` (``h1`` «Orders»), отдельного
  дашборда нет: ``/app`` тоже ведёт на ``/app/orders``;
* ``/app/products``: ``thead`` — Product/Collection/Sales Channels/Variants/
  Status, подпись ``16 of 16 results`` — ровно столько же, сколько
  ``/store/products`` отдаёт витрине; ``/app/products?q=kapa`` — 10 строк и
  ``10 of 10 results`` (поле ``input[type=search][name=q]``);
* ``/app/orders``: ``thead`` — Order/Date/Customer/Sales Channel/Payment/
  Fulfillment/Order Total, пагинация ``20 of 164 results``. КАНДИДАТ В БАГИ:
  в списке остаются заказы прошлых прогонов QA E2E — мусорные данные стенда
  не чистятся (тест от этого не зависит, он проверяет непустоту);
* ``Ctrl+K`` — командная палитра: ``dialog`` c ``input[role=combobox]``
  (плейсхолдер «Jump to or find anything...»), закрывается по ``Escape``;
* на всех посещённых страницах админки ``pageerror`` не было ни одного.

Штатный администратор входит один раз на весь прогон (session-scoped контекст).
Неверный пароль и вход назначенного администратора проверяются в отдельных контекстах.
Реквизиты админки — только из окружения (``MEDUSA_ADMIN_EMAIL`` /
``MEDUSA_ADMIN_PASSWORD``), в отчёты не попадают.
"""

from __future__ import annotations

import os
import re
import time
import uuid

import allure
import pytest
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.sync_api import expect
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from qa.config import QaConfig
from qa.http import GUARD_COOKIE
from qa.product_feed import FEED_PATH, parse_feed
from qa.reviews import register_and_login
from qa.staff_access import StaffAccessCustomer, temporary_employee
from qa.ui import Storefront
from qa.medusa_store import MedusaStoreClient, pick_buyable_variant

pytestmark = [pytest.mark.e2e, pytest.mark.catalog]

LOGIN_PATH = "/app/login"

# Адрес гостевого заказа E2E-36 (тот же набор полей, что в API-сценариях
# ``tests/api/test_checkout_scenarios.py``).
ADMIN_ORDER_ADDRESS = {
    "country_code": "rs",
    "first_name": "QA",
    "last_name": "Admin UI",
    "address1": "Test 1",
    "postal_code": "11070",
    "city": "Beograd",
}


def _admin_url(config: QaConfig, path: str) -> str:
    """Ссылка админки: она на хосте API, а не витрины (замерено зондом)."""
    return f"{config.api_url}{path}"


def _login_form(page, email: str, password: str) -> None:
    """Заполняет и отправляет единственную форму входа (``action=/app/login``)."""
    page.fill('input[name="email"]', email)
    page.fill('input[name="password"]', password)
    page.click('button[type="submit"]')


def _wait_logged_in(page, timeout: int = 30_000) -> None:
    """Ждём, пока роутер унесёт нас со страницы входа."""
    page.wait_for_function(
        "() => !window.location.pathname.startsWith('/app/login')", timeout=timeout
    )


def _watch(page) -> list[str]:
    """JS-ошибки страницы: админка не должна падать ни на одном экране."""
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    return errors


def _table_heads(page) -> list[str]:
    page.wait_for_selector("table thead th", timeout=30_000)
    return [
        t.strip()
        for t in page.locator("table thead th").all_inner_texts()
    ]


def _rows(page):
    return page.locator("table tbody tr")


def _results_counts(page) -> tuple[int, int]:
    """(видимых строк, всего) из подписи пагинации «N of M results»."""
    page.wait_for_function(
        r"() => /\d+\s+of\s+\d+\s+results/.test(document.body.innerText)",
        timeout=30_000,
    )
    m = re.search(r"(\d+)\s+of\s+(\d+)\s+results", page.inner_text("body"))
    assert m is not None
    return int(m.group(1)), int(m.group(2))


def _wait_until(page, probe, timeout_s: float = 20.0) -> bool:
    """Ждёт, пока ``probe()`` станет истинным (приём ``qa.ui.Storefront.wait_until``).

    Экраны админки доезжают асинхронно, а клик по Radix-меню иногда «не
    попадает» с первого раза — поэтому проверяем признак, а не сам клик.
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if probe():
            return True
        page.wait_for_timeout(400)
    return False


def _order_row(page, rows, display_id: str, email: str) -> int:
    """Индекс единственной строки списка про наш заказ; иначе — честный провал.

    Строка ищется по ``#<display_id>`` и почте прогона. Если таких строк ноль
    или больше одной — тест падает, не трогая чужие заказы.
    """
    mine = []
    for i in range(rows.count()):
        text = rows.nth(i).inner_text()
        if f"#{display_id}" in text and email in text:
            mine.append(i)
    assert len(mine) == 1, (
        f"в списке админки {len(mine)} строк с #{display_id} и {email} — "
        f"заказ найден неоднозначно, трогать отмену не будем"
    )
    return mine[0]


@pytest.fixture(scope="session")
def admin_credentials() -> tuple[str, str]:
    """Логин/пароль админки стенда только из ``.env`` (значения не печатаем)."""
    email = os.getenv("MEDUSA_ADMIN_EMAIL", "")
    password = os.getenv("MEDUSA_ADMIN_PASSWORD", "")
    if not (email and password):
        pytest.skip(
            "нужны MEDUSA_ADMIN_EMAIL / MEDUSA_ADMIN_PASSWORD в .env (admin API)"
        )
    return email, password


@pytest.fixture(scope="session")
def admin_context(admin_browser_context, config: QaConfig, admin_credentials: tuple[str, str]):
    """Один авторизованный контекст на прогон: вход выполняется ровно один раз."""
    context = admin_browser_context()
    page = context.new_page()
    try:
        page.goto(_admin_url(config, LOGIN_PATH), wait_until="domcontentloaded")
        _login_form(page, *admin_credentials)
        _wait_logged_in(page)
    except Exception as exc:  # не печатаем реквизиты — только суть сбоя
        context.close()
        pytest.fail(f"вход в админку стенда не удался: {type(exc).__name__}")
    page.close()
    yield context
    context.close()


@pytest.fixture
def anon_admin_page(admin_browser_context, config: QaConfig):
    """Страница админки без сессии: guards и неверный пароль."""
    context = admin_browser_context()
    page = context.new_page()
    try:
        yield page
    finally:
        context.close()


@allure.severity(allure.severity_level.CRITICAL)
def test_anonymous_is_redirected_to_login(anon_admin_page, config: QaConfig, steps):
    """``/app``, ``/app/products``, ``/app/orders`` без сессии → форма входа.

    Замерено: все три маршрута дают ``{API_URL}/app/login`` с ``h1``
    «Welcome to Medusa»; форма — email + password + ``Continue with Email``.
    Редирект с ``/app`` — клиентский (URL меняется после гидрации), поэтому
    ждём смену адреса, а не проверяем его сразу после ``goto``. Отдельный
    факт: админки нет на хосте витрины — ``{WEB_URL}/app`` отдаёт Next.js 404
    (проверяем это как есть, чтобы URL админки не «переехал»).
    """
    page = anon_admin_page
    errors = _watch(page)

    for path in ("/app", "/app/products", "/app/orders"):
        steps(f"Гость открывает {path}", "редирект на /app/login")
        page.goto(_admin_url(config, path), wait_until="domcontentloaded")
        try:
            page.wait_for_url("**/app/login**", timeout=15_000)
        except PlaywrightTimeoutError:
            pytest.fail(f"{path} не привёл на страницу входа (url={page.url})")
        heading = page.locator("h1")
        heading.first.wait_for(timeout=15_000)
        assert "Welcome to Medusa" in heading.first.inner_text()

    steps("Форма входа на месте", "email + password + Continue with Email")
    assert page.locator('input[name="email"]').count() == 1
    assert page.locator('input[name="password"]').get_attribute("type") == "password"
    assert "Continue with Email" in page.locator('button[type="submit"]').inner_text()

    steps("На витрине /app нет админки", "Next.js 404")
    response = page.goto(f"{config.web_url}/app", wait_until="domcontentloaded")
    assert response is not None and response.status == 404

    assert errors == []


@allure.severity(allure.severity_level.CRITICAL)
def test_wrong_password_is_rejected(anon_admin_page, config: QaConfig,
                                    admin_credentials: tuple[str, str], steps):
    """Неверный пароль: остаёмся на ``/app/login`` с текстом об ошибке.

    Замерено (27.11.2026): ``Invalid email or password`` появляется в тексте
    страницы, форма сохраняется, JWT в ``localStorage`` не появляется.
    """
    page = anon_admin_page
    errors = _watch(page)

    steps("Открываем форму входа", "Welcome to Medusa")
    page.goto(_admin_url(config, LOGIN_PATH), wait_until="domcontentloaded")
    page.locator("h1").first.wait_for(timeout=15_000)

    steps("Отправляем неверный пароль", "остаемся на /app/login с текстом ошибки")
    email, _ = admin_credentials
    _login_form(page, email, "definitely-wrong-password")
    page.get_by_role("alert").filter(has_text="Invalid email or password").wait_for(timeout=20_000)
    assert "/app/login" in page.url
    assert page.locator('input[name="email"]').count() == 1

    steps("Сессии не появилось", "нет JWT в localStorage")
    tokens = page.evaluate(
        "() => Object.entries(localStorage).filter(([k, v]) =>"
        " k.toLowerCase().includes('token') || v.includes('eyJ'))"
    )
    assert tokens == []
    assert not errors, errors


@allure.severity(allure.severity_level.CRITICAL)
def test_login_lands_on_orders(admin_context, config: QaConfig, steps):
    """После входа ``/app`` → ``/app/orders`` с ``h1`` «Orders».

    Замерено: отдельного дашборда нет — Medusa v2 ведёт прямиком в список
    заказов (это и есть лендинг после логина). КАНДИДАТ В БАГИ в стенде:
    в шапке смешаны языки (``Recenzije``, ``Импорт``) — не проверяем и не
    закрепляем, просто не мешаем навигации.
    """
    page = admin_context.new_page()
    errors = _watch(page)
    try:
        steps("Авторизованный /app", "редирект на /app/orders")
        page.goto(_admin_url(config, "/app"), wait_until="domcontentloaded")
        page.wait_for_url("**/app/orders**", timeout=30_000)
        assert "/app/orders" in page.url

        steps("Экран заказов собрался", "h1 Orders + боковая навигация")
        heading = page.locator("h1")
        heading.first.wait_for(timeout=15_000)
        assert "Orders" in heading.first.inner_text()
        for label in ("Products", "Orders"):
            assert page.get_by_role("link", name=label).count() > 0
        assert errors == []
    finally:
        page.close()


@allure.severity(allure.severity_level.CRITICAL)
def test_admin_products_match_storefront(admin_context, config: QaConfig,
                                         api_client: MedusaStoreClient, steps):
    """``/app/products``: таблица с 16 строками = 16 товаров ``/store/products``.

    Замерено: ``thead`` — Product/Collection/Sales Channels/Variants/Status,
    подпись ``16 of 16 results``; на стенде ровно 16 опубликованных товаров,
    и витрина отдаёт те же 16. Сверяем названия один-в-один — админка не
    должна терять или добавлять товары.
    """
    page = admin_context.new_page()
    errors = _watch(page)
    try:
        steps("Открываем /app/products", "таблица товаров")
        page.goto(_admin_url(config, "/app/products"), wait_until="domcontentloaded")
        heads = _table_heads(page)
        assert heads[:5] == ["Product", "Collection", "Sales Channels", "Variants",
                             "Status"], heads

        steps("Считаем строки и подпись пагинации", "16 of 16 results")
        shown, total = _results_counts(page)
        assert _rows(page).count() == shown
        assert total == shown, f"{total} всего, но на странице {shown}"

        steps("Сверяем с API витрины", "те же 16 названий")
        store_titles = {p["title"] for p in api_client.products(limit=100)}
        assert len(store_titles) == total, (len(store_titles), total)
        admin_titles = {
            _rows(page).nth(i).locator("td").first.inner_text().strip()
            for i in range(shown)
        }
        assert admin_titles == store_titles

        assert errors == []
    finally:
        page.close()


@allure.severity(allure.severity_level.CRITICAL)
def test_admin_orders_list_renders(admin_context, config: QaConfig, steps):
    """``/app/orders`` рендерится и непустой (факт стенда, а не идеал).

    Замерено: ``thead`` — Order/Date/Customer/Sales Channel/Payment/
    Fulfillment/Order Total; подпись вида ``20 of 164 results`` (20 на
    страницу, всего > 0). КАНДИДАТ В БАГИ: среди заказов — остатки прогонов
    QA E2E; тест сознательно не привязан к точному числу 164, только к
    согласованности пагинации и непустоте.
    """
    page = admin_context.new_page()
    errors = _watch(page)
    try:
        steps("Открываем /app/orders", "таблица заказов")
        page.goto(_admin_url(config, "/app/orders"), wait_until="domcontentloaded")
        heads = _table_heads(page)
        assert heads[:7] == ["Order", "Date", "Customer", "Sales Channel", "Payment",
                             "Fulfillment", "Order Total"], heads

        steps("Пагинация согласована", "видимых строк <= всего, всего > 0")
        shown, total = _results_counts(page)
        assert _rows(page).count() == shown
        assert shown > 0 and total >= shown
        assert errors == []
    finally:
        page.close()


@allure.severity(allure.severity_level.NORMAL)
def test_admin_product_search_and_command_palette(admin_context, config: QaConfig,
                                                  steps):
    """``/app/products?q=kapa`` фильтрует таблицу, ``Ctrl+K`` открывает палитру.

    Замерено: ``?q=kapa`` — 10 строк и ``10 of 10 results``; поле —
    ``input[type=search][name=q]``. ``Ctrl+K`` — диалог с
    ``input[role=combobox]`` («Jump to or find anything...»), ``Escape`` его
    закрывает, страница не падает.
    """
    page = admin_context.new_page()
    errors = _watch(page)
    try:
        steps("Прямой URL с q=kapa", "10 of 10 results")
        page.goto(_admin_url(config, "/app/products?q=kapa"),
                  wait_until="domcontentloaded")
        _table_heads(page)
        shown, total = _results_counts(page)
        assert shown == total == _rows(page).count()
        assert 0 < shown < 16, f"фильтр не сузил выдачу: {shown}"

        steps("Поле поиска на месте", "input[type=search][name=q]")
        search = page.locator('input[type="search"][name="q"]')
        assert search.count() == 1
        assert search.input_value() == "kapa"

        steps("Ctrl+K открывает командную палитру", "combobox с плейсхолдером")
        page.keyboard.press("Control+k")
        combobox = page.get_by_placeholder("Jump to or find anything...")
        combobox.wait_for(timeout=10_000)
        combobox.fill("orders")
        page.keyboard.press("Escape")
        assert combobox.count() == 0 or not combobox.first.is_visible()
        assert errors == []
    finally:
        page.close()


@allure.severity(allure.severity_level.CRITICAL)
def test_e2e_36_cancel_order_through_admin_ui(admin_context, config: QaConfig,
                                              api_client: MedusaStoreClient,
                                              admin_client, run_tag: str, steps):
    """E2E-36: один гостевой заказ → отменён мышкой в ``/app/orders`` → статус сверен.

    Порядок такой же, как у оператора лавки: заказ заведён store API (один на
    прогон, почта ``qa-e2e-adm-*@example.com``), найден в списке по
    ``/app/orders?q=<display_id>``, открыт кликом по строке, отменён через
    меню карточки и подтверждение, после чего отмена видна и в UI, и в
    админ-API. Заказы, которых тест не заводил, не трогаются: строка ищется по
    номеру и почте прогона, а карточка перед кликом сверяет ``h1`` ``#N``,
    почту и ``order_id`` в URL.

    Замерено зондом (28.11.2026):
    * ``?q=<display_id>`` даёт ``1 of 1 results``, строка — ``#195 | Nov 28,
      2026 | <email> | Novi Sad | Authorized | Not fulfilled | RSD 1.290 RSD``,
      ссылка строки ведёт на ``/app/orders/order_…``;
    * карточка активного заказа: ``h1`` ``#195``, в тексте ``Authorized`` (×2)
      и ни одного ``Canceled``;
    * меню заказа — единственный пункт ``Cancel``;
    * диалог ``[role=dialog]``: «Are you sure? / You are about to cancel the
      order #195. This action cannot be undone.» с кнопками ``Cancel`` (отмена
      самого диалога) и ``Continue`` (подтверждение);
    * после ``Continue`` карточка остаётся на своём URL, ``Canceled`` появляется
      6 раз (бейджи заказа и платежа), список по ``?q=`` отдаёт в колонке
      Payment ``Canceled``, админ-API даёт ``status = canceled``;
    * отменённый заказ не удаляется (Medusa 2.13.6: ``DELETE /admin/orders`` —
      404), повторная отмена ошибкой; на стенде остаётся ещё один QA-заказ —
      КАНДИДАТ В БАГИ уже отмечен в ``test_admin_orders_list_renders``.

    Заказ заведён через ``run_checkout`` и доведён до конца, поэтому корзины
    после теста не виснет; отмена только из UI — если админ-API не показал
    ``canceled``, тест падает, а не «доотменяет» сам.
    """
    page = admin_context.new_page()
    errors = _watch(page)
    try:
        steps("Заводим ровно один гостевой заказ", "store API: order_id + display_id")
        _, variant = pick_buyable_variant(api_client.products(limit=30), min_stock=1)
        email = f"qa-e2e-adm-{uuid.uuid4().hex[:6]}@example.com"
        checkout = api_client.run_checkout(
            variant=variant, quantity=1, run_tag=run_tag, email=email,
            address=ADMIN_ORDER_ADDRESS,
        )
        order_id = checkout.order_id
        display_id = str(checkout.display_id)
        assert order_id and display_id, f"заказ без идентификаторов: {checkout.raw}"
        allure.attach(
            f"order_id={order_id}\ndisplay_id={display_id}\nemail={email}",
            "заказ, который будет отменён",
            allure.attachment_type.TEXT,
        )
        steps("Заказ пришёл не отменённым", "status != canceled до кликов")
        before = admin_client.get_order(order_id) or {}
        assert before.get("status") != "canceled", f"заказ уже отменён: {before.get('status')}"

        steps("Ищем заказ в списке админки", f"/app/orders?q={display_id}")
        page.goto(_admin_url(config, f"/app/orders?q={display_id}"),
                  wait_until="domcontentloaded")
        _table_heads(page)
        _results_counts(page)
        rows = _rows(page)
        row_index = _order_row(page, rows, display_id, email)
        before_cells = [c.strip() for c in
                        rows.nth(row_index).locator("td").all_inner_texts()]
        allure.attach(" | ".join(before_cells), "строка списка до отмены",
                      allure.attachment_type.TEXT)
        assert "Canceled" not in before_cells, before_cells

        steps("Открываем карточку заказа кликом по строке", "h1 #N, почта и id в URL")
        rows.nth(row_index).locator("a[href^='/app/orders/order_']").first.click()
        # После клиентского перехода админка сначала рисует сайдбар (его `h1` —
        # «Orders») и скелетон с «Order Total», а `h1` заказа `#N` доезжает на
        # секунды позже (замерено зондом probe_admin_heading, 28.11.2026).
        page.wait_for_function(
            "(id) => Array.from(document.querySelectorAll('h1'))"
            ".some((h) => h.innerText.trim() === `#${id}`)",
            arg=display_id,
            timeout=30_000,
        )
        body = page.inner_text("body")
        assert email in body, f"карточка #{display_id} не про нашу почту"
        assert order_id in page.url, f"в URL другой заказ: {page.url}"
        assert "Canceled" not in body, "активный заказ уже рисует Canceled"

        steps("Меню карточки: пункт Cancel", "Radix-меню с единственным пунктом")
        trigger = page.get_by_test_id("order-general-actions")
        assert trigger.get_attribute("aria-label")
        assert page.get_by_test_id("order-summary-actions").get_attribute("aria-label")
        trigger.click()
        item = page.get_by_role("menuitem", name="Cancel", exact=True).first
        item.wait_for(timeout=10_000)
        item.click()

        steps("Диалог подтверждения показывает наш заказ", "Are you sure / #N")
        dialog = page.locator("[role='dialog'], [role='alertdialog']").first
        dialog.wait_for(timeout=10_000)
        dialog_text = dialog.inner_text()
        allure.attach(dialog_text, "текст диалога", allure.attachment_type.TEXT)
        assert f"#{display_id}" in dialog_text, dialog_text
        assert "cancel the order" in dialog_text.lower(), dialog_text

        steps("Подтверждаем отмену", "кнопка Continue (не Cancel внутри диалога)")
        confirm = dialog.get_by_role("button", name="Continue")
        assert confirm.count() == 1, f"в диалоге нет единой кнопки Continue: {dialog_text}"
        confirm.click()
        assert _wait_until(page, lambda: "Canceled" in page.inner_text("body")), (
            "карточка заказа не показала Canceled после Continue"
        )

        steps("Список заказов тоже видит отмену", f"?q={display_id}: Payment = Canceled")
        page.goto(_admin_url(config, f"/app/orders?q={display_id}"),
                  wait_until="domcontentloaded")
        _results_counts(page)
        rows = _rows(page)
        row_index = _order_row(page, rows, display_id, email)
        after_cells = [c.strip() for c in
                       rows.nth(row_index).locator("td").all_inner_texts()]
        allure.attach(" | ".join(after_cells), "строка списка после отмены",
                      allure.attachment_type.TEXT)
        assert "Canceled" in after_cells, after_cells
        assert "Authorized" not in after_cells, after_cells

        steps("Отмена подтверждена админ-API", "status == canceled")
        after = admin_client.get_order(order_id) or {}
        assert after.get("status") == "canceled", (
            f"UI отменил заказ, а админ-API даёт status={after.get('status')!r}: "
            "отмену через API не доделываем — иначе проверяется не UI"
        )

        assert errors == []
    finally:
        page.close()


@pytest.fixture
def temporary_staff_customer(admin_client):
    customer = StaffAccessCustomer.new()
    try:
        yield customer
    finally:
        customer.cleanup(admin_client)


def _badge_response(response, kind, record_id):
    url = urlsplit(response.url)
    query = parse_qs(url.query)
    return (url.path == "/admin/assigned-admin-badges" and query.get("kind") == [kind]
            and record_id in query.get("ids", [""])[0].split(","))


def _check_list_badge(admin_context, config, kind, record_id, email, mode):
    view = admin_context.new_page()
    try:
        route = "/app/customers" if kind == "customers" else "/app/settings/users"
        if kind == "customers":
            view.goto(_admin_url(config, "/app/orders"))
            document_id = uuid.uuid4().hex
            view.evaluate("id => { window.__qaDocument = id }", document_id)
            with view.expect_response(lambda r: _badge_response(r, kind, record_id)) as result:
                view.locator('a[href$="/customers"]').first.click()
                view.locator('input[name="q"]').fill(email)
            assert view.evaluate("window.__qaDocument") == document_id
        else:
            with view.expect_response(lambda r: _badge_response(r, kind, record_id)) as result:
                view.goto(_admin_url(config, route) + "?" + urlencode({"q": email}))
        assert result.value.ok
        statuses = result.value.json()
        row = view.get_by_role("row").filter(has=view.get_by_text(email, exact=True))
        expect(row).to_be_visible()
        cell = row.get_by_role("cell").filter(has_text=email)
        for field, test_id, label in [("ids", "assigned-admin-badge", "admin"),
                                      ("linked_ids", "staff-link-badge", "Привязка")]:
            assert (record_id in statuses[field]) == (label == mode)
            badge = cell.get_by_test_id(test_id)
            if label == mode:
                expect(badge).to_have_text(label)
            else:
                expect(badge).to_have_count(0)
    finally:
        view.close()


@allure.severity(allure.severity_level.CRITICAL)
def test_e2e_38_customer_admin_access(page, admin_context, config, api_client, admin_client,
                                      mailbox, temporary_staff_customer, steps):
    """E2E-38: назначенный покупатель переходит из магазина без второго пароля и теряет доступ после отзыва."""
    customer = temporary_staff_customer
    password = f"Qa!{uuid.uuid4().hex}x"
    register_and_login(api_client, mailbox, customer.email, steps, password=password)
    customer_id = customer.find(admin_client)
    assert customer_id
    path = f"/admin/customers/{customer_id}/staff-link"
    card = admin_context.new_page()
    # Только cookie входа на стенд. Сессия управляющего остаётся в другом контексте.
    for cookie in admin_context.cookies(config.api_url):
        if cookie["name"] == GUARD_COOKIE:
            page.context.add_cookies([cookie])
    shortcut = page.locator("a.staff-admin-link")
    me = _admin_url(config, "/admin/users/me")

    card_badge = card.get_by_role("heading").filter(has_text=customer.email).get_by_test_id("assigned-admin-badge")

    def check_visibility(expected):
        with page.expect_response(lambda r: r.url.endswith("/api/medusa/store/customer-admin-link")) as reply:
            page.reload(wait_until="domcontentloaded")
        assert reply.value.ok and reply.value.json() == {"visible": expected}
        if expected:
            expect(shortcut).to_have_attribute("href", re.compile(r"^/(?:en/)?admin-entry$"))
        else:
            expect(shortcut).to_have_count(0)

    try:
        with steps("войти в магазин новым покупателем", "ссылка скрыта, админка недоступна"):
            Storefront(page).login(customer.email, password)
            check_visibility(False)
            assert page.context.request.get(me).status == 401

        with steps("назначить покупателя администратором в карточке", "подтверждение выдаёт отдельный ID сотрудника"):
            with card.expect_response(lambda r: _badge_response(r, "customers", customer_id)) as before:
                card.goto(_admin_url(config, f"/app/customers/{customer_id}"))
            assert before.value.ok and customer_id not in before.value.json()["ids"]
            expect(card_badge).to_have_count(0)
            card.get_by_role("button", name="Назначить администратором", exact=True).click()
            customer.grant_submitted = True
            with card.expect_response(lambda r: r.url.endswith(path) and r.request.method == "POST") as grant:
                card.get_by_role("button", name="Подтвердить назначение", exact=True).click()
            assert grant.value.status == 200
            link = grant.value.json()["link"]
            assert link["mode"] == "admin" and link["email"] == customer.email
            customer.link_id = link["id"]
            expect(card_badge).to_have_text("admin")
            _check_list_badge(admin_context, config, "customers", customer_id, customer.email, "admin")
            _check_list_badge(admin_context, config, "users", link["user_id"], customer.email, "admin")
            expect(card.get_by_text("Действий в Medusa Admin пока не зарегистрировано.", exact=True)).to_be_visible()

        with steps("перейти с витрины без повторного ввода пароля", "Medusa открывает заказы от имени нового администратора"):
            check_visibility(True)
            with page.context.expect_page() as opened:
                shortcut.click()
            panel = opened.value
            panel.wait_for_url(re.compile(re.escape(_admin_url(config, "/app/orders")) + r"(?:[/?#].*)?$"))
            response = panel.request.get(me)
            assert response.status == 200
            user = response.json()["user"]
            assert (user["id"], user["email"]) == (link["user_id"], customer.email)

        with steps("Открыть товарные фиды назначенным администратором", "Можно только просматривать фид"):
            _check_feed_read_only(panel, config)

        with steps("открыть профиль сотрудника из Settings → Users", "виден его успешный вход в админку"):
            profile = admin_context.new_page()
            try:
                profile.goto(_admin_url(config, f"/app/settings/users/{user['id']}"))
                heading = profile.get_by_role("heading").filter(has_text=customer.email)
                expect(heading.get_by_test_id("assigned-admin-badge")).to_have_text("admin")
                profile.get_by_role("button", name="Входы", exact=True).click()
                expect(profile.get_by_role("row").filter(has_text="Вход с витрины").first).to_be_visible()
            finally:
                profile.close()

        with steps("открыть карточку назначенным администратором", "управление правами скрыто и закрыто на сервере"):
            with panel.expect_response(lambda r: r.url.endswith("/admin/staff-activity/visits")
                                       and r.request.post_data_json == {"page": f"/customers/{customer_id}"}) as visit:
                with panel.expect_response(lambda r: r.url.endswith(path) and r.request.method == "GET") as access:
                    panel.goto(_admin_url(config, f"/app/customers/{customer_id}"))
            assert visit.value.status == 204
            assert access.value.status == 403
            expect(panel.get_by_role("heading", name="Доступ к админке")).to_have_count(0)
            panel.goto(_admin_url(config, "/app/settings/profile"))
            expect(panel.get_by_role("heading", name="Журнал действий")).to_be_visible()
            history = panel.get_by_role("table").filter(has_text="Открыл страницу")
            expect(history.get_by_role("row").filter(has_text="Карточка клиента").filter(has_text=customer_id)).to_be_visible()
            expect(history.get_by_role("row").filter(has_text="/admin/")).to_have_count(0)
            panel.get_by_role("button", name="Технический журнал", exact=True).click()
            assert panel.request.get(_admin_url(config, "/admin/invites")).status == 403
            panel.get_by_role("button", name="Обновить", exact=True).click()
            denied = panel.get_by_role("row").filter(has_text="/admin/invites").filter(has_text="403")
            expect(denied.first).to_be_visible()
            expect(panel.locator('a[href$="/settings/users"]')).to_have_count(0)

        with steps("отозвать доступ через карточку", "открытая сессия теряет права, ссылка исчезает"):
            card.get_by_role("button", name="Отозвать доступ", exact=True).click()
            with card.expect_response(lambda r: _badge_response(r, "customers", customer_id)) as after:
                with card.expect_response(lambda r: r.url.endswith(path) and r.request.method == "POST") as revoke:
                    card.get_by_role("button", name="Подтвердить отзыв", exact=True).click()
            assert revoke.value.status == 200 and revoke.value.json() == {"link": None}
            assert after.value.ok and customer_id not in after.value.json()["ids"]
            expect(card_badge).to_have_count(0)
            _check_list_badge(admin_context, config, "customers", customer_id, customer.email, None)
            assert panel.request.get(_admin_url(config, "/admin/orders")).status == 401
            panel.reload()
            panel.wait_for_url(re.compile(re.escape(_admin_url(config, LOGIN_PATH)) + r"(?:[/?#].*)?$"))
            check_visibility(False)
            card.reload()
            expect(card.get_by_role("heading", name="Журнал действий")).to_be_visible()
    finally:
        card.close()


@pytest.fixture
def staff_link_case(admin_client):
    email = f"qa-e2e-employee-{uuid.uuid4().hex}@example.com"
    with temporary_employee(admin_client, email) as staff, temporary_employee(admin_client, "qa-alt-" + email) as other:
        customer = StaffAccessCustomer.new()
        try:
            yield customer, staff, other
        finally:
            customer.cleanup(admin_client)


def test_e2e_39_staff_link_badge(admin_context, config, api_client, admin_client, mailbox, staff_link_case, steps):
    """E2E-39: выбрать одного из двух похожих сотрудников, проверить привязку и снять её."""
    customer, staff, other = staff_link_case
    token = register_and_login(api_client, mailbox, customer.email, steps)
    buyer_headers = {"Authorization": f"Bearer {token}"}
    entry = "/store/customer-admin-link"
    customer_id = customer.find(admin_client)
    assert customer_id
    path = f"/admin/customers/{customer_id}/staff-link"
    card = admin_context.new_page()
    try:
        with steps("привязать покупателя к QA-администратору", "рядом с почтой появилась плашка Привязка"):
            card.goto(_admin_url(config, f"/app/customers/{customer_id}"))
            heading = card.get_by_role("heading").filter(has_text=customer.email)
            linked = heading.get_by_test_id("staff-link-badge")
            card.get_by_label("Имя или почта сотрудника").fill(staff["email"])
            with card.expect_response(lambda r: urlsplit(r.url).path == path
                                      and parse_qs(urlsplit(r.url).query).get("q") == [staff["email"]]) as found:
                card.get_by_role("button", name="Найти сотрудника", exact=True).click()
            assert found.value.ok
            assert {user["id"] for user in found.value.json()["users"]} == {staff["id"], other["id"]}
            results = card.get_by_role("list", name="Результаты поиска сотрудников")
            expect(results.get_by_role("button")).to_have_count(2)
            expect(results.get_by_role("button", name="QA Employee " + other["email"], exact=True)).to_be_visible()
            results.get_by_role("button", name="QA Employee " + staff["email"], exact=True).click()
            expect(card.get_by_text(f"Сотрудник: {staff['email']} · {staff['id']}", exact=True)).to_be_visible()
            customer.shortcut_user_ids = (staff["id"], other["id"])
            with card.expect_response(lambda r: r.url.endswith(path) and r.request.method == "POST") as added:
                card.get_by_role("button", name="Подтвердить привязку", exact=True).click()
            assert added.value.ok
            link = added.value.json()["link"]
            assert (link["mode"], link["user_id"]) == ("shortcut", staff["id"])
            customer.link_id = link["id"]
            statuses = admin_client.get("/admin/assigned-admin-badges?" + urlencode({
                "kind": "users", "ids": staff["id"] + "," + other["id"],
            }))
            assert statuses == {"ids": [], "linked_ids": [staff["id"]]}, admin_client.last_error
            shortcut = api_client.client.post(entry, headers=buyer_headers)
            assert shortcut.status_code == 200 and shortcut.json() == {"mode": "shortcut"}
            expect(linked).to_have_text("Привязка")
            expect(heading.get_by_test_id("assigned-admin-badge")).to_have_count(0)
            _check_list_badge(admin_context, config, "customers", customer_id, customer.email, "Привязка")
            _check_list_badge(admin_context, config, "users", staff["id"], staff["email"], "Привязка")
            profile = admin_context.new_page()
            try:
                profile.goto(_admin_url(config, f"/app/settings/users/{staff['id']}"))
                staff_heading = profile.get_by_role("heading").filter(has_text=staff["email"])
                expect(staff_heading.get_by_test_id("staff-link-badge")).to_have_text("Привязка")
                expect(staff_heading.get_by_test_id("assigned-admin-badge")).to_have_count(0)
            finally:
                profile.close()

        with steps("отвязать покупателя", "плашка исчезла у обоих аккаунтов"):
            card.get_by_role("button", name="Отвязать", exact=True).click()
            with card.expect_response(lambda r: _badge_response(r, "customers", customer_id)) as refreshed:
                card.get_by_role("button", name="Подтвердить отвязку", exact=True).click()
            assert refreshed.value.ok and customer_id not in refreshed.value.json()["linked_ids"]
            visibility = api_client.client.get(entry, headers=buyer_headers)
            assert visibility.status_code == 200 and visibility.json() == {"visible": False}
            expect(linked).to_have_count(0)
            _check_list_badge(admin_context, config, "customers", customer_id, customer.email, None)
            _check_list_badge(admin_context, config, "users", staff["id"], staff["email"], None)
    finally:
        card.close()


@allure.title("TB-53. Админ видит ошибку установки webhook после сохранения токена")
def test_chat_webhook_install_error(admin_context, config: QaConfig, steps):
    """Проверка частичного успеха в UI с перехватом записи секрета в браузере."""
    page = admin_context.new_page()
    requests = []

    def saved_without_webhook(route):
        requests.append((route.request.method, route.request.post_data_json["kind"]))
        route.fulfill(json={"telegram": {"state": "ok", "installCode": "PUBLIC_BACKEND_URL_REQUIRED"}})

    try:
        page.route("**/admin/tamir-chat/secrets", saved_without_webhook)
        steps("Открыть TAMIR Chat под управляющим", "Вкладка Telegram доступна")
        page.goto(_admin_url(config, "/app/tamir-chat"))
        page.get_by_role("tab", name="Telegram", exact=True).click()
        token = page.locator('input[type="password"]:visible')
        token.fill("tb53-test-value")
        steps("Сохранить тестовый токен при имитации ошибки установки webhook",
              "Поле очищено, виден код ошибки, общего сообщения об успехе нет")
        page.get_by_role("button", name="Сохранить / заменить токен", exact=True).click()
        expect(page.get_by_text("Токен сохранён, но webhook не установлен. Код ошибки: PUBLIC_BACKEND_URL_REQUIRED",
                                exact=True)).to_be_visible()
        expect(token).to_have_value("")
        expect(page.get_by_text("Сохранено / выполнено успешно", exact=True)).not_to_be_visible()
        assert requests == [("POST", "telegram")]
    finally:
        page.close()


def _open_feed_dashboard(page, config):
    endpoint = _admin_url(config, "/admin/product-feeds")
    with page.expect_response(lambda r: r.url == endpoint and r.request.method == "GET") as result:
        page.goto(_admin_url(config, "/app/product-feeds"), wait_until="domcontentloaded")
    assert result.value.status == 200
    expect(page.get_by_role("heading", name="Товарные фиды", exact=True)).to_be_visible()
    return result.value.json()


def _check_feed_read_only(panel, config):
    dashboard = _open_feed_dashboard(panel, config)
    assert dashboard["write"] is False and dashboard["channels"] == []
    expect(panel.get_by_text("Доступ только для просмотра", exact=True)).to_be_visible()
    for title in ("Обновить сейчас", "Проверить фид"):
        expect(panel.get_by_role("button", name=title, exact=True)).to_have_count(0)
    # У пустой команды нет побочных эффектов даже при регрессии проверки прав.
    denied_post = panel.request.post(_admin_url(config, "/admin/product-feeds"), data={})
    assert denied_post.status == 403


def test_e2e_42_product_feed_dashboard(admin_context, config, steps):
    """Штатный администратор открывает отчёт фида, скачивает XML и проверяет отдельный SKU."""
    page = admin_context.new_page()
    try:
        with steps("Открыть товарные фиды в Medusa", "Виден опубликованный каталог и действия администратора"):
            data = _open_feed_dashboard(page, config)
            assert data["write"] is True and data["active"]
            assert data["url"] == config.web_url + FEED_PATH
            expect(page.get_by_role("link", name="Открыть XML")).to_have_attribute("href", data["url"])
            for name in ("Проверить фид", "Обновить сейчас"):
                expect(page.get_by_role("button", name=name, exact=True)).to_be_visible()
            expect(page.get_by_role("heading", name="Опубликованный каталог")).to_be_visible()
            report = data["report"]
            assert report["total"] == report["available"] + report["soldOut"] + report["backorder"]
            assert len(report["rows"]) == report["total"] + report["excluded"]

        with steps("Скачать опубликованную версию", "Состав файла совпадает с выгруженными SKU"):
            with page.expect_download() as download:
                page.get_by_role("button", name="Скачать XML").click()
            file = download.value
            try:
                assert file.suggested_filename == "products-rs.xml"
                offers = parse_feed(file.path().read_bytes(), config.web_url)
            finally:
                file.delete()
            exported = [row for row in report["rows"] if row.get("xml")]
            assert len(exported) == report["total"] == len(offers)
            assert {row["id"] for row in exported} == offers.keys()

        with steps("Перейти по вкладкам фида", "Диагностика, категории, настройки и журнал открываются"):
            for tab, heading in (
                ("Диагностика", r"^Последняя (попытка|публикация)$"),
                ("Категории", "^Категории витрины$"),
                ("Настройки", "^Автообновление$"),
                ("Журнал", "^История версий$"),
            ):
                page.get_by_role("tab", name=re.compile("^" + tab)).click()
                expect(page.get_by_role("heading", name=re.compile(heading))).to_be_visible()
        with steps("Найти вариант и открыть XML", "Панель показывает именно выбранную запись отчёта"):
            row = exported[0]
            page.get_by_role("tab", name="Товары", exact=True).click()
            page.get_by_placeholder("Название, SKU или причина").fill(row["id"])
            preview = page.get_by_role("button", name="XML", exact=True)
            expect(preview).to_have_count(1)
            preview.click()
            drawer = page.get_by_role("dialog")
            expect(drawer.locator("pre.feed-xml")).to_have_text(row["xml"])
            expect(drawer.get_by_role("link", name="Открыть карточку")).to_have_attribute(
                "href", offers[row["id"]].url
            )
    finally:
        page.close()


def test_e2e_43_product_feed_controls(admin_context, config, steps):
    """Проверка, обновление и пауза используют текущую ревизию, конфликт виден оператору."""
    page = admin_context.new_page()
    commands = []
    try:
        with steps("Загрузить настройки фида", "Получена текущая ревизия"):
            data = _open_feed_dashboard(page, config)
            assert data["write"] is True
            revision = data["revision"]
            state = dict(data, pending=0, error=None)

        # После чтения реального отчёта все команды и фоновый опрос остаются в этой вкладке.
        def intercept(route):
            request = route.request
            if request.method == "POST":
                payload = request.post_data_json
                commands.append(payload)
                action = payload.get("action")
                if action == "refresh":
                    route.fulfill(status=409, json={"message": "Версия фида изменилась"})
                    return
                state["revision"] += 1
                if action in ("pause", "resume"):
                    state["paused"] = action == "pause"
            route.fulfill(json=state)

        page.route("**/admin/product-feeds**", intercept)
        with steps("Нажать «Проверить фид», затем «Обновить сейчас»", "Видна ошибка конфликта ревизий"):
            page.get_by_role("button", name="Проверить фид", exact=True).click()
            page.get_by_role("button", name="Обновить сейчас", exact=True).click()
            expect(page.get_by_text("Версия фида изменилась", exact=True)).to_be_visible()
            assert commands == [
                {"action": "validate", "revision": revision},
                {"action": "refresh", "revision": revision + 1},
            ]
        with steps("Дважды переключить автообновление", "Подпись меняется, после ошибки ревизия сохранена"):
            page.get_by_role("tab", name="Настройки", exact=True).click()
            actions = [("Приостановить", "pause"), ("Возобновить", "resume")]
            if data["paused"]:
                actions.reverse()
            for index, (label, action) in enumerate(actions):
                page.get_by_role("button", name=label, exact=True).click()
                expect(page.get_by_role("button", name=actions[1 - index][0], exact=True)).to_be_enabled()
                assert commands[-1] == {"action": action, "revision": revision + 1 + index}
            assert len(commands) == 4
    finally:
        page.close()
