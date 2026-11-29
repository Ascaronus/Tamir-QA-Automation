"""Выбор способа доставки в оформлении: что рисует витрина и что попадает в заказ.

Съёмка на ``test.tamir.rs`` (29.11.2026, headless Chromium 1440x900, sr-RS,
согласие ``tamir_consent_v1=accepted``). Всё, что asserts ниже, — реальное поведение
стенда (Medusa 2.13.6), а не идеальный контракт; кандидаты в баги перечислены в
докстрингах тестов и отделены от проверок.

Замерено этим же тестом-зондом:

* после первого шага («Potvrdi adresu i prikaži dostavu») витрина рисует ровно два
  способа в ``div.checkout-delivery-methods``: каждый — ``<label>`` с
  ``input[name=shipping]`` и ``<span>`` подписи:
  ``Lično preuzimanje — 0,00 RSD`` (``so_01M2T3C1BRF93DMP9M2JW3FC1S``, выбран по
  умолчанию) и ``Dostava — 0,00 RSD`` (``so_01M2T3HWWFBA5AQ38R6XK7JJH3``);
* ``GET /store/shipping-options?cart_id=`` отдаёт те же два id, но имена из Medusa
  другие: ``Store Pickup`` и ``" Shipping"``. КАНДИДАТ В БАГИ: у второго способа в
  конфигурации стенда имя с ведущим пробелом;
* КАНДИДАТ В БАГИ: подписи витрины не совпадают с именами API, то есть сверять
  выбор человека с ``shipping_methods`` можно только по ``id``;
* КАНДИДАТ В БАГИ: ``input[name=shipping]`` не переключается ни сырым кликом, ни
  ``Locator.check()`` — Playwright падает с ``Clicking the checkbox did not change
  its state``. Работает клик по обёртке ``<label>`` и переключение с клавиатуры,
  поэтому тест выбирает доставку кликом по ``<label>``;
* КАНДИДАТ В БАГИ: оба способа стоят ``0`` (``amount = 0``, ``price_type = flat``),
  поэтому выбор доставки ни на цену, ни на ``total`` корзины не влияет — и в
  подтверждении, и в заказе доставка остаётся ``0,00``.
"""

from __future__ import annotations

import re
import secrets
import time

import allure
import pytest

from qa.medusa_admin import MedusaAdminClient
from qa.medusa_store import MedusaStoreClient, unwrap
from qa.ui import (
    CHECKOUT_SHIPPING,
    CHECKOUT_SUBMIT,
    CONSENT_COOKIE_NAME,
    CONFIRMED_RE,
    Storefront,
)

pytestmark = [pytest.mark.e2e, pytest.mark.checkout]

#: ``shipping_option_id`` отдаётся и корзине, и заказу — но только когда его явно
#: просят в ``fields=`` (проверено зондом: заказ по ``ORDER_FIELDS`` из qa/medusa_store
#: даёт лишь ``shipping_methods.id``/``amount``).
SHIPPING_FIELDS = (
    "id,display_id,email,shipping_option_id,shipping_total,item_subtotal,subtotal,total,"
    "shipping_methods.id,shipping_methods.amount,shipping_methods.shipping_option_id"
)

# подписи витрины, зафиксированные стэндом (не переводятся и не подгоняются)
LABEL_PICKUP = "Lično preuzimanje"
LABEL_COURIER = "Dostava"

# получатель как в E2E-1/E2E-35: почта своя, одноразовая
DELIVERY_BUYER = {
    "firstName": "QA",
    "lastName": "Delivery",
    "phone": "+381643210987",
    "address1": "Knez Mihailova 5",
    "postalCode": "11000",
    "city": "Beograd",
}

# гостевые корзины модуля (живут в localStorage страницы) — на случай обрыва теста
_LEFTOVER_CARTS: list[str] = []

# хэндлы, уже занятые корзинами этого модуля: почти у всех вариантов остаток 1,
# резерв снятого не до конца заказа держит остаток до конца модуля
_USED_HANDLES: list[str] = []

_PRODUCT_FIELDS = (
    "id,handle,title,variants.id,variants.title,variants.manage_inventory,"
    "variants.allow_backorder,+variants.inventory_quantity"
)


