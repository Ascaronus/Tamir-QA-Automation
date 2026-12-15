"""Сверка итоговой цены варианта из фида без оформления заказа."""

from decimal import Decimal

import pytest

from qa.product_feed import read_feed, sample

pytestmark = pytest.mark.scenario


def test_feed_price_matches_guest_cart(config, api_client, run_tag, steps):
    """Цена доступного варианта в фиде равна сумме за одну штуку в гостевой корзине Сербии."""
    with steps("Выбрать регион Сербии и доступные SKU", "Валюта RSD, есть варианты в наличии"):
        regions = api_client.client.get("/store/regions?limit=100")
        assert regions.status_code == 200
        matches = [r for r in regions.json()["regions"]
                   if any(c["iso_2"] == "rs" for c in r["countries"])]
        assert len(matches) == 1 and matches[0]["currency_code"] == "rsd"
        offers = read_feed(config.web_url)
        selected = sample({k: v for k, v in offers.items() if v.stock == "in_stock"})
        assert selected, "Для сверки с корзиной нужен хотя бы один SKU в наличии"

    cart_id = api_client.create_cart(matches[0]["id"], run_tag=run_tag)["id"]
    try:
        # По одному варианту за раз, чтобы скидка за комплект не влияла на сравнение.
        for offer in selected:
            with steps(f"Положить одну штуку {offer.variant}", "Сумма с налогом совпадает с ценой в XML"):
                api_client.add_item(cart_id, offer.variant)
                response = api_client.client.get(
                    f"/store/carts/{cart_id}?fields=%2Bitems.total,%2Bitems.variant_id"
                )
                assert response.status_code == 200
                cart = response.json()["cart"]
                assert cart["currency_code"] == "rsd"
                assert len(cart["items"]) == 1
                line = cart["items"][0]
                assert line["variant_id"] == offer.variant and line["quantity"] == 1
                assert Decimal(str(line["total"])) == offer.payable, offer.variant
                api_client.remove_item(cart_id, line["id"])
    finally:
        with steps("Очистить только тестовую корзину", "Нет позиций и резерва"):
            api_client.remove_all_items(cart_id)
            assert api_client.get_cart(cart_id)["items"] == []
