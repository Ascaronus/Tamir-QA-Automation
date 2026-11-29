"""Фикстуры пакета контрактов: транспорт стенда и одна помеченная корзина.

Контракты читают ``/store/**`` стенда без изменений; единственная запись —
создание пустой корзины. В store API корзины не удаляются
(``DELETE /store/carts/{id}`` на сборке 2.13.6 нет), поэтому корзина помечена
``metadata.qa_run`` с префиксом ``qa-contract-`` и создаётся один раз на прогон
сессийной фикстурой — её читают CONTRACT-08 (нужен ``id`` корзины для
``/store/shipping-options?cart_id=``) и CONTRACT-09.

Транспорт берём из общей сессийной ``api_client`` (корневой ``tests/conftest``),
но контракты работают сырым ``QaHttpClient``: контракту важны код статуса и
точные корневые ключи ответа, а клиент-помощники их прячут.
"""

from __future__ import annotations

import uuid

import pytest

from qa.medusa_store import MedusaStoreClient

#: Помеченные контрактами корзины остаются на стенде — удаления в store API нет.
CART_LABEL_PREFIX = "qa-contract-"


@pytest.fixture(scope="session")
def store_http(api_client: MedusaStoreClient):
    """Сырой ``QaHttpClient`` стенда: контрактам нужен код статуса ответа.

    Заголовок ``x-publishable-api-key`` и защита от прод-хостов живут внутри
    транспорта (``qa/http.py``), здесь только путь и query-параметры.
    """
    return api_client.client


@pytest.fixture(scope="session")
def contract_region_id(store_http) -> str:
    """Первый регион стенда; его собственный контракт проверяет CONTRACT-01."""
    return store_http.get("/store/regions").json()["regions"][0]["id"]


@pytest.fixture(scope="session")
def contract_cart_response(store_http, contract_region_id):
    """Ответ ``POST /store/carts`` (сырой ``requests.Response``) на весь прогон.

    Код статуса и схему ответа проверяет CONTRACT-09; CONTRACT-08 берёт из
    этого же ответа только ``id`` — вторую корзину прогон не заводит.
    """
    label = f"{CART_LABEL_PREFIX}{uuid.uuid4().hex[:10]}"
    return store_http.post(
        "/store/carts",
        json={"region_id": contract_region_id, "metadata": {"qa_run": label}},
    )