@allure.epic("Оформление заказа")
def _desktop_context(browser, base_url: str):
    """Десктопный контекст оформления: 1440x900, sr-RS, согласие принято заранее."""
    return browser.new_context(
        locale="sr-RS",
        viewport={"width": 1440, "height": 900},
        base_url=base_url,
        storage_state={
            "cookies": [
                {"name": CONSENT_COOKIE_NAME, "value": "accepted", "url": base_url}
            ],
            "origins": [],
        },
    )


def _watch(page) -> list[str]:
    """JS-ошибки страницы: бандл оформления не должен падать на переключении."""
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    return errors


def _candidate_handles(api_client: MedusaStoreClient, need: int = 1) -> list[str]:
    """Хэндлы товаров стенда с остатком варианта не меньше ``need``, в порядке API.

    Как в ``test_mobile``/``test_cart_quantity``: почти у всех вариантов остаток 1,
    а резерв незавершённой корзины держит его до конца модуля — поэтому каждый тест
    берёт первый не занятый модулем хэндл, и ``_go_to_delivery_step`` умеет
    откатиться на следующий кандидат.
    """
    body = api_client._get(f"/store/products?limit=50&country_code=rs&fields={_PRODUCT_FIELDS}")
    handles: list[str] = []
    for product in body.get("products") or []:
        handle = product.get("handle") or ""
        if not handle:
            continue
        for variant in product.get("variants") or []:
            stock = variant.get("inventory_quantity")
            if stock is not None and stock >= need:
                handles.append(handle)
                break
    return handles


def _buyer_email() -> str:
    """Одноразовая почта гостевого заказа в формате ``qa-e2e-*``, который знает уборка."""
    return f"qa-e2e-del-{secrets.token_hex(4)}@example.com"


@pytest.fixture(scope="module", autouse=True)
def _cleanup_guest_carts(api_client: MedusaStoreClient):
    """Снимает резерв товара у корзин, оставшихся от незавершённого заказа модуля."""
    yield
    for cart_id in _LEFTOVER_CARTS:
        try:
            api_client.remove_all_items(cart_id)
        except Exception:  # noqa: BLE001 — корзина могла уйти в заказ; уборка не роняет тест
            pass


def _cancel_own_order(admin_client: MedusaAdminClient, order_id: str) -> None:
    """Отменяет только что созданный заказ; неспособность отменить — печать, не провал."""
    if not order_id:
        return
    try:
        if admin_client.cancel_order(order_id):
            print(f"E2E-37: тестовый заказ {order_id} отменён")
        else:
            print(f"E2E-37: НЕ удалось отменить заказ {order_id}: {admin_client.last_error}")
    except Exception as exc:  # noqa: BLE001 — уборка не должна перекрывать результат теста
        print(f"E2E-37: отмена заказа {order_id} не выполнена: {exc}")


def _ui_options(page) -> list[dict]:
    """Способы доставки в DOM: значение ``input``, подпись ``<label>`` и ``checked``.

    Подпись делится витриной на «название — цена» (цена через ``&nbsp;`` перед RSD),
    поэтому ``label``/``price_text`` разбираются из ``text``.
    """
    return page.evaluate(
        """() => [...document.querySelectorAll('input[name=shipping]')].map((r, i) => {
          const label = r.closest('label');
          const text = ((label && label.innerText) || '').replace(/\\u00a0/g, ' ').replace(/\\s+/g, ' ').trim();
          const box = label ? label.getBoundingClientRect() : null;
          return {
            index: i,
            value: r.value,
            checked: r.checked,
            text,
            label: text.split('—')[0].trim(),
            price_text: text.includes('—') ? text.split('—').slice(1).join('—').trim() : '',
            visible: !!r.offsetParent && !!box && box.width > 0 && box.height > 0,
          };
        })"""
    )


def _label_price(text: str) -> int | None:
    """Цену подписи витрины («0,00 RSD») в копейках; ``None`` — если не читается."""
    match = re.search(r"(\d{1,3}(?:\.\d{3})*,\d{2})", text or "")
    if not match:
        return None
    return int(match.group(1).replace(".", "").replace(",", ""))


