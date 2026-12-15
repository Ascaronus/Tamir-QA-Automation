# Документация

| Документ | О чём |
| --- | --- |
| [HEADER-AND-FEED.md](HEADER-AND-FEED.md) | шапка TB-75 и фид Сербии, выборочный запуск, диагностика и очистка данных |
| [ENVIRONMENTS.md](ENVIRONMENTS.md) | куда имеют право ходить прогоны и как устроен guard по хостам |
| [REPORTING.md](REPORTING.md) | как прогон попадает на `https://qa.tamir.rs` (Allure, `runs.json`, права) |
| [TCMS.md](TCMS.md) | Kiwi TCMS на `https://tcms.tamir.rs`: JSON-RPC, клиент, сидинг каталога, перенос результатов прогонов, маркер `tcms` |
| [TEST-PLAN.md](TEST-PLAN.md) | план тестирования: что покрываем, номера кейсов E2E/S/CONTRACT, что сознательно не тестируем |
| [FINDINGS-frontend-backend.md](FINDINGS-frontend-backend.md) | находки по витрине и бэкенду: несоответствия контрактов и риски, заведённые баги |

Секретов здесь нет: значения существуют только под именами переменных окружения
(`MEDUSA_PUBLISHABLE_API_KEY`, `TCMS_USER`, `TCMS_PASSWORD`) и приходят из
GitHub Actions secrets или локального `.env`, который лежит в `.gitignore`.
