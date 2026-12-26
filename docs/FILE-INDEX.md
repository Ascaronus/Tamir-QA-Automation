# Карта файлов и выборок pytest

[Документация](README.md) · [Архитектура](ARCHITECTURE.md) · [План](TEST-PLAN.md#что-выбирает-ci)

[Клиенты](#клиенты-и-инструменты--qa) · [Скрипты](#операции-с-данными--scripts) · [API](#testsapi) · [Контракты](#testscontracts) · [Браузер](#testse2e) · [Сценарии](#testsscenario) · [Офлайн](#testsunit)

В [базовой версии](https://github.com/Ascaronus/Tamir-QA-Automation/tree/bccfa5e426ab48e77da303c978f47d1b717c9600) 108 файлов. Вместе с картой, архитектурой и двумя иллюстрациями здесь 112 путей. Для поиска используйте имя файла или функцию из первой строки ошибки. Путь над таблицей задаёт каталог.

## Как читать таблицы

Число вариантов получено через `pytest --collect-only` с обычной параметризацией, без обращения к магазину. Столбец задания отражает отбор на основной ветке. В pull request выполняются проверки с маркером `unit`. Количество выполненных тестов и причины пропуска смотрите в отчёте конкретной попытки.

Ссылка в строке теста ведёт к первой собранной функции. Из корня проекта можно проверить выборку отдельного модуля.

```bash
uv run pytest --collect-only -q tests/e2e/test_catalog_page.py
```

При добавлении файла обновите соответствующую таблицу, проверьте коллекцию по маркеру задания и сверьте список путей через `git ls-files`.

## Корень

| Файл | Назначение |
| --- | --- |
| [.editorconfig](../.editorconfig) | Стиль исходников и отступы YAML |
| [.env.example](../.env.example) | Образец переменных локального стенда. Сверяйте с таблицей доступов |
| [.gitattributes](../.gitattributes) | Правила перевода строк и обработки изображений Git |
| [.gitignore](../.gitignore) | Исключения для окружений, секретов и локальных результатов |
| [README.md](../README.md) | Первый запуск, выбор команды и чтение результата |
| [pytest.ini](../pytest.ini) | Маркеры, пути поиска и очистка каталога Allure |
| [requirements.txt](../requirements.txt) | Нижние границы версий Python-пакетов |

## Автоматизация · `.github`

| Файл | Назначение |
| --- | --- |
| [dependabot.yml](../.github/dependabot.yml) | Еженедельное обновление зависимостей Python и Actions |

## Запуск CI · `.github/workflows`

| Файл | Назначение |
| --- | --- |
| [qa-smoke.yml](../.github/workflows/qa-smoke.yml) | События запуска, команды pytest, зависимости заданий и публикация |

## Руководства · `docs`

| Файл | Назначение |
| --- | --- |
| [ARCHITECTURE.md](../docs/ARCHITECTURE.md) | Связи компонентов и путь заказа E2E-3 |
| [ENVIRONMENTS.md](../docs/ENVIRONMENTS.md) | Допустимые цели, доступы и работа с данными |
| [FILE-INDEX.md](../docs/FILE-INDEX.md) | Состав проекта, размер выборки и точки входа |
| [FINDINGS-frontend-backend.md](../docs/FINDINGS-frontend-backend.md) | История наблюдений и протокол повторной проверки |
| [HEADER-AND-FEED.md](../docs/HEADER-AND-FEED.md) | Стабильность шапки, сравнение XML, карточки и корзины |
| [QA-GUIDE.md](../docs/QA-GUIDE.md) | Ручные проверки, граничные значения, оформление дефектов |
| [README.md](../docs/README.md) | Навигация по задачам QA |
| [REPORTING.md](../docs/REPORTING.md) | Разбор длительности, ошибки заданий и артефакты Allure |
| [TCMS.md](../docs/TCMS.md) | Сопоставление nodeid с TestCase и передача результатов |
| [TEST-PLAN.md](../docs/TEST-PLAN.md) | Критерии выпуска, риски и каталог сценариев |

## Иллюстрации · `docs/images`

| Файл | Назначение |
| --- | --- |
| [qa-workbench.webp](../docs/images/qa-workbench.webp) | Обложка руководства для витрины на двух устройствах |
| [variant-review.webp](../docs/images/variant-review.webp) | Иллюстрация к сравнению похожих вариантов |

## Клиенты и инструменты · `qa`

| Файл | Назначение |
| --- | --- |
| [__init__.py](../qa/__init__.py) | Объявление пакета QA |
| [chat_images.py](../qa/chat_images.py) | Тестовые файлы для чата, включая неподходящий формат и превышение размера |
| [config.py](../qa/config.py) | Чтение настроек и проверка целевого хоста |
| [http.py](../qa/http.py) | HTTP-клиент стенда, заголовки и доступ к защищённому API |
| [mailbox.py](../qa/mailbox.py) | Чтение тестовых писем и извлечение кода |
| [medusa_admin.py](../qa/medusa_admin.py) | Сверка заказа в панели, отмена и очистка покупателей |
| [medusa_store.py](../qa/medusa_store.py) | Запросы покупателя к каталогу, корзине и оформлению |
| [net.py](../qa/net.py) | Разрешение адресов для локального запуска с переопределением хостов |
| [order_telegram.py](../qa/order_telegram.py) | Ожидание статуса отправки для конкретного ID и номера заказа |
| [product_feed.py](../qa/product_feed.py) | Чтение XML, проверка полей и отбор вариантов |
| [publish_runs_index.py](../qa/publish_runs_index.py) | Обновление списка опубликованных прогонов |
| [rate_limit.py](../qa/rate_limit.py) | Расчёт свободного слота регистрации и журнал броней |
| [report_labels.py](../qa/report_labels.py) | Группировка результатов Allure по функциональности |
| [reviews.py](../qa/reviews.py) | Подготовка автора, публикация и модерация отзыва |
| [seo.py](../qa/seo.py) | Разбор robots.txt, заголовков и директив страницы |
| [staff_access.py](../qa/staff_access.py) | Подготовка учётных записей для сверки прав сотрудника |
| [steps.py](../qa/steps.py) | Запись действий и ожидаемых результатов для Allure и Kiwi |
| [tcms.py](../qa/tcms.py) | Обмен с Kiwi через JSON-RPC и обработка ошибок |
| [ui.py](../qa/ui.py) | Общие действия Playwright на витрине |

## Операции с данными · `scripts`

| Файл | Назначение |
| --- | --- |
| [qa_cleanup.py](../scripts/qa_cleanup.py) | Поиск и отмена QA-заказов, очистка тестовых аккаунтов |
| [steps_dump.py](../scripts/steps_dump.py) | Чтение записанных шагов для текста кейса |
| [tcms_seed.py](../scripts/tcms_seed.py) | Сбор коллекции и обновление каталога Kiwi |
| [tcms_sync_results.py](../scripts/tcms_sync_results.py) | Сопоставление результата Allure с исполнением в Kiwi |

## Общие фикстуры · `tests`

| Файл | Назначение |
| --- | --- |
| [conftest.py](../tests/conftest.py) | Общие клиенты, метка прогона и выгрузка шагов |

## tests/smoke

| Файл | Что проверяется | Варианты | Задание |
| --- | --- | ---: | --- |
| [test_storefront_health.py](../tests/smoke/test_storefront_health.py#L27) | Доступность ключевых адресов витрины | 5 | qa-smoke |

## tests/catalog

| Файл | Что проверяется | Варианты | Задание |
| --- | --- | ---: | --- |
| [test_catalog_seo.py](../tests/catalog/test_catalog_seo.py#L103) | Страницы каталога, поиск и содержимое HTML | 9 | qa-smoke |

## tests/seo

| Файл | Что проверяется | Варианты | Задание |
| --- | --- | ---: | --- |
| [test_indexing_guard.py](../tests/seo/test_indexing_guard.py#L70) | Защита стенда от попадания в поисковую выдачу | 1 | qa-smoke |

## tests/api

| Файл | Что проверяется | Варианты | Задание |
| --- | --- | ---: | --- |
| [test_chat_images.py](../tests/api/test_chat_images.py#L178) | Загрузка допустимых изображений и отказ при превышении размера | 8 | qa-smoke |
| [test_checkout_scenarios.py](../tests/api/test_checkout_scenarios.py#L47) | Гостевой заказ, превышение остатка и страницы товаров | 3 | qa-e2e |
| [test_medusa_publishable_key_guard.py](../tests/api/test_medusa_publishable_key_guard.py#L39) | Доступ к Store API с ключом магазина и без него | 4 | qa-smoke |
| [test_review_moderation.py](../tests/api/test_review_moderation.py#L53) | Скрытие отзыва с последующим восстановлением | 1 | qa-e2e |
| [test_search_api.py](../tests/api/test_search_api.py#L70) | Согласованность счётчика и выдачи, разные поисковые строки | 15 | qa-smoke |
| [test_tcms_api.py](../tests/api/test_tcms_api.py#L32) | Вход в Kiwi, доступность моделей и справочника статусов | 5 | qa-tcms |
| [test_wishlist_api.py](../tests/api/test_wishlist_api.py#L160) | Избранное через API, неверные и слишком большие запросы | 16 | qa-smoke |

## tests/contracts

| Файл | Назначение |
| --- | --- |
| [conftest.py](../tests/contracts/conftest.py) | Сырой транспорт и сессионная корзина для контрактов |
| [schemas.py](../tests/contracts/schemas.py) | Ожидаемые поля и типы ответов Medusa |

| Файл | Что проверяется | Варианты | Задание |
| --- | --- | ---: | --- |
| [test_product_feed.py](../tests/contracts/test_product_feed.py#L14) | Публичный XML в разных локалях и фотографии предложений | 2 | qa-smoke |
| [test_store_contracts.py](../tests/contracts/test_store_contracts.py#L76) | Схемы регионов, товаров, коллекций, корзины и доставки | 10 | qa-smoke |

## tests/e2e

| Файл | Назначение |
| --- | --- |
| [conftest.py](../tests/e2e/conftest.py) | Общая авторизация и подготовка браузерных проверок |

| Файл | Что проверяется | Варианты | Задание |
| --- | --- | ---: | --- |
| [test_admin.py](../tests/e2e/test_admin.py#L205) | Вход и списки панели, управление доступом и фидом | 12 | qa-e2e |
| [test_cart_preview_hover.py](../tests/e2e/test_cart_preview_hover.py#L66) | Открытие мини-корзины при наведении | 1 | qa-e2e |
| [test_cart_quantity.py](../tests/e2e/test_cart_quantity.py#L64) | Увеличение и уменьшение количества | 1 | qa-e2e |
| [test_cart_remove.py](../tests/e2e/test_cart_remove.py#L76) | Удаление строки корзины | 1 | qa-e2e |
| [test_catalog_filters.py](../tests/e2e/test_catalog_filters.py#L36) | Отбор по цене и цвету | 2 | qa-e2e |
| [test_catalog_page.py](../tests/e2e/test_catalog_page.py#L55) | Заголовок, счётчик, карточки, категории и подгрузка | 4 | qa-e2e |
| [test_catalog_sort.py](../tests/e2e/test_catalog_sort.py#L30) | Порядок цен после смены сортировки | 1 | qa-e2e |
| [test_chat_image_upload.py](../tests/e2e/test_chat_image_upload.py#L144) | Успешное прикрепление изображений и отказ для неподходящего файла | 4 | qa-e2e |
| [test_checkout_validation.py](../tests/e2e/test_checkout_validation.py#L73) | Загрузка формы и ошибки при пустой отправке | 2 | qa-e2e |
| [test_cookie_banner.py](../tests/e2e/test_cookie_banner.py#L66) | Выбор посетителя по аналитическим cookie | 2 | qa-e2e |
| [test_delivery_choice.py](../tests/e2e/test_delivery_choice.py#L258) | Список способов, смена доставки и сохранение выбора в заказе | 3 | qa-e2e |
| [test_feed_product.py](../tests/e2e/test_feed_product.py#L43) | Выбор варианта по ссылке из фида | 1 | qa-e2e |
| [test_guest_cart_persistence.py](../tests/e2e/test_guest_cart_persistence.py#L55) | Корзина гостя после обновления страницы | 1 | qa-e2e |
| [test_guest_shop_journey.py](../tests/e2e/test_guest_shop_journey.py#L57) | Путь гостя от каталога до заказа | 1 | qa-e2e |
| [test_header_contacts.py](../tests/e2e/test_header_contacts.py#L50) | Видимость и положение контактов на разных страницах и после входа | 5 | qa-e2e |
| [test_language_switch.py](../tests/e2e/test_language_switch.py#L83) | Переход с сербского на английский и обратно | 1 | qa-e2e |
| [test_mobile.py](../tests/e2e/test_mobile.py#L191) | Меню, поиск, галерея и доступность покупки на узком экране | 9 | qa-e2e |
| [test_password_reset.py](../tests/e2e/test_password_reset.py#L43) | Доступность формы восстановления | 1 | qa-e2e |
| [test_pdp_content.py](../tests/e2e/test_pdp_content.py#L55) | Заголовок, атрибуты и варианты в карточке товара | 5 | qa-e2e |
| [test_profile.py](../tests/e2e/test_profile.py#L81) | Сохранение данных профиля и проверка ошибок | 1 | qa-e2e |
| [test_registered_customer_journey.py](../tests/e2e/test_registered_customer_journey.py#L80) | Покупка под аккаунтом, сверка номера и статуса отправки, отмена | 1 | qa-e2e |
| [test_registration_gate.py](../tests/e2e/test_registration_gate.py#L38) | Остановка гостевой регистрации на проверке посетителя | 1 | qa-e2e |
| [test_registration_ui.py](../tests/e2e/test_registration_ui.py#L434) | Подтверждение регистрации, отказ для неверного кода и валидация | 3 | qa-e2e |
| [test_repeat_order.py](../tests/e2e/test_repeat_order.py#L39) | Заполнение новой корзины из истории заказов | 1 | qa-e2e |
| [test_review_votes.py](../tests/e2e/test_review_votes.py#L75) | Различия между возможностями гостя и покупателя при голосовании | 2 | qa-e2e |
| [test_reviews.py](../tests/e2e/test_reviews.py#L96) | Чтение отзывов гостем в карточке | 1 | qa-e2e |
| [test_reviews_admin.py](../tests/e2e/test_reviews_admin.py#L306) | Видимость и модерация отзывов в панели | 4 | qa-e2e |
| [test_search.py](../tests/e2e/test_search.py#L77) | Поиск из шапки и состояние пустой выдачи | 3 | qa-e2e |
| [test_stock_limit.py](../tests/e2e/test_stock_limit.py#L68) | Ограничение количества доступным остатком | 1 | qa-e2e |
| [test_tamir_chat.py](../tests/e2e/test_tamir_chat.py#L40) | Открытие, закрытие и повторный показ панели чата | 2 | qa-e2e |
| [test_wishlist.py](../tests/e2e/test_wishlist.py#L73) | Добавление товара и удаление из избранного | 2 | qa-e2e |

## tests/scenario

| Файл | Что проверяется | Варианты | Задание |
| --- | --- | ---: | --- |
| [test_feed_cart.py](../tests/scenario/test_feed_cart.py#L12) | Сравнение цены предложения с гостевой корзиной | 1 | qa-e2e |
| [test_password_reset_flow.py](../tests/scenario/test_password_reset_flow.py#L125) | Код восстановления, защита формы и неизвестный адрес | 3 | qa-e2e |
| [test_registration_flow.py](../tests/scenario/test_registration_flow.py#L77) | Подтверждение почты, неверный код и отсутствие адреса | 3 | qa-e2e |
| [test_review_write_api.py](../tests/scenario/test_review_write_api.py#L221) | Публикация отзыва и ограничение для гостя | 2 | qa-e2e |

## tests/unit

| Файл | Что проверяется | Варианты | Задание |
| --- | --- | ---: | --- |
| [test_cleanup_keeps_account.py](../tests/unit/test_cleanup_keeps_account.py#L33) | Защита постоянной учётной записи при очистке | 8 | qa-smoke |
| [test_config_guard.py](../tests/unit/test_config_guard.py#L53) | Допустимые и запрещённые хосты | 36 | qa-smoke |
| [test_feed_parser.py](../tests/unit/test_feed_parser.py#L32) | Разбор локальных примеров XML | 28 | qa-smoke |
| [test_host_overrides.py](../tests/unit/test_host_overrides.py#L36) | Подстановка адресов без зависимости от системного DNS | 23 | qa-smoke |
| [test_http_publishable_key_header.py](../tests/unit/test_http_publishable_key_header.py#L45) | Условия передачи публичного ключа магазина | 4 | qa-smoke |
| [test_mailbox_parsing.py](../tests/unit/test_mailbox_parsing.py#L176) | Извлечение данных из тестового письма | 19 | qa-smoke |
| [test_order_telegram.py](../tests/unit/test_order_telegram.py#L14) | Неверный заказ, ожидание отправки и истечение срока | 7 | qa-smoke |
| [test_publish_runs_index.py](../tests/unit/test_publish_runs_index.py#L26) | Обновление индекса отчётов во временном каталоге | 4 | qa-smoke |
| [test_registration_pacer.py](../tests/unit/test_registration_pacer.py#L101) | Скользящее окно регистраций и ограничение ожидания | 25 | qa-smoke |
| [test_registration_relay_pacer.py](../tests/unit/test_registration_relay_pacer.py#L88) | Бронирование до запроса, обработка ответа без паузы в браузере | 6 | qa-smoke |
| [test_report_labels.py](../tests/unit/test_report_labels.py#L55) | Наличие меток Allure для тестов | 14 | qa-smoke |
| [test_seo_parsing.py](../tests/unit/test_seo_parsing.py#L36) | Разбор директив индексации на примерах | 15 | qa-smoke |
| [test_steps_bridge.py](../tests/unit/test_steps_bridge.py#L47) | Перенос записанных действий в текст кейса | 16 | qa-smoke |
| [test_tcms_client.py](../tests/unit/test_tcms_client.py#L53) | Запросы и ответы клиента Kiwi на локальных данных | 13 | qa-smoke |
| [test_tcms_retry.py](../tests/unit/test_tcms_retry.py#L61) | Повторы чтения при временном сбое, отсутствие повтора записи | 6 | qa-smoke |
| [test_tcms_seed_payload.py](../tests/unit/test_tcms_seed_payload.py#L38) | Содержимое запросов при создании и обновлении кейсов | 6 | qa-smoke |
| [test_tcms_sync_nodeid.py](../tests/unit/test_tcms_sync_nodeid.py#L30) | Восстановление идентификатора теста по результатам Allure | 7 | qa-smoke |