def _shipping_state(api_client: MedusaStoreClient, kind: str, ident: str) -> dict:
    """Выбранная доставка корзины/заказа: ``shipping_option_id`` + ``shipping_methods``."""
    body = api_client._get(f"/store/{kind}s/{ident}?fields={SHIPPING_FIELDS}")
    return unwrap(body, kind)


def _go_to_delivery_step(shop: Storefront, candidates: list[str], buyer: dict) -> str:
    """Каталог → PDP → корзина → оформление → адрес → блок способов доставки.

    Берёт первый хэндл, ещё не занятый корзинами этого модуля. Количество не
    выставляет: витрина рисует счётчик PDP ``#product-quantity`` с ``disabled``
    (замерено на стэнде), а во всех проходящих тестах репозитория позицию добавляют
    ``add_to_cart()`` без количества. Если позиция не появилась или добавление
    упало — остаток, скорее всего, обнулил чужой резерв, и берём следующего
    кандидата.

    Возвращает id корзины, в котором поселилась позиция (его же видит витрина).
    """
    failures: list[str] = []
    for handle in candidates:
        if handle in _USED_HANDLES:
            continue
        try:
            shop.goto_catalog()
            shop.open_product(f"/rs/products/{handle}")
            shop.add_to_cart()
            shop.goto_cart()
            if not shop.wait_until(lambda: shop.cart_line_count() > 0, 20.0):
                failures.append(f"{handle}: витрина не показала позицию в корзине")
                continue
            cart_id = shop.cart_id() or ""
            if not cart_id:
                failures.append(f"{handle}: витрина не оставила id корзины в localStorage")
                continue
            shop.go_to_checkout()
            shop.set_checkout_details(buyer)
            shop.prepare_delivery()
            _USED_HANDLES.append(handle)
            return cart_id
        except Exception as exc:  # noqa: BLE001 — остаток мог уйти в чужой резерв: ищем другой товар
            failures.append(f"{handle}: {exc}")
    raise AssertionError(f"не удалось добавить в корзину ни один товар стенда: {failures[:6]!r}")


def _wait_cart_option(api_client: MedusaStoreClient, cart_id: str, option_id: str) -> dict:
    """Ждёт, пока корзина стенда покажет выбранный ``shipping_option_id``."""
    state: dict = {}

    def _applied() -> bool:
        nonlocal state
        state = _shipping_state(api_client, "cart", cart_id)
        methods = state.get("shipping_methods") or []
        return any(m.get("shipping_option_id") == option_id for m in methods)

    deadline = time.monotonic() + 20.0
    while True:
        if _applied():
            return state
        if time.monotonic() >= deadline:
            break
        time.sleep(0.4)
    raise AssertionError(f"корзина не приняла доставку {option_id}: {state.get('shipping_methods')!r}")


def _order_id_of(page) -> str:
    return page.url.rstrip("/").split("/")[-1]


