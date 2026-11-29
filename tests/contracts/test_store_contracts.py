"""CONTRACT-01…10: consumer-driven контракты store API Medusa v2 (сборка 2.13.6).

Каждый тест сверяет фактический ответ ``https://test-api.tamir.rs/store/**``
со схемой из ``schemas.py`` — код статуса, точный набор корневых ключей и
типы полей, на которые опирается витрина. Схемы описаны по замерам стенда;
находки оформлены как закреплённые факты, а не как исправления продукта
(принцип «не чиним продукт» — раздел 16 TEST-PLAN).

Закреплённые особенности сборки 2.13.6 (проверяются отдельными утверждениями):

* ``POST /store/carts`` отвечает ``200``, а не ``201``;
* ``GET /store/carts`` и вложенный ``/store/collections/{id}/products`` не
  существуют и отдают HTML-404 ``Cannot GET`` (не JSON);
* маршруты ``/store/categories*`` и ``/store/variants*`` на сборке не открыты
  (HTML-404) — вариант существует только во вложенности товара, а фильтр
  товаров по коллекции работает через ``/store/products?collection_id=``;
* без ``x-publishable-api-key`` и с невалидным ключом — ``400 not_allowed``.

Единственная мутация пакета — одна помеченная корзина из ``conftest``
(``metadata.qa_run`` с префиксом ``qa-contract-``); в store API корзины не
удаляются, поэтому она одна на сессию.
"""

from __future__ import annotations

import requests

import pytest

from qa.http import PUBLISHABLE_KEY_HEADER

from tests.contracts.schemas import (
    ApiError,
    CartRoot,
    CollectionList,
    ProductList,
    ProductRoot,
    RegionList,
    RegionRoot,
    ShippingOptionList,
)

pytestmark = [pytest.mark.contract]

#: Синтаксически верные, но заведомо несуществующие идентификаторы.
FAKE_COLLECTION_ID = "col_0000000000000000000000000"
FAKE_PRODUCT_ID = "prod_0000000000000000000000000"


def _json(response: requests.Response) -> dict:
    """Тело JSON с внятной ошибкой: контракт ждёт именно JSON."""
    try:
        return response.json()
    except ValueError:
        pytest.fail(
            f"{response.request.method} {response.url}: ответ не JSON "
            f"(status={response.status_code}, content-type="
            f"{response.headers.get('content-type')!r})"
        )


def _assert_html404(response: requests.Response, route: str) -> None:
    """Маршрута нет на сборке: Express отдаёт HTML «Cannot GET», не JSON."""
    assert response.status_code == 404, f"{route}: ждали 404, {response.status_code}"
    content_type = response.headers.get("content-type", "")
    assert content_type.startswith("text/html"), (
        f"{route}: маршрут перевёл ошибку в JSON ({content_type!r}) — "
        f"схему ответа нужно добавлять в контракты"
    )
    assert "Cannot GET" in response.text, f"{route}: неожиданный текст 404"


# --- 01: регионы ---------------------------------------------------------------


def test_contract_01_regions_list(store_http, contract_region_id):
    """CONTRACT-01: список регионов — обёртка ``regions/count/offset/limit``.

    Витрина выбирает регион по ``countries[].iso_2`` и берёт валюту из
    ``currency_code``; список не должен быть пустым.
    """
    resp = store_http.get("/store/regions")
    assert resp.status_code == 200
    body = _json(resp)
    assert set(body) == {"regions", "count", "offset", "limit"}

    parsed = RegionList.model_validate(body)
    assert parsed.regions, "на стенде нет ни одного региона"
    assert parsed.offset == 0 and parsed.limit == 50  # лимит по умолчанию
    assert parsed.count == len(parsed.regions)

    target = next((r for r in parsed.regions if r.id == contract_region_id), None)
    assert target is not None, f"регион {contract_region_id} пропал из списка"
    assert target.countries, f"у региона {target.id} нет стран"
    assert target.currency_code == target.currency_code.lower()

    single = store_http.get(f"/store/regions/{contract_region_id}")
    assert single.status_code == 200
    detail = _json(single)
    assert set(detail) == {"region"}
    region = RegionRoot.model_validate(detail).region
    assert region.id == target.id
    assert region.currency_code == target.currency_code


