# Tamir QA Automation

Автотесты QA для e-commerce платформы Tamir (витрина Next.js + Medusa 2.13.6).
Набор вырос из read-only дымовых проверок в **проверку пользовательских сценариев**:
дымовые проверки и контракты API (M1), браузерные E2E-путешествия покупателя
(Playwright, M2) и сценарии оформления заказа через витринный API (M3). Сценарии
работают со стендом на запись — создают корзины, заказы и тестовых покупателей, —
поэтому каждая такая сущность помечается и убирается (`docs/TEST-PLAN.md`, §16).

Репозиторий **публичный** (портфолио). Поэтому в нём нет и не будет секретов,
паролей, API-ключей и учётных данных: чувствительные значения существуют только
под **именами** (`MEDUSA_PUBLISHABLE_API_KEY`, `MEDUSA_ADMIN_EMAIL`, `TCMS_PASSWORD`)
и приходят из GitHub Actions secrets / переменных окружения CI.

## Стек

| Задача | Инструмент |
| --- | --- |
| Язык | Python 3.12 |
| Тестовый фреймворк | pytest |
| Браузерный E2E | Playwright (chromium, headless) |
| Отчёты | Allure (`allure-pytest`), шаги тестов — через fixture `steps` (`qa/steps.py`) |
| Управление тестированием | Kiwi TCMS (`https://tcms.tamir.rs`), JSON-RPC `/json-rpc/` — см. [docs/TCMS.md](docs/TCMS.md) |

## Запуск локально

```bash
uv venv --python 3.12
uv pip install -r requirements.txt
uv run playwright install chromium   # нужен для e2e-сценариев
uv run pytest
```

Если активировать окружение (`source .venv/bin/activate`), команды выглядят
проще: `playwright install chromium` и `pytest`.