@allure.story("Список способов доставки")
@allure.severity(allure.severity_level.CRITICAL)
def test_e2e_37_delivery_options_in_ui_match_shipping_options_api(
    browser, base_url, steps, api_client: MedusaStoreClient
):
    """E2E-37.1. Способы доставки в UI == ``GET /store/shipping-options`` + выбор по умолчанию.

    Замерено на стэнде: блок ``div.checkout-delivery-methods`` появляется только после
    первого шага («Potvrdi adresu i prikaži dostavu»), в нём ровно два варианта —
    ``Lično preuzimanje — 0,00 RSD`` (отмечен по умолчанию, ``checked``) и
    ``Dostava — 0,00 RSD``. Их ``input[name=shipping][value]`` — ровно те же id, что
    отдаёт ``GET /store/shipping-options?cart_id=`` (``so_01M2T3C1BRF93DMP9M2JW3FC1S``
    и ``so_01M2T3HWWFBA5AQ38R6XK7JJH3``), у обоих ``amount = 0``/``price_type = flat``.
    Отмеченный по умолчанию способ уже записан в корзину:
    ``shipping_methods[0].shipping_option_id == so_01M2T3C1BRF93DMP9M2JW3FC1S``.

    КАНДИДАТ В БАГИ (факт, не падение): имена из API — ``Store Pickup`` и
    ``" Shipping"`` (со вторым, ведущим пробелом), а витрина рисует свои подписи
    «Lično preuzimanje»/«Dostava», поэтому подпись и имя API не сверяются.
    """
    candidates = _candidate_handles(api_client)
    if not candidates:
        pytest.skip("на стенде нет товаров с остатком >= 1 — оформлять нечего")

    context = _desktop_context(browser, base_url)
    page = context.new_page()
    shop = Storefront(page)
    errors = _watch(page)
    cart_id = ""
    try:
        with steps("Дойти до блока доставки", "появились input[name=shipping]"):
            cart_id = _go_to_delivery_step(shop, candidates, {**DELIVERY_BUYER, "email": _buyer_email()})
            _LEFTOVER_CARTS.append(cart_id)
            assert page.locator(CHECKOUT_SHIPPING).count() > 0, (
                f"способы доставки не появились: {shop.checkout_errors()!r}"
            )

        with steps("Способы в DOM", "два видимых варианта с подписью и ценой"):
            options = _ui_options(page)
            assert len(options) == 2, f"витрина показала {len(options)} способов: {options!r}"
            assert all(o["visible"] for o in options), f"есть невидимый способ: {options!r}"
            assert all(o["value"].startswith("so_") for o in options), (
                f"у input[name=shipping] чужие значения: {[o['value'] for o in options]!r}"
            )
            assert [o["label"] for o in options] == [LABEL_PICKUP, LABEL_COURIER], (
                f"подписи не те: {[o['label'] for o in options]!r}"
            )

        with steps("Тот же список из API", "одинаковые id и цены"):
            api_options = api_client.shipping_options(cart_id)
            assert len(api_options) == len(options), (
                f"UI: {[o['value'] for o in options]!r} vs API: "
                f"{[o.get('id') for o in api_options]!r}"
            )
            assert {o["value"] for o in options} == {str(o.get("id")) for o in api_options}, (
                "id доставки в UI и в GET /store/shipping-options разошлись"
            )
            by_id = {str(o.get("id")): o for o in api_options}
            for option in options:
                amount = (by_id[option["value"]] or {}).get("amount")
                parsed = _label_price(option["price_text"])
                if parsed is not None and amount is not None:
                    assert parsed == int(amount), (
                        f"цена в подписи {option['price_text']!r} != amount={amount} "
                        f"для {option['value']}"
                    )

        with steps("Выбор по умолчанию", "отмечен «Lično preuzimanje» и он же в корзине"):
            checked = [o for o in options if o["checked"]]
            assert len(checked) == 1, f"отмеченных radio: {len(checked)} — {options!r}"
            assert checked[0]["label"] == LABEL_PICKUP, (
                f"по умолчанию отмечен не самовывоз: {checked[0]!r}"
            )
            assert checked[0]["value"] in {str(o.get("id")) for o in api_options}
            cart = _shipping_state(api_client, "cart", cart_id)
            methods = cart.get("shipping_methods") or []
            assert len(methods) == 1, f"в корзине способов доставки: {methods!r}"
            assert methods[0].get("shipping_option_id") == checked[0]["value"], (
                f"корзина выбрала {methods[0].get('shipping_option_id')!r}, "
                f"в UI отмечен {checked[0]['value']!r}"
            )
            # оба способа бесплатны: выбор доставки не меняет деньги корзины
            assert int(cart.get("shipping_total") or 0) == 0, f"shipping_total: {cart!r}"
    finally:
        context.close()
    assert not errors, f"pageerror на шаге доставки: {errors[:3]}"


