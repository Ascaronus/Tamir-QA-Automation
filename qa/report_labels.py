"""Метки Allure «Функциональность»: фича и история есть у каждого теста.

Вкладка «Функциональность» в Allure строится только из меток ``feature`` и
``story``: без них тесты сваливаются в один плоский список, и в отчёте
непонятно, где каталог, а где корзина. Реестр ниже даёт фичу и историю на
тестовый файл, а ``apply_allure_labels`` (её вызывает хук
``pytest_collection_modifyitems`` в ``tests/conftest.py``) навешивает метки на
все тесты, у которых своих меток нет.

Листок отчёта подписывается первой строкой докстринга: она уже есть почти у
каждого теста и описывает проверку по-русски, поэтому в реестре её не дублируем.

Реестр живёт рядом с тестами и прикрывает его офлайн-тест
``tests/unit/test_report_labels.py``: файл с тестами без записи в
``FEATURE_BY_FILE``/``STORY_BY_FILE`` роняет джоб ``qa-unit``.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import pytest

# Файл без записи в реестре всё равно должен попасть в папку, а не в плоский
# список: такие тесты — наша инфраструктура, а не витрина.
DEFAULT_FEATURE = "Инфраструктура QA"

# История — подпись папки верхнего уровня, длиннее 50 знаков имя не читаётся.
MAX_STORY_LEN = 50

# Подпись листа отчёта: фактический максимум первой строки докстринга — 108.
MAX_TITLE_LEN = 120

ALLURE_TITLE_ATTR = "__allure_display_name__"

# Словарь вкладок верхнего уровня. Совпадает с бизнес-областями из планов
# тестирования и разделами каталога Kiwi TCMS (см. docs/TCMS.md).
ALLOWED_FEATURES: frozenset[str] = frozenset(
    {
        "Каталог",
        "Карточка товара",
        "Корзина",
        "Оформление заказа",
        "Заказы",
        "Доставка",
        "Отзывы",
        "Избранное",
        "Чат",
        "Поиск",
        "Регистрация",
        "Авторизация",
        "Профиль",
        "Сквозные сценарии",
        "Мобильная вёрстка",
        "Интерфейс сайта",
        "SEO",
        "Админка",
        "Доступность стенда",
        "Контракты API",
        "Инфраструктура QA",
    }
)

FEATURE_BY_FILE: dict[str, str] = {
    "tests/unit/test_feed_parser.py": "Инфраструктура QA",
    "tests/scenario/test_feed_cart.py": "Корзина",
    "tests/e2e/test_feed_product.py": "Карточка товара",
    "tests/contracts/test_product_feed.py": "Контракты API",
    # API лавки
    "tests/api/test_chat_images.py": "Чат",
    "tests/api/test_checkout_scenarios.py": "Оформление заказа",
    "tests/api/test_medusa_publishable_key_guard.py": "Контракты API",
    "tests/api/test_review_moderation.py": "Отзывы",
    "tests/api/test_search_api.py": "Поиск",
    "tests/api/test_tcms_api.py": "Инфраструктура QA",
    "tests/api/test_wishlist_api.py": "Избранное",
    # Каталог и поиск витрины
    "tests/catalog/test_catalog_seo.py": "Каталог",
    "tests/e2e/test_catalog_filters.py": "Каталог",
    "tests/e2e/test_catalog_page.py": "Каталог",
    "tests/e2e/test_catalog_sort.py": "Каталог",
    "tests/e2e/test_search.py": "Поиск",
    # Корзина
    "tests/e2e/test_cart_preview_hover.py": "Корзина",
    "tests/e2e/test_cart_quantity.py": "Корзина",
    "tests/e2e/test_cart_remove.py": "Корзина",
    "tests/e2e/test_guest_cart_persistence.py": "Корзина",
    # Карточка товара
    "tests/e2e/test_pdp_content.py": "Карточка товара",
    "tests/e2e/test_stock_limit.py": "Карточка товара",
    # Оформление заказа, доставка, заказы
    "tests/e2e/test_checkout_validation.py": "Оформление заказа",
    "tests/e2e/test_delivery_choice.py": "Доставка",
    "tests/e2e/test_repeat_order.py": "Заказы",
    # Отзывы
    "tests/e2e/test_reviews.py": "Отзывы",
    "tests/e2e/test_reviews_admin.py": "Отзывы",
    "tests/e2e/test_review_votes.py": "Отзывы",
    "tests/scenario/test_review_write_api.py": "Отзывы",
    # Избранное
    "tests/e2e/test_wishlist.py": "Избранное",
    # Чат
    "tests/e2e/test_chat_image_upload.py": "Чат",
    "tests/e2e/test_tamir_chat.py": "Чат",
    # Аккаунт
    "tests/e2e/test_registration_gate.py": "Регистрация",
    "tests/e2e/test_registration_ui.py": "Регистрация",
    "tests/scenario/test_registration_flow.py": "Регистрация",
    "tests/e2e/test_password_reset.py": "Авторизация",
    "tests/scenario/test_password_reset_flow.py": "Авторизация",
    "tests/e2e/test_profile.py": "Профиль",
    # Сквозные покупательские пути
    "tests/e2e/test_guest_shop_journey.py": "Сквозные сценарии",
    "tests/e2e/test_registered_customer_journey.py": "Сквозные сценарии",
    # Интерфейс и вёрстка
    "tests/e2e/test_cookie_banner.py": "Интерфейс сайта",
    "tests/e2e/test_header_contacts.py": "Интерфейс сайта",
    "tests/e2e/test_language_switch.py": "Интерфейс сайта",
    "tests/e2e/test_mobile.py": "Мобильная вёрстка",
    # Кабинет администратора
    "tests/e2e/test_admin.py": "Админка",
    # Индексация и живость стенда
    "tests/seo/test_indexing_guard.py": "SEO",
    "tests/smoke/test_storefront_health.py": "Доступность стенда",
    # Форму ответов API лавки
    "tests/contracts/test_store_contracts.py": "Контракты API",
    # Наши тесты и CI
    "tests/unit/test_cleanup_keeps_account.py": "Инфраструктура QA",
    "tests/unit/test_config_guard.py": "Инфраструктура QA",
    "tests/unit/test_host_overrides.py": "Инфраструктура QA",
    "tests/unit/test_order_telegram.py": "Инфраструктура QA",
    "tests/unit/test_http_publishable_key_header.py": "Инфраструктура QA",
    "tests/unit/test_mailbox_parsing.py": "Инфраструктура QA",
    "tests/unit/test_publish_runs_index.py": "Инфраструктура QA",
    "tests/unit/test_registration_relay_pacer.py": "Инфраструктура QA",
    "tests/unit/test_registration_pacer.py": "Инфраструктура QA",
    "tests/unit/test_report_labels.py": "Инфраструктура QA",
    "tests/unit/test_seo_parsing.py": "Инфраструктура QA",
    "tests/unit/test_steps_bridge.py": "Инфраструктура QA",
    "tests/unit/test_tcms_client.py": "Инфраструктура QA",
    "tests/unit/test_tcms_retry.py": "Инфраструктура QA",
    "tests/unit/test_tcms_seed_payload.py": "Инфраструктура QA",
    "tests/unit/test_tcms_sync_nodeid.py": "Инфраструктура QA",
}

STORY_BY_FILE: dict[str, str] = {
    "tests/unit/test_feed_parser.py": "Разбор XML товарного фида",
    "tests/scenario/test_feed_cart.py": "Сумма в корзине и цена в фиде",
    "tests/e2e/test_feed_product.py": "Переход из товарного фида",
    "tests/contracts/test_product_feed.py": "Товарный фид Сербии и фотографии",
    "tests/api/test_chat_images.py": "Картинки в чате через API",
    "tests/api/test_checkout_scenarios.py": "Заказ гостя через API",
    "tests/api/test_medusa_publishable_key_guard.py": "Publishable-ключ у API лавки",
    "tests/api/test_review_moderation.py": "Модерация отзыва через API",
    "tests/api/test_search_api.py": "Поиск через API",
    "tests/api/test_tcms_api.py": "Доступность API Kiwi TCMS",
    "tests/api/test_wishlist_api.py": "Избранное через API",
    "tests/catalog/test_catalog_seo.py": "Каталог и его SEO-ответы",
    "tests/contracts/test_store_contracts.py": "Формат ответов API лавки",
    "tests/e2e/test_admin.py": "Личный кабинет администратора",
    "tests/e2e/test_cart_preview_hover.py": "Предпросмотр корзины в шапке",
    "tests/e2e/test_cart_quantity.py": "Изменение количества в корзине",
    "tests/e2e/test_cart_remove.py": "Удаление позиции из корзины",
    "tests/e2e/test_catalog_filters.py": "Фильтры товаров в каталоге",
    "tests/e2e/test_catalog_page.py": "Список товаров в каталоге",
    "tests/e2e/test_catalog_sort.py": "Сортировка товаров по цене",
    "tests/e2e/test_chat_image_upload.py": "Загрузка изображений в чат",
    "tests/e2e/test_checkout_validation.py": "Проверка формы оформления",
    "tests/e2e/test_cookie_banner.py": "Баннер cookie-согласия",
    "tests/e2e/test_delivery_choice.py": "Выбор способа доставки",
    "tests/e2e/test_guest_cart_persistence.py": "Гостевая корзина между страницами",
    "tests/e2e/test_guest_shop_journey.py": "Полный путь покупки гостя",
    "tests/e2e/test_header_contacts.py": "Контакты и общая шапка витрины",
    "tests/e2e/test_language_switch.py": "Переключение языка интерфейса",
    "tests/e2e/test_mobile.py": "Витрина на экране смартфона",
    "tests/e2e/test_password_reset.py": "Форма восстановления пароля",
    "tests/e2e/test_pdp_content.py": "Содержимое карточки товара",
    "tests/e2e/test_profile.py": "Сохранение данных профиля",
    "tests/e2e/test_registered_customer_journey.py": "Заказ зарегистрированного покупателя",
    "tests/e2e/test_registration_gate.py": "Защита регистрации капчей",
    "tests/e2e/test_registration_ui.py": "Регистрация с кодом на почту",
    "tests/e2e/test_repeat_order.py": "Повторное оформление заказа",
    "tests/e2e/test_review_votes.py": "Голосование за отзывы",
    "tests/e2e/test_reviews.py": "Просмотр отзывов гостем",
    "tests/e2e/test_reviews_admin.py": "Модерация отзывов в админке",
    "tests/e2e/test_search.py": "Поиск товаров на сайте",
    "tests/e2e/test_stock_limit.py": "Лимит количества по остатку",
    "tests/e2e/test_tamir_chat.py": "Виджет чата поддержки",
    "tests/e2e/test_wishlist.py": "Добавление товаров в избранное",
    "tests/scenario/test_password_reset_flow.py": "Полная смена пароля",
    "tests/scenario/test_registration_flow.py": "Полная саморегистрация",
    "tests/scenario/test_review_write_api.py": "Покупатель пишет отзыв",
    "tests/seo/test_indexing_guard.py": "Стенд закрыт от индексации",
    "tests/smoke/test_storefront_health.py": "Живость витрины",
    "tests/unit/test_cleanup_keeps_account.py": "Уборка не трогает учётку стенда",
    "tests/unit/test_config_guard.py": "Конфигурация не пускает на проду",
    "tests/unit/test_host_overrides.py": "Подмена хостов стенда",
    "tests/unit/test_order_telegram.py": "Подтверждение отправки заказа в Telegram",
    "tests/unit/test_http_publishable_key_header.py": "Заголовок publishable-ключа",
    "tests/unit/test_mailbox_parsing.py": "Разбор писем Mailpit",
    "tests/unit/test_publish_runs_index.py": "Индекс публикаций отчётов",
    "tests/unit/test_registration_relay_pacer.py": "Очередь стартов вне page.route",
    "tests/unit/test_registration_pacer.py": "Очередь стартов регистрации",
    "tests/unit/test_report_labels.py": "Реестр меток отчёта",
    "tests/unit/test_seo_parsing.py": "Разбор robots.txt и noindex",
    "tests/unit/test_steps_bridge.py": "Мост шагов в Kiwi TCMS",
    "tests/unit/test_tcms_client.py": "Клиент Kiwi TCMS",
    "tests/unit/test_tcms_retry.py": "Повторы запросов к TCMS",
    "tests/unit/test_tcms_seed_payload.py": "Подготовка кейсов для TCMS",
    "tests/unit/test_tcms_sync_nodeid.py": "Синхронизация нодидов кейсов",
}


def file_key(item: Any) -> str:
    """Путь к файлу теста так, как он записан в реестре (через прямой слэш).

    ``item.location[0]`` приходит с разделителями текущей ОС: на Windows это
    обратные слеши, и на Linux ``Path`` не считает их разделителями. Поэтому
    слеши подменяем строкой, а ``as_posix`` убирает остальное (``./``, повторы).
    """

    return Path(str(item.location[0]).replace("\\", "/")).as_posix()


def feature_for(item: Any) -> str:
    """Вкладка верхнего уровня для теста; неизвестный файл — в инфраструктуру."""

    return FEATURE_BY_FILE.get(file_key(item), DEFAULT_FEATURE)


def story_for(item: Any) -> str:
    """Подпапка внутри вкладки; нет записи в реестре — имя самой вкладки."""

    return STORY_BY_FILE.get(file_key(item), feature_for(item))


def test_func(item: Any) -> Any:
    """Сам объект функции теста.

    У тестов в классе pytest отдаёт ``item.obj`` связанным методом, а атрибут на
    связанный метод не повесить — берём ``__func__``.
    """

    func = getattr(item, "obj", None)
    return getattr(func, "__func__", func)


def doc_first_line(item: Any) -> str:
    """Первая строка докстринга теста — русская подпись листка отчёта."""

    func = test_func(item)
    doc = (getattr(func, "__doc__", "") or "").strip()
    for line in doc.splitlines():
        line = line.strip()
        if line:
            return line
    return ""


def display_title(item: Any, *, parametrized: bool = False) -> str:
    """Подпись листа Allure из докстринга; фигурные скобки экранируем для Allure.

    У параметризованных тестов функция одна на все параметры, поэтому в шаблон
    добавляется ``{param_id}``: Allure подставит его при выводе и варианты
    останутся различимы.
    """

    doc = doc_first_line(item)
    if not doc:
        return ""
    if len(doc) > MAX_TITLE_LEN:
        doc = doc[:MAX_TITLE_LEN].rstrip(" ,;:") + "…"
    title = doc.replace("{", "{{").replace("}", "}}")
    if parametrized:
        title += " ({param_id})"
    return title


def has_allure_label(item: Any, label_type: str) -> bool:
    """У теста уже стоит своя метка Allure этого типа — навешивать нельзя."""

    return any(
        mark.kwargs.get("label_type") == label_type
        for mark in item.iter_markers(name="allure_label")
    )


def apply_allure_labels(items: list[Any]) -> None:
    """Разкладывает собранные тесты по папкам «Функциональности» Allure.

    Хук сборки вызывает его до запуска: метки, добавленные здесь, слушатель
    Allure видит так же, как метки декораторов. Свои ``@allure.feature`` и
    ``@allure.story`` не перекрываем — у теста их может быть несколько, и
    добавление второго размазало бы тест по дереву.
    """

    base_names = Counter(item.nodeid.split("[", 1)[0] for item in items)
    for item in items:
        if not has_allure_label(item, "feature"):
            item.add_marker(pytest.mark.allure_label(feature_for(item), label_type="feature"))
        if not has_allure_label(item, "story"):
            item.add_marker(pytest.mark.allure_label(story_for(item), label_type="story"))
        func = test_func(item)
        if func is None or hasattr(func, ALLURE_TITLE_ATTR):
            continue
        parametrized = base_names[item.nodeid.split("[", 1)[0]] > 1
        title = display_title(item, parametrized=parametrized)
        if title:
            setattr(func, ALLURE_TITLE_ATTR, title)
