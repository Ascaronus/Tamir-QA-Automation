"""Pydantic v2-схемы ответов store API Medusa v2 (сборка стенда 2.13.6).

Схемы написаны для consumer-driven контрактов (``test_store_contracts.py``) и
описаны по фактически измеренным ответам ``https://test-api.tamir.rs`` — не по
документации Medusa. Принцип тот же, что у остальных пакетов QA-репозитория:
product проверяется таким, какой он есть, а не таким, каким его описывает
документ.

Что намеренно не зашито в схемы (зафиксировано в докстрингах тестов):
на сборке 2.13.6 routes ``/store/categories*``, ``/store/variants*`` и
``/store/collections/{id}/products`` отдают HTML-404 «Cannot GET», поэтому
отдельных схем для них нет.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class ApiModel(BaseModel):
    """База контрактов: неизвестные поля допускаем, опечатки ловим типами.

    Medusa v2 отдаёт широкие объекты и добавляет поля между релизами, поэтому
    лишние ключи не ошибка (``extra="allow"``). Обязательны только те поля,
    без которых потребитель (витрина) не работает.
    """

    model_config = ConfigDict(extra="allow")


# --- Сквозные типы -----------------------------------------------------------


class ApiError(ApiModel):
    """JSON-ошибка Medusa: ``{"type": ..., "message": ...}``."""

    type: str
    message: str | None = None


class MoneyAmount(ApiModel):
    """Сумма в «сыром» виде Medusa: ``{"precision": 2, "value": "0.00"}``."""

    precision: int | None = None
    value: float | None = None


class CalculatedPriceSet(ApiModel):
    """Ценовой набор ``calculated_price`` (товар, вариант, опция доставки).

    Приходит, если запрос content-type содержит ``fields=`` (см. раздел 13
    TEST-PLAN) или по умолчанию для опций доставки.
    """

    calculated_amount: float
    original_amount: float | None = None
    currency_code: str
    raw_calculated_amount: MoneyAmount | None = None
    raw_original_amount: MoneyAmount | None = None
    is_calculated_price_tax_inclusive: bool | None = None


# --- Регионы ------------------------------------------------------------------


class Country(ApiModel):
    """Страна региона: витрина выбирает её по ``iso_2``."""

    iso_2: str
    iso_3: str | None = None
    num_code: str | None = None
    name: str | None = None
    display_name: str | None = None
    region_id: str | None = None


class Region(ApiModel):
    """Регион store API. Валютная привязка региона — ``currency_code``."""

    id: str
    name: str
    currency_code: str | None = None
    countries: list[Country] = []
    created_at: str | None = None
    updated_at: str | None = None


class ListMeta(ApiModel):
    """Пагинационная обёртка списков Medusa v2: ``count/offset/limit``."""

    count: int
    offset: int
    limit: int


class RegionList(ListMeta):
    regions: list[Region]


class RegionRoot(ApiModel):
    region: Region


# --- Каталог ------------------------------------------------------------------


class ProductVariant(ApiModel):
    """Вариант товара.

    На 2.13.6 отдельного store-маршрута для вариантов нет — вариант живёт
    только во вложенности товара (CONTRACT-07).
    """

    id: str
    title: str | None = None
    sku: str | None = None
    barcode: str | None = None
    ean: str | None = None
    upc: str | None = None
    allow_backorder: bool | None = None
    manage_inventory: bool | None = None
    inventory_quantity: float | None = None
    calculated_price: CalculatedPriceSet | None = None


class ProductOption(ApiModel):
    id: str
    title: str | None = None


class ProductImage(ApiModel):
    """Файл изображения товара.

    На 2.13.6 ``product.images`` — список объектов ``{id, url, rank, ...}``,
    а не строк, как в документации: витрина берёт ``url``.
    """

    url: str
    id: str | None = None


class Product(ApiModel):
    """Товар каталога.

    ``status`` в дефолтной выборке списка не приходит — он появляется только
    когда запрос явно просит ``fields=`` (CONTRACT-03). ``images`` на 2.13.6 —
    список файлов-объектов, а не строк.
    """

    id: str
    title: str
    handle: str | None = None
    status: str | None = None
    subtitle: str | None = None
    description: str | None = None
    thumbnail: str | None = None
    images: list[ProductImage] = []
    tags: list[Any] = []
    options: list[ProductOption] = []
    variants: list[ProductVariant] = []
    collection_id: str | None = None
    type_id: str | None = None


class ProductList(ListMeta):
    products: list[Product]


class ProductRoot(ApiModel):
    product: Product


class Collection(ApiModel):
    id: str
    title: str | None = None
    handle: str | None = None


class CollectionList(ListMeta):
    collections: list[Collection]


class Category(ApiModel):
    """Категория каталога.

    Схема на будущее: на 2.13.6 маршруты ``/store/categories`` не открыты
    (HTML-404), контракт CONTRACT-06 чинит этот факт.
    """

    id: str
    name: str | None = None
    handle: str | None = None


# --- Корзина и доставка --------------------------------------------------------


class ShippingOptionType(ApiModel):
    id: str | None = None
    label: str | None = None
    code: str | None = None


class ShippingOption(ApiModel):
    """Опция доставки из ``GET /store/shipping-options?cart_id=``.

    ``name`` на стенде встречается с ведущим пробелом (« Shipping», TB-46),
    поэтому контракт требует непустую строку после ``strip()``, а не точное
    имя.
    """

    id: str
    name: str
    amount: float | None = None
    price_type: str | None = None
    provider_id: str | None = None
    insufficient_inventory: bool | None = None
    is_tax_inclusive: bool | None = None
    calculated_price: CalculatedPriceSet | None = None
    type: ShippingOptionType | None = None


class ShippingOptionList(ApiModel):
    """Обёртка ``/store/shipping-options``: на 2.13.6 только корневой ключ
    ``shipping_options``, пагинационных полей у маршрута нет."""

    shipping_options: list[ShippingOption]


class Address(ApiModel):
    """Адрес корзины.

    Созданная корзина стенда уже содержит ``shipping_address`` со страной
    региона (``country_code``), остальное заполняет покупатель.
    """

    id: str | None = None
    country_code: str | None = None
    address_1: str | None = None
    address_2: str | None = None
    city: str | None = None
    postal_code: str | None = None
    phone: str | None = None


class CartLineItem(ApiModel):
    id: str
    quantity: int
    unit_price: float
    title: str | None = None
    variant_id: str | None = None
    product_id: str | None = None
    product_handle: str | None = None
    requires_shipping: bool | None = None


class ShippingMethod(ApiModel):
    id: str
    amount: float | None = None


class Cart(ApiModel):
    """Корзина store API.

    Единственная обязательная сумма — ``total``; остальные суммы в контракте
    проверяются на наличие ключа отдельно (raw-проверка в CONTRACT-09).
    """

    id: str
    currency_code: str | None = None
    region_id: str | None = None
    email: str | None = None
    metadata: dict[str, Any] | None = None
    items: list[CartLineItem] = []
    shipping_methods: list[ShippingMethod] = []
    promotions: list[Any] = []
    region: Region | None = None
    shipping_address: Address | None = None
    billing_address: Address | None = None
    total: float


class CartRoot(ApiModel):
    cart: Cart