# --- 02: список товаров --------------------------------------------------------


def test_contract_02_products_list(store_http):
    """CONTRACT-02: листинг — ``products`` + пагинация, у товара id/title/handle."""
    resp = store_http.get("/store/products", params={"limit": "5"})
    assert resp.status_code == 200
    body = _json(resp)
    assert set(body) == {"products", "count", "offset", "limit"}

    parsed = ProductList.model_validate(body)
    assert parsed.products, "каталог пуст"
    assert parsed.offset == 0 and parsed.limit == 5
    assert len(parsed.products) <= 5 <= parsed.count

    for product in parsed.products:
        assert product.id.startswith("prod_")
        assert product.title.strip()
        assert product.handle
        assert "variants" in product.model_fields_set, "у товара нет ключа variants"

    default = ProductList.model_validate(_json(store_http.get("/store/products")))
    assert default.limit == 50  # дефолтный лимит листинга


# --- 03: один товар ------------------------------------------------------------


def test_contract_03_product_by_id(store_http, contract_region_id):
    """CONTRACT-03: товар по id; ``fields=`` включает ``status`` и ``calculated_price``.

    Витрина на PDP просит ``fields=`` с вариантами и ``calculated_price`` —
    без ``fields=`` ценовой набор не приходит (раздел 13 TEST-PLAN).
    Несуществующий id — JSON ``404 not_found``.
    """
    listed = _json(store_http.get("/store/products", params={"limit": "1"}))
    product_id = listed["products"][0]["id"]

    resp = store_http.get(f"/store/products/{product_id}")
    assert resp.status_code == 200
    body = _json(resp)
    assert set(body) == {"product"}
    product = ProductRoot.model_validate(body).product
    assert product.id == product_id
    assert product.variants, f"у товара {product_id} нет вариантов"
    for variant in product.variants:
        assert variant.id.startswith("variant_")
        assert variant.calculated_price is None  # без fields= цен нет

    detail = store_http.get(
        f"/store/products/{product_id}",
        params={
            "fields": "id,title,status,variants.id,variants.title,variants.sku,"
            "variants.calculated_price",
            "region_id": contract_region_id,
        },
    )
    assert detail.status_code == 200
    priced = ProductRoot.model_validate(_json(detail)).product
    assert priced.status == "published"
    assert priced.variants
    for variant in priced.variants:
        price = variant.calculated_price
        assert price is not None, f"у варианта {variant.id} нет calculated_price"
        assert isinstance(price.calculated_amount, (int, float))
        assert price.currency_code == price.currency_code.lower()

    missing = store_http.get(f"/store/products/{FAKE_PRODUCT_ID}")
    assert missing.status_code == 404
    error = ApiError.model_validate(_json(missing))
    assert error.type == "not_found"
    assert "was not found" in (error.message or "")


# --- 04: коллекции --------------------------------------------------------------


def test_contract_04_collections_list(store_http):
    """CONTRACT-04: список коллекций — обёртка ``collections/count/offset/limit``.

    На стенде коллекции пусты (``count: 0``, лимит 10) и у товаров
    ``collection_id: null`` — контракт закрепляет форму ответа, а не данные:
    когда коллекции заведут, тест проверит их схему без правок.
    """
    resp = store_http.get("/store/collections")
    assert resp.status_code == 200
    body = _json(resp)
    assert set(body) == {"collections", "count", "offset", "limit"}

    parsed = CollectionList.model_validate(body)
    assert parsed.offset == 0 and parsed.limit == 10  # дефолтный лимит коллекций
    assert parsed.count == len(parsed.collections)
    for collection in parsed.collections:
        assert collection.id.startswith("col_")


# --- 05: коллекция и её товары ----------------------------------------------------


