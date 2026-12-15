"""Офлайн-проверки фида на данных, которых сегодня может не быть на стенде."""

from decimal import Decimal
from xml.etree import ElementTree as ET

import pytest

from qa.product_feed import parse_feed, sample

pytestmark = pytest.mark.unit

SITE = "https://test.tamir.rs"
ITEM = f"""<item>
  <g:id>variant_1</g:id><g:title>Kapa &amp; šal</g:title><g:description>Crna kapa</g:description>
  <g:link>{SITE}/rs/products/kapa?v_id=variant_1</g:link>
  <g:image_link>https://test-api.tamir.rs/static/kapa.jpg</g:image_link>
  <g:price>1290.00 RSD</g:price><g:availability>in_stock</g:availability>
  <g:condition>new</g:condition><g:brand>TAMIR</g:brand>
</item>"""


def _feed(*items):
    return f"""<rss version="2.0" xmlns:g="http://base.google.com/ns/1.0"><channel>
    <title>TAMIR</title><link>{SITE}/rs</link><description>Srbija</description>
    {''.join(items)}</channel></rss>""".encode()


def _variant(n, extra=""):
    return ITEM.replace("variant_1", f"variant_{n}").replace("</item>", extra + "</item>")


def test_structured_text_sale_and_backorder():
    """Структурированное название, цена со скидкой, GTIN с нулём и дата предзаказа корректны."""
    item = _variant(1, """
      <g:structured_title><g:digital_source_type>trained_algorithmic_media</g:digital_source_type>
      <g:content>Kapa &amp; šal</g:content></g:structured_title>
      <g:gtin>036000291452</g:gtin><g:sale_price>990.50 RSD</g:sale_price>
      <g:sale_price_effective_date>2026-12-01T00:00:00Z/2026-12-31T23:59:59Z</g:sale_price_effective_date>
      <g:availability_date>2027-01-02T00:00:00Z</g:availability_date>
    """).replace("<g:title>Kapa &amp; šal</g:title>", "").replace("in_stock", "backorder")
    offer = parse_feed(_feed(item), SITE)["variant_1"]
    assert offer.title == "Kapa & šal" and offer.stock == "backorder"
    assert offer.price == Decimal("1290.00") and offer.payable == Decimal("990.50")


def test_sample_includes_special_cases():
    """В выборку попадают скидка, отсутствующий товар и оба варианта одной модели."""
    single = [_variant(n).replace("/kapa?", f"/kapa-{n}?") for n in range(1, 7)]
    group = "<g:item_group_id>prod_1</g:item_group_id>"
    offers = parse_feed(_feed(
        *single, _variant(7, group), _variant(8, group),
        _variant(9, "<g:sale_price>890.00 RSD</g:sale_price>").replace("/kapa?", "/akcija?"),
        _variant(10).replace("/kapa?", "/sal?").replace("in_stock", "out_of_stock"),
    ), SITE)
    chosen = sample(offers)
    assert len(chosen) == 5
    assert {f"variant_{n}" for n in range(7, 11)} <= {o.variant for o in chosen}


@pytest.mark.parametrize("old,new", [
    ("variant_1</g:id>", "</g:id>"),
    ("v_id=variant_1", "v_id=variant_2"),
    ("v_id=", "id="),
    ("/kapa?", "/%2E%2E?"),
    (SITE, "https://tamir.rs"),
    ("<g:price>1290.00 RSD</g:price>", ""),
    ("1290.00 RSD", "1290.00 EUR"),
    ("1290.00 RSD", "0.00 RSD"),
    ("1290.00 RSD", "1290,00 RSD"),
    ("Crna kapa", "Чёрная шапка"),
    ("in_stock", "available"),
    ("in_stock", "backorder"),
    ("https://test-api", "http://test-api"),
], ids=["id", "variant", "query", "path", "production", "price", "currency", "zero", "decimal",
        "script", "availability", "missing-date", "image"])
def test_invalid_item(old, new):
    """Нарушение контракта обязательных полей предложения обнаруживается при разборе."""
    with pytest.raises(AssertionError):
        parse_feed(_feed(ITEM.replace(old, new)), SITE)


@pytest.mark.parametrize("extra", [
    "<g:price>1290.00 RSD</g:price>",
    "<g:sale_price>1290.00 RSD</g:sale_price>",
    "<g:sale_price>990.00 RSD</g:sale_price>"
    "<g:sale_price_effective_date>2027-01-01T00:00:00Z/2026-01-01T00:00:00Z</g:sale_price_effective_date>",
    "<g:gtin>036000291451</g:gtin>",
    "<g:structured_title><g:content>Kapa</g:content></g:structured_title>",
    "<g:additional_image_link>https://test-api.tamir.rs/static/kapa.jpg</g:additional_image_link>",
], ids=["price", "sale", "window", "checksum", "mixed-text", "duplicate-photo"])
def test_invalid_optional_fields(extra):
    """Ошибки скидки, текста, GTIN и повторяющиеся поля выявляются до перехода на сайт."""
    with pytest.raises(AssertionError, match="variant_1"):
        parse_feed(_feed(_variant(1, extra)), SITE)


@pytest.mark.parametrize("payload", [
    b"<html>404</html>", b"<rss>", _feed(), _feed(ITEM, ITEM), _feed(ITEM, _variant(2)),
    _feed(ITEM).replace(b"base.google.com", b"example.org"),
    b"<!DOCTYPE rss>" + _feed(ITEM),
], ids=["html", "truncated", "empty", "duplicate", "missing-group", "namespace", "doctype"])
def test_invalid_document(payload):
    """HTML, повреждённый или пустой XML, дубли и смешанные варианты отклоняются."""
    with pytest.raises((AssertionError, ET.ParseError)):
        parse_feed(payload, SITE)