[Шапка и товарный фид](docs/HEADER-AND-FEED.md) — команды для гостя, покупателя и администратора,
необходимая версия тестов и диагностика. Перед сетевым прогоном проверьте
[доступ к API стенда](docs/ENVIRONMENTS.md#доступ-к-защищённому-api-стенда).

Выборочный запуск по маркерам (`unit`, `smoke`, `api`, `contract`, `seo`, `catalog`,
`e2e`, `scenario`, `checkout`, `tcms` — они объявлены в `pytest.ini`):

```bash
pytest -m "(unit or smoke or api or seo or catalog or contract) and not (scenario or e2e)"  # как в job qa-smoke
pytest -m "e2e or scenario"                         # как в job qa-e2e
pytest -m smoke                  # только витрина
pytest -m api                    # только Medusa API (в том числе сценарии оформления)
pytest -m contract               # контракты Store API и публичного XML в версии с PR №59
pytest -m seo                    # закрытие стенда от индексации
pytest -m catalog                # поведение витрины: каталог, карточка, корзина, локализация
pytest -m e2e                    # браузерные пути покупателя
pytest -m checkout                # оформление заказа (браузер и API)
pytest -m tcms                   # интеграция с Kiwi TCMS, вручную (см. docs/TCMS.md)
```

Гостевые проверки шапки и публичного XML выполняются без учётной записи Medusa.
Для тестов панели, отмены заказов и управления правами нужны `MEDUSA_ADMIN_EMAIL` и
`MEDUSA_ADMIN_PASSWORD` штатного администратора. Для проверки писем нужен Mailpit
(`MAILPIT_URL`, `MAILPIT_USER`, `MAILPIT_PASSWORD`). Пропуск сценария из-за отсутствия
учётных данных не подтверждает работоспособность функции.

Для `tcms`-проверок нужны переменные `TCMS_URL`, `TCMS_USER`, `TCMS_PASSWORD`
(только из локального `.env` или из GitHub Actions secrets — в репозитории их нет).
Без учётки эти тесты корректно скипаются, поэтому обычный прогон от TCMS не зависит.

Allure-результаты складываются в `.tmp/allure-results` (см. `pytest.ini`),
локально их можно посмотреть командой `allure serve .tmp/allure-results`.

## Окружения

Тесты имеют право ходить **только на стенд** (`https://test.tamir.rs`,
`https://test-api.tamir.rs`). Список целей — в `docs/ENVIRONMENTS.md`.
Ключевое правило зашито в коде (`qa/config.py`, `qa/http.py`): хосты вида
`tamir.rs`, `www.tamir.rs`, `api.tamir.rs` (прод) запрещены, любой запрос туда
прерывается с `RuntimeError` — в том числе для сценариев, которые пишут данные.

## Где смотреть результаты

| Что | Где |
| --- | --- |
| Отчёты прогонов | `https://qa.tamir.rs` (последний — `https://qa.tamir.rs/latest/`) |
| Тест-планы и тест-кейсы | Kiwi TCMS, `https://tcms.tamir.rs` |
| Находки по витрине и API, переданные разработке | `docs/FINDINGS-frontend-backend.md` |

Схема «как прогон попадает на `qa.tamir.rs`» описана в `docs/REPORTING.md`.

## Документация

| Документ | О чём |
| --- | --- |
| [`docs/HEADER-AND-FEED.md`](docs/HEADER-AND-FEED.md) | проверка шапки, фида, карточек, корзины и Medusa по отдельности |
| `docs/ENVIRONMENTS.md` | куда имеют право ходить прогоны, как устроен guard по хостам, маркеры и тестовые данные |
| `docs/TEST-PLAN.md` | план тестирования по вехам: §13 — SEO и каталог, §14 — браузерные E2E, §15 — сценарии оформления через API, §16 — тестовые данные и уборка |
| `docs/REPORTING.md` | как прогон попадает на `qa.tamir.rs`: Allure, шаги тестов, `runs.json`, права, почему версии действий зафиксированы |
| `docs/TCMS.md` | Kiwi TCMS на `tcms.tamir.rs`: JSON-RPC `/json-rpc/`, клиент, сидинг каталога, `TCMS_*`, маркер `tcms`, отличия API 17.2 |
| `docs/FINDINGS-frontend-backend.md` | находки на стыке фронтенда и бэкенда, подтверждённые на стенде, и как их обходят тесты |

## Что покрывается

- **M1 — дымовые проверки и контракты (не меняют данных):**
  - [товарный фид Сербии](docs/TEST-PLAN.md#17-товарный-фид-сербии) — RSS, варианты, цены в RSD,
    наличие и фото. Отдельные сценарии сверяют карточки, корзину и управление фидом в Medusa;
  - smoke витрины: `robots.txt`, `sitemap.xml`, редирект корня на локаль, `/rs/catalog`;
  - контракт Medusa: отсутствие `x-publishable-api-key` даёт `400 not_allowed`,
    роут `/api/health` отсутствует (`404`) — health-пробы опираются на рабочую точку
    `/health` (`200`);
  - закрытие стенда от индексации (`noindex`, `robots.txt` без `Sitemap:`);
  - поведение витрины: список каталога, карточка товара, корзина и оформление (SSR),
    поиск, локализация `sr`/`en`;
  - юнит-проверки guard'а по хостам, HTTP-клиента, парсеров и клиента Kiwi TCMS.
- **M2 — браузерные пути покупателя (Playwright):**
  - путь гостя: каталог → карточка товара → корзина → двухшаговое оформление →
    страница заказа → отмена заказа админкой (`tests/e2e/test_guest_shop_journey.py`);
  - путь зарегистрированного покупателя: вход готового тестового аккаунта, заказ со
    страницы товара, отмена — `tests/e2e/test_registered_customer_journey.py`;
    саморегистрация по UI покрыта E2E-32…E2E-34 (`tests/e2e/test_registration_ui.py`):
    капчу Cloudflare Turnstile headless-браузер не проходит, поэтому форма отправляется
    с QA-полем обхода `_qa_captcha_bypass`, а E2E-2 остаётся проверкой того, что без
    обхода шлюз держит;
  - общая шапка и подвал (TB-75, E2E-40) на двух языках, рабочие ссылки телефона и мессенджеров,
    адаптивность на 320–1920 px и стабильное положение контактов при появлении избранного.
    Запуск — `pytest tests/e2e/test_header_contacts.py`;
  - поверхности витрины сверх покупки: фильтры, сортировка и страница каталога,
    поиск из шапки, содержимое карточки товара, избранное, отзывы и голоса за них,
    кабинет (профиль, повтор заказа), переключатель языка, cookie-баннер, чат TAMIR
    и картинки в нём, мобильный вьюпорт 390×844;
  - админка Medusa на хосте API: навигация (E2E-27), отмена тестового заказа
    (E2E-36), назначение временного покупателя администратором, вход с витрины без повторного пароля и отзыв
    прав (E2E-38), плашка привязки к существующему администратору (E2E-39). [Запуск E2E-38 и E2E-39](docs/ENVIRONMENTS.md#e2e-38-назначение-администратора).
- **M3 — сценарии оформления через витринный API (без браузера):**
  `tests/api/test_checkout_scenarios.py`: заказ гостя доходит до магазина и письма,
  количество сверх остатка отвергается, у каждого товара каталога работает страница.
  Рядом — контракты поиска (`tests/api/test_search_api.py`), избранного
  (`tests/api/test_wishlist_api.py`) и картинок в чате
  (`tests/api/test_chat_images.py`), и сценарии саморегистрации, сброса пароля и
  отзыва покупателя (`tests/scenario/`, маркеры `scenario` + `api`).
- **CI:** `qa-unit` (GitHub-hosted, на pull request, `-m unit`) → `qa-smoke`
  (self-hosted runner на staging, `-m "(unit or smoke or api or seo or catalog or
  contract) and not (scenario or e2e)"`) → `qa-e2e` (self-hosted, `-m "e2e or scenario"`, и уборка
  тестовых данных после него) → `qa-report` (GitHub-hosted, там есть Java: общий
  Allure-отчёт, сидинг каталога Kiwi TCMS и перенос результатов) → `qa-tcms`
  (GitHub-hosted, `-m tcms`, проверки интеграции с Kiwi TCMS) → `qa-report-final`
  (GitHub-hosted, пересобирает отчёт из результатов `qa-smoke`, `qa-e2e` и `qa-tcms`,
  артефакт `allure-report-final`) → `qa-publish` (берёт `allure-report-final` и
  выкладывает отчёт в каталог отчётов на staging).
- **Отчёт Allure:** вкладка «Функциональность» строится из реестра
  `qa/report_labels.py` (для каждого тестового файла — русская область и короткая
  проверяемая возможность), листок подписывается первой строкой докстринга теста;
  ручные `@allure.feature`/`@allure.story` в тестах не нужны и только портят
  группировку. Целостность реестра сторожит офлайн-гард
  `pytest tests/unit/test_report_labels.py -m unit`.
- **Kiwi TCMS:** JSON-RPC-клиент, сидинг каталога и синхронизация результатов из
  Allure в тестовый прогон (`scripts/tcms_seed.py`, `scripts/tcms_sync_results.py`),
  читающие проверки (`pytest -m tcms`). Seed и sync выполняются в CI на прогонах
  `main` в джобе `qa-report`, куда стекаются результаты обоих прогонов — и `qa-smoke`,
  и `qa-e2e`. В каталог TCMS попадают только тесты пользовательских сценариев
  (147 из 310): что именно и почему, описано в `docs/TCMS.md`.

## Структура

```
qa/            конфигурация, HTTP-клиент, обёртки витринного и админского API,
               клиент Kiwi TCMS, перехватчик почты, правила витрины, шаги тестов
  seo.py       парсеры `robots.txt`, `X-Robots-Tag` и `<meta name=robots>`
  reviews.py   покупатели и отзывы для сценариев: регистрация с обходом капчи,
               публикация отзыва, состояние модерации, soft-delete
  ui.py        правила поиска элементов на витрине (роли, подписи-регулярки)
  steps.py     fixture `steps`: текст шагов уходит в Allure и в Kiwi TCMS
  report_labels.py
               вкладка «Функциональность» в Allure: реестр областей и историй
               по тестовым файлам + подписи листьев из докстрингов
scripts/       сидинг каталога Kiwi TCMS, перенос результатов в TCMS, уборка QA-данных
tests/
  smoke/       read-only проверки доступности витрины
  api/         контракты Medusa API, сценарии оформления, модерация отзыва,
               проверки Kiwi TCMS (`tcms`)
  e2e/         браузерные пути покупателя и поверхности витрины (`e2e`, `checkout`,
               у части файлов ещё маркер `catalog` — они идут в каталог TCMS)
  scenario/    пользовательские сценарии через API: саморегистрация, сброс пароля,
               отзыв покупателя (маркеры `scenario` + `api`)
  seo/         закрытие non-prod от индексации (маркер `seo`)
  catalog/     поведение витрины: каталог, карточка, корзина, локализация (`catalog`)
  contracts/   consumer-driven контракты ответов store API: pydantic-схемы Medusa 2.13.6
               и тесты CONTRACT-01…10 (маркер `contract`)
  unit/        чистые юнит-проверки guard'а, парсеров, HTTP-клиента и клиента TCMS
docs/          окружения, план тестирования, отчётность, Kiwi TCMS, находки
```