def test_contract_05_collection_products(store_http):
    """CONTRACT-05: товары коллекции — фильтр ``collection_id`` жив, вложенного
    маршрута ``/store/collections/{id}/products`` на сборке нет.

    Закреплённые факты 2.13.6: ``/store/collections/{id}`` — маршрут есть
    (JSON ``404 not_found`` для несуществующего id), ``/store/products``
    фильтруется по ``collection_id`` (200 и пустой список для неизвестной
    коллекции), а ``/store/collections/{id}/products`` — HTML ``404 Cannot GET``.
    Если на апгрейде Medusa вложенный маршрут появится с JSON-ответом, тест
    покраснеет и потребует новую схему.
    """
    route = store_http.get(f"/store/collections/{FAKE_COLLECTION_ID}")
    assert route.status_code == 404
    error = ApiError.model_validate(_json(route))
    assert error.type == "not_found"

    filtered = store_http.get(
        "/store/products", params={"collection_id": FAKE_COLLECTION_ID}
    )
    assert filtered.status_code == 200
    body = _json(filtered)
    assert set(body) == {"products", "count", "offset", "limit"}
    parsed = ProductList.model_validate(body)
    assert parsed.count == 0 and parsed.products == []

    nested = store_http.get(f"/store/collections/{FAKE_COLLECTION_ID}/products")
    _assert_html404(nested, "GET /store/collections/{id}/products")


# --- 06: дерево категорий ------------------------------------------------------------


def test_contract_06_categories_routes_absent(store_http):
    """CONTRACT-06: дерево категорий на сборке 2.13.6 не открыто.

    ``/store/categories``, ``/store/categories/level/0`` и
    ``/store/categories/level/1`` отдают HTML ``404 Cannot GET`` — модуль
    категорий витрина сейчас не использует. Тест — сторож апгрейда: как только
    Medusa начнёт отдавать JSON, утверждение о content-type покраснеет и
    потребует включить ``Category``-схему (она уже заготовлена в ``schemas.py``)
    в контракт.
    """
    for route in ("/store/categories", "/store/categories/level/0",
                  "/store/categories/level/1"):
        _assert_html404(store_http.get(route), f"GET {route}")


# --- 07: варианты ---------------------------------------------------------------------


def test_contract_07_variants_nested_only(store_http, contract_region_id):
    """CONTRACT-07: вариант существует только во вложенности товара.

    ``GET /store/variants`` и ``GET /store/variants/{id}`` на 2.13.6 — HTML
    ``404 Cannot GET``. Рабочий контракт варианта: ``product.variants[]`` +
    ``calculated_price`` через ``fields=``; витрина берёт id варианта для
    добавления в корзину именно оттуда.
    """
    _assert_html404(store_http.get("/store/variants"), "GET /store/variants")

    listed = _json(store_http.get("/store/products", params={"limit": "1"}))
    product = listed["products"][0]
    variant_id = product["variants"][0]["id"]
    _assert_html404(
        store_http.get(f"/store/variants/{variant_id}"),
        f"GET /store/variants/{variant_id}",
    )

    detail = store_http.get(
        f"/store/products/{product['id']}",
        params={
            "fields": "id,title,variants.id,variants.title,variants.sku,"
            "variants.calculated_price",
            "region_id": contract_region_id,
        },
    )
    assert detail.status_code == 200
    priced = ProductRoot.model_validate(_json(detail)).product
    assert priced.variants, "у товара исчезли варианты"
    for variant in priced.variants:
        assert variant.id.startswith("variant_")
        assert variant.calculated_price is not None
    assert variant_id in {v.id for v in priced.variants}


# --- 08: варианты доставки ---------------------------------------------------------------


