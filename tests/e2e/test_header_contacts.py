"""TB-75, E2E-40. Общие контакты на витрине, адаптивность и вход покупателя."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Page, expect

from qa.ui import (
    ACCOUNT_TRIGGER, HEADER_ACTIONS, HEADER_BRAND, HEADER_CATEGORIES,
    HEADER_CONTACT_LABEL, HEADER_CONTACTS, HEADER_LOCALE, HEADER_MESSENGERS, HEADER_PHONE,
    HEADER_WISHLIST_LINK, SHOP_HEADER, STORE_FOOTER, Storefront,
)

pytestmark = pytest.mark.e2e

MESSENGERS = {
    "Viber": "viber://chat?number=%2B381638854907",
    "WhatsApp": "https://wa.me/381638854907",
    "Telegram @giper_srb": "https://t.me/giper_srb",
}
LABELS = {"sr": "Kontaktirajte nas", "en": "Contact us"}
# Границы переноса блока на отдельную строку, смены раскладки и размера текста.
WIDTHS = (320, 374, 375, 424, 768, 900, 901, 1024, 1149, 1150, 1280, 1379, 1380, 1440, 1920)


def _check_contacts(page: Page, locale: str) -> None:
    for selector in (SHOP_HEADER, STORE_FOOTER, HEADER_CONTACTS):
        expect(page.locator(selector)).to_have_count(1)
        expect(page.locator(selector)).to_be_visible()
    expect(page.locator(HEADER_CONTACT_LABEL)).to_have_text(LABELS[locale])
    expect(page.locator(HEADER_PHONE)).to_have_attribute("href", "tel:+381638854907")
    expect(page.locator(HEADER_PHONE)).to_have_text("+381 63 885 4907")
    block = page.locator(HEADER_CONTACTS)
    expect(block.locator("a")).to_have_count(4)
    expect(block).not_to_contain_text("@")
    expect(page.locator(HEADER_MESSENGERS)).to_have_count(len(MESSENGERS))
    for name, href in MESSENGERS.items():
        link = block.get_by_role("link", name=name, exact=True)
        expect(link).to_have_attribute("href", href)
        icon = link.get_by_role("img", name=name, exact=True)
        expect(icon).to_be_visible()
        # Проверяем реальную загрузку SVG. Переходы во внешние приложения не нужны.
        icon.evaluate("img => img.decode()")
        assert icon.evaluate("img => img.naturalWidth > 0"), name


@pytest.mark.parametrize("locale, paths", [
    ("sr", ("/rs", "/rs/catalog", "/rs/korpa", "/rs/nalog/prijava", "/terms")),
    ("en", ("/en", "/en/catalog", "/en/cart", "/en/account/login", "/en/privacy")),
], ids=["sr", "en"])
def test_shared_contacts_across_storefront(page, steps, locale, paths):
    """Общая шапка и подвал на главной, в каталоге, корзине, форме входа и служебных разделах."""
    for path in paths:
        with steps(f"Открыть {path}", f"Одна шапка и подвал, {LABELS[locale]}, телефон и три мессенджера"):
            response = page.goto(path, wait_until="domcontentloaded")
            assert response and response.status == 200, path
            assert urlsplit(page.url).path == path
            _check_contacts(page, locale)


def test_product_and_not_found_contacts(page, steps):
    """Контакты доступны в карточке настоящего товара и на странице 404."""
    shop = Storefront(page)
    with steps("Открыть первый товар каталога", "Карточка содержит все контакты и подвал"):
        shop.goto_catalog()
        href = shop.first_product_card().get_attribute("href")
        assert href and href.startswith("/rs/products/")
        shop.open_product(href)
        _check_contacts(page, "sr")
    with steps("Перейти на отсутствующую страницу", "У страницы 404 та же шапка и подвал"):
        shop.goto("/qa-missing-page-tb75")
        expect(page.get_by_role("heading", name=re.compile(r"^404"))).to_be_visible()
        _check_contacts(page, "sr")


def _bounds(page: Page, width: int) -> dict:
    page.set_viewport_size({"width": width, "height": 900})
    page.evaluate("() => document.fonts.ready")
    return page.evaluate("""selectors => Object.fromEntries(
        Object.entries(selectors).map(([key, selector]) =>
            [key, document.querySelector(selector).getBoundingClientRect().toJSON()])
    )""", {
        "logo": HEADER_BRAND, "contacts": HEADER_CONTACTS, "actions": HEADER_ACTIONS,
        "label": HEADER_CONTACT_LABEL, "phone": HEADER_PHONE, "icons": HEADER_MESSENGERS,
        "categories": HEADER_CATEGORIES, "locale": HEADER_LOCALE,
    })


def _check_layout(boxes: dict, width: int) -> None:
    logo, contacts, actions = (boxes[k] for k in ("logo", "contacts", "actions"))
    for key, rect in boxes.items():
        assert rect["left"] >= -0.5 and rect["right"] <= width + 0.5, (width, key, rect)
    assert boxes["label"]["bottom"] <= boxes["phone"]["top"] + 0.5, width
    assert boxes["phone"]["bottom"] <= boxes["icons"]["top"] + 0.5, width
    if width < 375:
        assert logo["bottom"] <= contacts["top"], width
    else:
        assert logo["right"] <= contacts["left"], width
    if width <= 900:
        assert contacts["bottom"] <= actions["top"] + 0.5, width
    elif width < 1150:
        assert actions["bottom"] <= contacts["top"], width
        assert contacts["bottom"] < boxes["categories"]["top"], width
    else:
        assert contacts["right"] <= actions["left"], width
    # При общей горизонтальной оси измеряем реальное смещение центра, без привязки к CSS-свойству.
    if 375 <= width <= 900 or width >= 1150:
        offset = contacts["y"] + contacts["height"] / 2 - logo["y"] - logo["height"] / 2
        assert offset == pytest.approx(2 * 96 / 25.4, abs=1), (width, offset)


def test_contacts_responsive_layout(page, steps):
    """Шапка без перекрытий на 320–1920 px, блок контактов опущен на 2 мм."""
    with steps("Открыть витрину как гость", "Контакты и логотип видны, избранное скрыто"):
        Storefront(page).goto("/rs")
        _check_contacts(page, "sr")
        expect(page.locator(HEADER_WISHLIST_LINK)).to_have_count(0)
    with steps("Изменить ширину окна на границах раскладок", "Контакты не перекрывают логотип и меню"):
        for width in WIDTHS:
            boxes = _bounds(page, width)
            _check_layout(boxes, width)
            if width >= 1380:
                # После входа меню расширяется влево, позицию контактов проверяем отдельно.
                contacts = boxes["contacts"]
                assert contacts["left"] - boxes["logo"]["right"] < boxes["locale"]["left"] - contacts["right"], width


def test_contacts_stable_with_wishlist(page, logged_in_page, steps):
    """Появление избранного после входа не смещает логотип и контакты."""
    # Отдельная вкладка в уже авторизованном контексте сохраняет размеры общей страницы.
    member = logged_in_page.context.new_page()
    try:
        with steps("Открыть главную гостем и покупателем", "Только покупатель видит избранное"):
            for view in (page, member):
                Storefront(view).goto("/rs")
                expect(view.locator(ACCOUNT_TRIGGER)).to_be_enabled(timeout=20_000)
                _check_contacts(view, "sr")
            expect(page.locator(HEADER_WISHLIST_LINK)).to_have_count(0)
            expect(member.locator(HEADER_WISHLIST_LINK)).to_be_visible()
        with steps("Сравнить шапку при одинаковой ширине", "Разница координат не превышает одного пикселя"):
            for width in (320, 390, 768, 1024, 1150, 1440, 1920):
                guest, signed = _bounds(page, width), _bounds(member, width)
                _check_layout(signed, width)
                for part in ("logo", "contacts"):
                    for axis in ("x", "y"):
                        assert signed[part][axis] == pytest.approx(guest[part][axis], abs=1), (width, part, axis)
    finally:
        member.close()
