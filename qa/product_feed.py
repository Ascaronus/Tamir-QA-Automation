"""Контракт публичного фида TAMIR для Сербии и выбор вариантов для сверки."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from qa.http import QaHttpClient

FEED_PATH = "/feeds/products-rs.xml"
G = "{http://base.google.com/ns/1.0}"
STOCK = {"in_stock": "InStock", "out_of_stock": "OutOfStock", "backorder": "BackOrder"}


@dataclass(frozen=True)
class Offer:
    variant: str
    group: str
    title: str
    description: str
    url: str
    image: str
    stock: str
    price: Decimal
    sale: Decimal | None

    @property
    def payable(self) -> Decimal:
        return self.sale if self.sale is not None else self.price


def _field(node: ET.Element, key: str, *, optional: bool = False) -> str:
    fields = node.findall(G + key)
    if optional and not fields:
        return ""
    assert len(fields) == 1, f"Ожидалось одно поле g:{key}, получено {len(fields)}"
    value = (fields[0].text or "").strip()
    assert value and not len(fields[0]), f"Некорректное поле g:{key}"
    return value


def _text(item: ET.Element, key: str, limit: int) -> str:
    structured = item.findall(G + "structured_" + key)
    if structured:
        assert len(structured) == 1 and item.find(G + key) is None, key
        assert _field(structured[0], "digital_source_type") == "trained_algorithmic_media"
        value = _field(structured[0], "content")
    else:
        value = _field(item, key)
    assert len(value) <= limit, key
    assert re.search(r"[a-zA-ZčćžšđČĆŽŠĐ]", value) and not re.search(r"[Ѐ-ӿ一-鿿]", value), key
    return value


def _amount(raw: str) -> Decimal:
    assert re.fullmatch(r"[0-9]+\.[0-9]{2} RSD", raw), raw
    amount = Decimal(raw.split()[0])
    assert amount > 0, raw
    return amount


def _date(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.tzinfo, value
    return parsed


def _offer(item: ET.Element, variant: str, origin: str) -> Offer:
    assert re.fullmatch(r"[a-zA-Z0-9_-]{1,50}", variant), variant
    link = _field(item, "link")
    prefix = origin + "/rs/products/"
    path, _, query = link.partition("?")
    assert path.startswith(prefix) and query == "v_id=" + variant, link
    handle = unquote(path[len(prefix):])
    assert handle and handle not in {".", ".."} and not any(c in handle for c in "/\\?#"), link
    group = _field(item, "item_group_id", optional=True)
    if group:
        assert re.fullmatch(r"[a-zA-Z0-9_-]{1,50}", group) and group != variant
    assert _field(item, "condition") == "new"
    assert len(_field(item, "brand")) <= 100
    stock = _field(item, "availability")
    assert stock in STOCK, stock
    if stock == "backorder":
        _date(_field(item, "availability_date"))

    price = _amount(_field(item, "price"))
    discount = _field(item, "sale_price", optional=True)
    sale = _amount(discount) if discount else None
    assert sale is None or sale < price, (sale, price)
    window = _field(item, "sale_price_effective_date", optional=True)
    if window:
        start, end = window.split("/")
        assert sale is not None and _date(start) < _date(end), window

    gtin = _field(item, "gtin", optional=True)
    if gtin:
        assert re.fullmatch(r"(?:[0-9]{8}|[0-9]{12,14})", gtin) and int(gtin)
        assert sum(int(n) * (3 if i % 2 else 1) for i, n in enumerate(reversed(gtin))) % 10 == 0, gtin
        assert _field(item, "identifier_exists", optional=True) != "no"

    image = _field(item, "image_link")
    images = [image] + [(e.text or "").strip() for e in item.findall(G + "additional_image_link")]
    assert len(images) == len(set(images)) <= 11, "Повтор или превышен лимит изображений"
    for src in images:
        parsed = urlsplit(src)
        assert parsed.scheme == "https" and parsed.hostname and parsed.username is None, src
    return Offer(variant, group, _text(item, "title", 150), _text(item, "description", 5000),
                 link, image, stock, price, sale)


def parse_feed(content: bytes, origin: str) -> dict[str, Offer]:
    xml = content.decode("utf-8")
    assert "<!DOCTYPE" not in xml, "DTD в товарном фиде"
    root = ET.fromstring(xml)
    assert root.tag == "rss" and root.get("version") == "2.0"
    channels = root.findall("channel")
    assert len(channels) == 1
    channel = channels[0]
    assert channel.findtext("link") == origin + "/rs"
    for key in ("title", "description"):
        assert (channel.findtext(key) or "").strip(), key
    result = {}
    groups = {}
    models = {}
    for item in channel.findall("item"):
        variant = _field(item, "id")
        assert variant not in result, f"Повтор g:id {variant}"
        try:
            offer = _offer(item, variant, origin)
            model = offer.url.partition("?")[0]
            if model in groups:
                assert offer.group and groups[model] == offer.group, "Разные или пустые группы модели"
            if offer.group:
                assert models.setdefault(offer.group, model) == model, "Разные модели в одной группе"
            groups[model] = offer.group
            result[variant] = offer
        except (AssertionError, ValueError) as error:
            raise AssertionError(f"{variant}: {error}") from error
    assert result, "В фиде нет вариантов"
    return result


def read_feed(origin: str, *, english: bool = False) -> dict[str, Offer]:
    with QaHttpClient(origin) as web:
        if english:
            web.session.cookies.set("store_locale", "en")
            web.session.headers["Accept-Language"] = "en"
        response = web.get(FEED_PATH, publishable_key=False, allow_redirects=False)
        mime = response.headers.get("Content-Type", "").lower()
        assert response.status_code == 200 and mime.split(";")[0] == "application/xml", (
            FEED_PATH, response.status_code, mime
        )
        assert "no-store" in response.headers.get("Cache-Control", "").lower()
        return parse_feed(response.content, origin)


def sample(offers: dict[str, Offer], limit: int = 5) -> list[Offer]:
    """Сначала скидка, особые остатки и два варианта одной модели, если они есть."""
    rows = sorted(offers.values(), key=lambda o: o.variant)
    selected = []
    for subset in ([o for o in rows if o.sale], [o for o in rows if o.stock != "in_stock"]):
        selected.extend(subset[:1])
    groups = {}
    for row in rows:
        if row.group:
            if row.group in groups:
                selected.extend([groups[row.group], row])
                break
            groups[row.group] = row
    return list(dict.fromkeys(selected + rows))[:limit]