def test_contract_08_shipping_options(store_http, contract_cart_response):
    """CONTRACT-08: ``/store/shipping-options`` требует ``cart_id``.

    Без ``cart_id`` — JSON ``400 invalid_data`` (сообщение про ``cart_id``);
    с корзиной — 200, корневой ключ ровно ``shipping_options`` (пагинации у
    маршрута нет). Имена опций на стенде бывают с ведущим пробелом (« Shipping»,
    TB-46), поэтому контракт требует непустое имя после ``strip()``.
    """
    no_cart = store_http.get("/store/shipping-options")
    assert no_cart.status_code == 400
    error = ApiError.model_validate(_json(no_cart))
    assert error.type == "invalid_data"
    assert "cart_id" in (error.message or "")

    cart_id = _json(contract_cart_response)["cart"]["id"]
    resp = store_http.get("/store/shipping-options", params={"cart_id": cart_id})
    assert resp.status_code == 200
    body = _json(resp)
    assert set(body) == {"shipping_options"}

    parsed = ShippingOptionList.model_validate(body)
    assert parsed.shipping_options, "у корзины нет ни одной опции доставки"
    for option in parsed.shipping_options:
        assert option.id
        assert option.name.strip(), f"у опции {option.id} пустое имя"
        assert option.calculated_price is not None
        assert option.calculated_price.currency_code


# --- 09: корзина ---------------------------------------------------------------------------


def test_contract_09_cart(store_http, contract_cart_response, contract_region_id):
    """CONTRACT-09: создание и чтение корзины.

    ``POST /store/carts`` на 2.13.6 отвечает ``200`` (не ``201``), корневой
    ключ — ``cart``. Созданная корзина уже содержит ``shipping_address`` со
    страной региона и вложенный ``region``; суммы отдаются отдельными ключами.
    ``GET /store/carts`` (список корзин) на сборке недоступен — HTML-404.
    """
    assert contract_cart_response.status_code == 200, (
        f"POST /store/carts ответил {contract_cart_response.status_code} — "
        f"витрина/адаптеры завязаны на 200 этой сборки"
    )
    body = _json(contract_cart_response)
    assert set(body) == {"cart"}
    cart = CartRoot.model_validate(body).cart

    assert cart.region_id == contract_region_id
    assert cart.region is not None
    assert cart.currency_code == cart.region.currency_code
    assert cart.shipping_address is not None
    assert cart.region.countries
    assert cart.shipping_address.country_code == cart.region.countries[0].iso_2
    assert cart.metadata and str(cart.metadata.get("qa_run", "")).startswith(
        "qa-contract-"
    ), "корзина не помечена qa-префиксом из conftest"
    for key in (
        "item_subtotal",
        "item_total",
        "subtotal",
        "total",
        "tax_total",
        "shipping_total",
        "original_total",
    ):
        assert key in body["cart"], f"у корзины нет суммы {key!r}"

    fetched = store_http.get(f"/store/carts/{cart.id}")
    assert fetched.status_code == 200
    root = _json(fetched)
    assert set(root) == {"cart"}
    assert CartRoot.model_validate(root).cart.id == cart.id

    _assert_html404(store_http.get("/store/carts"), "GET /store/carts")


# --- 10: publishable-ключ ----------------------------------------------------------------------


def test_contract_10_publishable_key(store_http):
    """CONTRACT-10: без валидного ``x-publishable-api-key`` store API закрыт.

    Оба негатива закреплены кодом и типом ошибки: без заголовка — ``400
    not_allowed`` с подсказкой про имя заголовка; с невалидным ключом — ``400
    not_allowed`` «A valid publishable key…». Позитивная ветка (ключ из
    окружения) работает во всех остальных контрактах пакета.
    """
    without = store_http.get("/store/regions", publishable_key=False)
    assert without.status_code == 400
    error = ApiError.model_validate(_json(without))
    assert error.type == "not_allowed"
    assert PUBLISHABLE_KEY_HEADER in (error.message or "")

    bogus = store_http.get(
        "/store/products",
        headers={PUBLISHABLE_KEY_HEADER: "pk_bogus_invalid_key"},
    )
    assert bogus.status_code == 400
    error = ApiError.model_validate(_json(bogus))
    assert error.type == "not_allowed"
    assert "valid publishable key" in (error.message or "")

    assert store_http.get("/store/regions").status_code == 200
