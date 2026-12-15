"""E2E-41. Витрина по прямым ссылкам из Google Merchant Center."""

import json
from decimal import Decimal
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

from qa.product_feed import STOCK, read_feed, sample
from qa.ui import PRODUCT_JSON_LD, PRODUCT_LAYOUT, PRODUCT_PRICE, PRODUCT_TITLE, money_to_number

pytestmark = pytest.mark.e2e


def _check_product(page, offer, site_origin):
    assert page.url == offer.url, offer.variant
    card = page.locator(PRODUCT_LAYOUT)
    expect(card).to_have_attribute("data-chat-variant", offer.variant)
    if offer.group:
        expect(card).to_have_attribute("data-chat-product", offer.group)
    expect(card.locator(PRODUCT_TITLE)).to_be_visible()
    price = card.locator(PRODUCT_PRICE).inner_text()
    assert "RSD" in price and Decimal(str(money_to_number(price))) == offer.payable, (offer.variant, price)

    # На стенде адреса в JSON-LD канонические. По ним не переходим.
    scripts = [json.loads(text) for text in page.locator(PRODUCT_JSON_LD).all_text_contents()]
    products = [doc for doc in scripts if isinstance(doc, dict) and doc.get("@type") == "Product"]
    assert len(products) == 1, offer.variant
    path = urlsplit(offer.url)
    canonical = site_origin + path.path
    urls = {canonical + "?" + path.query}
    if not offer.group:
        urls.add(canonical)
    matches = [row for row in products[0]["offers"] if row["url"] in urls]
    assert len(matches) == 1, offer.variant
    row = matches[0]
    assert row["@type"] == "Offer" and row["priceCurrency"] == "RSD"
    assert Decimal(str(row["price"])) == offer.payable, offer.variant
    assert row["availability"] == "https://schema.org/" + STOCK[offer.stock], offer.variant


def test_feed_links_select_the_advertised_variant(page, config, steps):
    """Ссылка из фида открывает нужный вариант с той же ценой и наличием в JSON-LD."""
    offers = sample(read_feed(config.web_url))
    for offer in offers:
        with steps(f"Открыть ссылку {offer.variant}", "Вариант, цена и разметка соответствуют фиду"):
            response = page.goto(offer.url, wait_until="domcontentloaded")
            assert response and response.status == 200, offer.variant
            _check_product(page, offer, config.site_origin)
    with steps("Обновить последнюю карточку", "Выбранный вариант сохранился"):
        response = page.reload(wait_until="domcontentloaded")
        assert response and response.status == 200
        _check_product(page, offers[-1], config.site_origin)