@allure.story("Переключение способа доставки")
@allure.severity(allure.severity_level.CRITICAL)
def test_e2e_37_click_on_non_default_option_changes_cart_shipping(
    browser, base_url, steps, api_client: MedusaStoreClient
):
    """E2E-37.2. Клик по «Dostava» переключает radio и меняет ``shipping_methods`` корзины.

    Замерено: клик по обёртке ``<label>`` переворачивает ``checked`` у
    ``input[name=shipping]`` и витрина сразу шлёт
    ``POST /store/carts/{id}/shipping-methods`` — в корзине остаётся один способ, его
    ``shipping_option_id`` равен ``so_01M2T3HWWFBA5AQ38R6XK7JJH3`` («Dostava»);
    обратный клик по «Lično preuzimanje» возвращает ``so_01M2T3C1BRF93DMP9M2JW3FC1S``.
    Так как ``amount`` у обоих способов ``0``, ``shipping_total``/``total`` не меняются.

    КАНДИДАТ В БАГИ (факт, не падение): ``input[name=shipping]`` не переключается ни
    сырым кликом, ни ``check()`` — только клик по ``<label>`` или клавиатура, поэтому
    переключение проверяется кликом по ``<label>``.
    """
    candidates = _candidate_handles(api_client)
    if not candidates:
        pytest.skip("на стенде нет товаров с остатком >= 1 — оформлять нечего")

    context = _desktop_context(browser, base_url)
    page = context.new_page()
    shop = Storefront(page)
    errors = _watch(page)
    cart_id = ""
    try:
        with steps("Дойти до блока доставки", "витрина отметила самовывоз"):
            cart_id = _go_to_delivery_step(shop, candidates, {**DELIVERY_BUYER, "email": _buyer_email()})
            _LEFTOVER_CARTS.append(cart_id)
            options = _ui_options(page)
            assert len(options) == 2, f"витрина показала {len(options)} способов: {options!r}"
            default = next((o for o in options if o["checked"]), None)
            assert default and default["label"] == LABEL_PICKUP, f"нет отметки по умолчанию: {options!r}"

        with steps("Клик по «Dostava»", "radio переключился"):
            courier = next(o for o in options if o["label"] == LABEL_COURIER)
            page.locator(f'label:has(input[name=shipping][value="{courier["value"]}"])').first.click()
            assert shop.wait_until(
                lambda: next(
                    (o["checked"] for o in _ui_options(page) if o["value"] == courier["value"]), False
                ),
                10.0,
            ), f"клик по подписи не отметил «Dostava»: {_ui_options(page)!r}"
            still_checked = [o for o in _ui_options(page) if o["checked"]]
            assert len(still_checked) == 1 and still_checked[0]["value"] == courier["value"], (
                f"после клика отмечено: {still_checked!r}"
            )

        with steps("Корзина приняла «Dostava»", "shipping_methods обновился"):
            cart = _wait_cart_option(api_client, cart_id, courier["value"])
            methods = cart.get("shipping_methods") or []
            assert len(methods) == 1, f"в корзине способов доставки: {methods!r}"
            assert methods[0].get("shipping_option_id") == courier["value"], (
                f"корзина выбрала {methods[0].get('shipping_option_id')!r}, ждём {courier['value']!r}"
            )

        with steps("Обратный клик", "вернулся самовывоз"):
            page.locator(f'label:has(input[name=shipping][value="{default["value"]}"])').first.click()
            cart = _wait_cart_option(api_client, cart_id, default["value"])
            methods = cart.get("shipping_methods") or []
            assert methods and methods[0].get("shipping_option_id") == default["value"], (
                f"обратный выбор не дошёл до корзины: {methods!r}"
            )
            assert [o["checked"] for o in _ui_options(page)].count(True) == 1, (
                f"radio-группа сломалась: {_ui_options(page)!r}"
            )
    finally:
        context.close()
    assert not errors, f"pageerror на переключении доставки: {errors[:3]}"


@allure.story("Доставка в заказе")
@allure.severity(allure.severity_level.CRITICAL)
def test_e2e_37_guest_order_keeps_delivery_chosen_by_clicks(
    browser, base_url, steps, api_client: MedusaStoreClient, admin_client: MedusaAdminClient
):
    """E2E-37.3. Гость оформляет заказ с выбранной кликом «Dostava» — она же в заказе.

    Единственный заказ прогона (почта ``qa-e2e-del-*``) создаётся кликами человека:
    адрес → «Potvrdi adresu i prikaži dostavu» → клик по подписи «Dostava» →
    «Naruči». Оплата не трогается: витрина заранее отметила COD
    ``Plaćanje pri dostavi`` (``pp_system_default``). Подтверждение
    («Porudžbina je primljena», номер заказа) сверяется с ``GET /store/orders/{id}``:
    ``shipping_methods[0].shipping_option_id`` == выбранный в UI id, а
    ``shipping_total`` — ``0``, потому что оба способа доставки на стэнде бесплатны.

    Заказ отменяется админ-API, незавершённые корзины соседних тестов снимает
    фикстура модуля.
    """
    candidates = _candidate_handles(api_client)
    if not candidates:
        pytest.skip("на стенде нет товаров с остатком >= 1 — оформлять нечего")

    buyer = {**DELIVERY_BUYER, "email": _buyer_email()}
    context = _desktop_context(browser, base_url)
    page = context.new_page()
    shop = Storefront(page)
    errors = _watch(page)
    cart_id = ""
    order_id = ""
    try:
        with steps("Дойти до блока доставки", "витрина отметила самовывоз"):
            cart_id = _go_to_delivery_step(shop, candidates, buyer)
            _LEFTOVER_CARTS.append(cart_id)
            options = _ui_options(page)
            assert len(options) == 2, f"витрина показала {len(options)} способов: {options!r}"
            assert any(o["checked"] for o in options), f"ни один способ не отмечен: {options!r}"

        with steps("Выбрать «Dostava» кликом", "корзина приняла чужой по умолчанию способ"):
            courier = next((o for o in options if o["label"] == LABEL_COURIER), None)
            assert courier, f"в UI нет «{LABEL_COURIER}»: {options!r}"
            assert not courier["checked"], f"«Dostava» уже отмечена: {options!r}"
            page.locator(f'label:has(input[name=shipping][value="{courier["value"]}"])').first.click()
            assert shop.wait_until(
                lambda: next(
                    (o["checked"] for o in _ui_options(page) if o["value"] == courier["value"]), False
                ),
                10.0,
            ), f"клик по подписи не отметил «Dostava»: {_ui_options(page)!r}"
            cart = _wait_cart_option(api_client, cart_id, courier["value"])
            assert int(cart.get("shipping_total") or 0) == 0, (
                f"бесплатная «Dostava» изменила shipping_total: {cart.get('shipping_total')!r}"
            )

        with steps("Оформить заказ", "подтверждение с номером заказа"):
            page.locator(CHECKOUT_SUBMIT).first.click()
            assert shop.wait_until(shop.order_confirmed, 90.0), (
                f"заказ не оформился: {shop.checkout_errors()!r} | url={page.url!r}"
            )
            text = shop.confirmation_text()
            assert CONFIRMED_RE.search(text), f"вместо подтверждения показано: {text!r}"
            assert shop.order_number(), f"в подтверждении нет номера заказа: {text!r}"
            order_id = _order_id_of(page)
            assert order_id.startswith("order_"), f"подтверждение без адреса заказа: {page.url!r}"
            if cart_id in _LEFTOVER_CARTS:
                _LEFTOVER_CARTS.remove(cart_id)  # корзина стала заказом — её убирает отмена

        with steps("Заказ помнит выбранную доставку", "store API == выбор кликом"):
            order = _shipping_state(api_client, "order", order_id)
            assert order.get("email") == buyer["email"], (
                f"в заказе почта {order.get('email')!r}, ждём {buyer['email']!r}"
            )
            methods = order.get("shipping_methods") or []
            assert len(methods) == 1, f"в заказе способов доставки: {methods!r}"
            assert methods[0].get("shipping_option_id") == courier["value"], (
                f"в заказе доставка {methods[0].get('shipping_option_id')!r}, "
                f"в UI выбрана {courier['value']!r}"
            )
            assert int(order.get("shipping_total") or 0) == 0, (
                f"доставка в заказе стоила {order.get('shipping_total')!r}, ждём 0"
            )
    finally:
        context.close()
        _cancel_own_order(admin_client, order_id)
    assert not errors, f"pageerror на пути гостя с выбором доставки: {errors[:3]}"
