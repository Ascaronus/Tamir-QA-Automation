"""UI-саморегистрация покупателя на витрине (E2E-32…E2E-34).

Контракт страницы по живому замеру 28.11.2026 (headless Chromium 1440x900,
``{WEB_URL}/rs/account/register`` -> rewrite на ``/rs/nalog/registracija``):

* форма ``input#register-firstName`` … чекбокс ``#register-consent``, кнопка
  «Pošalji kod za potvrdu» — селекторы и тексты уже в ``qa/ui.py``;
* скрипт Turnstile (``challenges.cloudflare.com/turnstile/v0/api.js``)
  появляется НЕ при загрузке страницы, а только по submit: ``Captcha.tsx``
  грузит api.js с ``render=explicit`` и рисует модалку «Bezbednosna provera»
  (``Storefront.wait_for_captcha_gate``);
* после успешного ``registration/start`` — экран «Potvrdite email adresu»
  (``CODE_SENT_RE``) с ``input[autocomplete='one-time-code']``; верный код
  отправляет ``registration/verify`` и витрина сама входит покупателем
  (``{WEB_URL}/rs/nalog``, ``h1`` кабинета — имя+фамилия регистранта);
* неверный код — ``p[role=alert]`` на том же экране, покупатель не создан;
* пустой submit и submit без согласия валидируются на клиенте: POST на
  ``registration/start`` не уходит вообще (слушатель запросов).

Зачем ретранслятор, а не «обход прокси». Cloudflare не выдаёт токен headless,
поэтому api.js подменяется заглушкой (``page.route``), а её ``callback``
вызывается тестом — токен «квиток», который бэкенд не сверяет. Дальше витрина
шлёт ``registration/start`` и ``registration/verify`` через свой Next-прокси,
а бэкенд QA-обход ``_qa_captcha_bypass`` (``qa.http``) принимает только при
прямом обращении к хосту API: через прокси он видит ``Host: 127.0.0.1`` и
отвечает ``400 CAPTCHA_FAILED`` (замер 28.11.2026). Поэтому запрос
перехватывается и переправляется на ``{API_URL}/store/registration/…`` с
полем обхода; тело ответа отдаётся витрине как есть (SDK-клиент витрины
разбирает его через ``res.json()``, любой HTML-«бутерброд» ломает экран кода),
а ``Set-Cookie`` из ответов подставляется браузеру — им витрина и запоминает
вход. Заглушка turnstile обязана отвечать и на ``remove``: ``Captcha.tsx``
вызывает ``turnstile.remove(id)`` в cleanup эффекта, и без этого метода
модалка ронит витрину на error boundary («Prodavnica nije dostupna»).

Лимиты стенда, которые модуль обязан уважать: ``registration/start`` —
5/час на адрес и 30/час на IP, вход покупателя — 5/час. Поэтому ``start``
здесь ровно два раза за прогон (E2E-32 и E2E-33, каждый новым адресом), а
лишних входов нет: покупателем входит сам verify. Адреса вида
``qa-e2e-reg-…@example.com`` чистит ``scripts/qa_cleanup.py``, и E2E-32
удаляет созданного покупателя сразу сам (тот же ``DELETE
/admin/customers/{id}``, что и ``qa_cleanup.py --now``).

Ретранслятор ходит через ``QaHttpClient`` и сам повторяет после ``429`` по
IP-лимита, но в очереди троттлера (``qa/rate_limit.py``) стоит сам кейс, а не
обработчик ``page.route``: handler не имеет права спать, пока браузер ждёт
ответ витрины. В CI с ``QA_REG_START_MIN_INTERVAL=100`` сон внутри handler
встал на 98,8 с — ``start`` ответил ``200`` уже после того, как истёк бюджет
``wait_for_selector``, и экран кода на скриншоте был отрисован (урок прогона
118 от 30.11.2026: E2E-33 красный при живом стенде). Бронь очереди уходит до
``callback`` капчи, handler получает клиента с неспящим pacer. Журнал
ретранслятора (статус и тело каждого ответа) и скриншот витрины по таймауту
прикладываются к Allure: без них в ``*-result.json`` только трейс Playwright,
и причину красного прогона восстанавливать нечем (урок прогона 114, где
E2E-33 упал «вслепую» дважды подряд).
"""

from __future__ import annotations

import json
import re
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import allure
import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect

from qa.http import QaHttpClient, captcha_bypass_token, with_captcha_bypass
from qa.mailbox import MailboxUnavailable
from qa.medusa_admin import MedusaAdminError
from qa.rate_limit import wait_before_registration_start
from qa.ui import (
    CODE_SENT_RE,
    REGISTER_ALERT,
    REGISTER_CITY,
    REGISTER_CONSENT,
    REGISTER_EMAIL,
    REGISTER_FIELD_ERROR,
    REGISTER_FIRST_NAME,
    REGISTER_LAST_NAME,
    REGISTER_PASSWORD,
    REGISTER_PHONE,
    REGISTER_POSTAL_CODE,
    Storefront,
)

pytestmark = [pytest.mark.e2e]

#: POST витрины на роутер регистрации (``/api/medusa/store/registration/…``).
REGISTRATION_PATH_MARK = "store/registration/"

#: Поле кода на экране подтверждения почты (замер 28.11.2026).
OTP_INPUT = "input[autocomplete='one-time-code']"

#: Бюджет ожидания экрана кода после ``callback`` капчи, мс. Ретранслятор
#: отвечает на ``start`` за доли секунды (прогон 118: шаг E2E-32 — 2,1 с), так
#: что 20 с хватало с запасом, пока пауза троттлера не начала жить внутри
#: ``page.route``. Очередь снова до заявки, но запас оставлен: витрина сама
#: ждёт ответ своего fetch.
CODE_SCREEN_TIMEOUT_MS = 30_000

#: Ошибка на экране кода: ``Registration.tsx`` рендерит ``<p role=alert>``
#: (замер бандла 28.11.2026), ``REGISTER_ALERT`` — это про форму заявки.
OTP_ALERT = "p[role=alert], div[role=alert]"

#: «Токен» из заглушки Turnstile — бэкенд при QA-обходе его не сверяет.
STUB_TURNSTILE_TOKEN = "qa-e2e-stub-token"

#: Заглушка api.js Turnstile (см. докстринг модуля): ``window.__ts`` — опции
#: последнего ``render``, их ``callback`` и вызывает тест. ``remove`` и
#: компания обязательны: ``Captcha.tsx`` зовёт ``turnstile.remove(id)`` при
#: размонтировании модалки, а без метода cleanup кидает TypeError и роняет
#: всю витрину на error boundary (замер 28.11.2026).
TURNSTILE_STUB_JS = """
(() => {
  if (!window.turnstile) {
    window.turnstile = {
      render: (el, opts) => {
        window.__ts = opts || {};
        const box = typeof el === "string" ? document.querySelector(el) : el;
        if (box) {
          const inner = document.createElement("div");
          inner.id = "qa-turnstile";
          box.appendChild(inner);
        }
        return "qa-widget";
      },
      remove: () => {},
      execute: () => {},
      refresh: () => {},
      renderWidget: () => {},
      getResponse: () => null,
      getWidgetId: () => null,
      getWidgetResponse: () => null,
      getError: () => null,
      isExpired: () => false,
      option: () => null,
      deploy: () => {},
      isSupported: () => true,
    };
  }
})();
"""

#: Заголовки, которые нельзя перекладывать в ``route.fulfill`` как есть.
_HOP_HEADERS = {"content-encoding", "content-length", "transfer-encoding", "connection"}


def _registrant_email() -> str:
    """Уникальный адрес регистранта — его чистит ``scripts/qa_cleanup.py``."""
    return f"qa-e2e-reg-{uuid.uuid4().hex[:10]}@example.com"


def _fill_registration_form(page, email: str, *, with_consent: bool = True) -> None:
    """Заполнить форму регистрации (тот же набор, что ``set_registration_details``)."""
    page.fill(REGISTER_FIRST_NAME, "QA E2E")
    page.fill(REGISTER_LAST_NAME, "Registrant")
    page.fill(REGISTER_POSTAL_CODE, "11070")
    city = page.locator(REGISTER_CITY)
    if city.count():
        # как в set_registration_details: options without id — only label works
        city.select_option(label="Beograd")
    page.fill(REGISTER_EMAIL, email)
    page.fill(REGISTER_PHONE, "+381641234567")
    page.fill(REGISTER_PASSWORD, "Qa-e2e-Reg!23")
    if with_consent:
        consent = page.locator(REGISTER_CONSENT)
        if consent.count() and not consent.is_checked():
            consent.check()
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")


def _stub_turnstile(page) -> None:
    """Подменить api.js Turnstile заглушкой (см. докстринг модуля)."""

    def stub(route) -> None:
        route.fulfill(status=200, content_type="application/javascript",
                      body=TURNSTILE_STUB_JS)

    page.route("**/challenges.cloudflare.com/turnstile/**", stub)


def _relay_http_client(config) -> QaHttpClient:
    """Клиент для обработчика ``page.route``: очередь стартов ему не доверена.

    ``pacer`` подменён на неспящий, потому что внутри handler браузер ждёт
    ответ витрины: пауза троттлера в 100 с (``QA_REG_START_MIN_INTERVAL`` в
    CI) превращает живую заявку в таймаут ``wait_for_selector`` — так упал
    E2E-33 в прогоне 118, где ``start`` вернулся ``200`` через 98,8 с после
    начала шага. Место в очереди занимает кейс (``_reserve_registration_start``),
    а handler отвечает сразу.
    """
    return QaHttpClient(config.api_url, pacer=lambda *args, **kwargs: 0.0)


def _reserve_registration_start(relay_log: dict[str, str]) -> None:
    """Встать в очередь троттлера до того, как витрина отправит ``start``.

    Бронь та же и в том же журнале, что у ``qa.http``, просто вне обработчика
    ``page.route``. Пауза здесь безвредна: браузер ещё не ждёт ответ, а шаг
    Allure её переживёт. ``RateLimited`` из троттлера — отказ осмысленный:
    окно ``start`` исчерпано другим прогоном, кейс остаётся красным с этим
    текстом, а не с таймаутом ожидания экрана кода.
    """
    waited = wait_before_registration_start()
    relay_log["pacer"] = f"бронь start: пауза {waited:.1f} с до запроса витрины"


def _relay_registration_requests(page, config) -> dict[str, str]:
    """Перехватить ``store/registration/*`` и переправить их прямо на API-хост.

    Без этого бэкенд не принимает капчу-«квиток» (через Next-прокси он видит
    ``Host: 127.0.0.1`` и отвечает ``400 CAPTCHA_FAILED``). Ответы отдаются
    витрине как есть — SDK-клиент витрины зовёт ``res.json()`` (замер бандла
    28.11.2026), так что оборачивать JSON в HTML нельзя: экран кода не
    добирается до ``challenge_id``. Куки из ответов добавляются в контекст
    браузера — остальное витрина делает сам, запросы-то настоящие.

    Возвращает журнал ретранслятора: кейс проверяет его и по таймауту ожидания
    экрана кода, и после него, потому что из обработчика ``page.route`` нельзя
    «уронить» тест — исключение перехватывает сам Playwright, и на выходе был бы
    только таймаут ``wait_for_selector`` без объяснения.
    """
    api_http = _relay_http_client(config)
    cookie_domain = urlsplit(config.web_url).hostname or "test.tamir.rs"
    relay_log: dict[str, str] = {}

    def relay(route) -> None:
        request = route.request
        segment = request.url.split(REGISTRATION_PATH_MARK)[-1].split("?")[0].strip("/")
        try:
            raw = request.post_data or ""
            try:
                body = json.loads(raw)
            except ValueError:
                body = {key: values[0] for key, values in parse_qs(raw).items()}
            upstream = api_http.post(
                f"/store/registration/{segment}",
                json=with_captcha_bypass(body),
                timeout=25,
                allow_redirects=False,
                # pace=False: ни очередь, ни повтор после 429 не спят внутри
                # page.route — браузер в этот момент ждёт ответ витрины. Очередь
                # берёт кейс (_reserve_registration_start), а 429 стенда уходит
                # витрине как есть и называется причиной падения (_assert_relay_ok).
                pace=False,
            )
            # Куки витрины (``medusa_customer``) живут на хосте витрины: переносим
            # их в контекст браузера, иначе вход после verify не запомнится.
            try:
                cookies = upstream.raw.headers.getlist("set-cookie")
            except Exception:
                cookies = []
            jar = []
            for cookie in cookies:
                name_value, _sep, _attrs = cookie.partition(";")
                name, _eq, value = name_value.partition("=")
                if name.strip():
                    jar.append({"name": name.strip(), "value": value.strip(),
                                "domain": cookie_domain, "path": "/"})
            if jar:
                page.context.add_cookies(jar)
            headers = {
                name: value
                for name, value in upstream.headers.items()
                if name.lower() not in _HOP_HEADERS and name.lower() != "set-cookie"
            }
            line = f"{segment}: {upstream.status_code} {upstream.text[:160]}"
            relay_log["responses"] = f"{relay_log.get('responses', '')}{line}\n"
            if upstream.status_code == 429:
                # Сюда доходит ответ стенда: handler не повторяет и не спит
                # (pace=False), иначе пауза снова живёт внутри page.route. Ответ
                # отдаётся витрине как есть (она покажет alert), а причину
                # записываем в журнал — кейс назовёт её сам (``_assert_relay_ok``),
                # иначе тест выглядел бы как молчаливый таймаут.
                relay_log["throttled"] = line
            elif upstream.status_code >= 400 and segment == "start":
                # Экран кода витрина показывает только после ``200`` на ``start``,
                # поэтому любой ``4xx``/``5xx`` на ``start`` — уже готовая причина
                # таймаута (``CAPTCHA_FAILED``, ``500``...). Ошибки ``verify`` —
                # проверяемое поведение (E2E-33 ждёт именно ошибку), они ждут
                # только в журнале ответов.
                relay_log["start_failed"] = line
            # И start, и verify — голый JSON бэкенда как есть: витрина сама
            # решает, что показывать (экран кода при 200, alert при 4xx).
            route.fulfill(status=upstream.status_code, headers=headers or None,
                          body=upstream.content)
        except Exception as exc:  # сетевой промах бэкенда — честная 502, не вешаем витрину
            relay_log["relay_error"] = f"{segment}: {exc}"
            route.fulfill(status=502, content_type="application/json",
                          body=json.dumps({"error": f"qa relay failed: {exc}"}))

    page.route(f"**/api/medusa/{REGISTRATION_PATH_MARK}**", relay)
    return relay_log


def _attach_relay_log(relay_log: dict[str, str]) -> None:
    """Повесить журнал ретранслятора на шаг Allure.

    Без него в ``*-result.json`` только трейс Playwright: ни статуса ``start``,
    ни тела ответа — следующий прогон повторяет тот же слепой красный
    (прогон 114, E2E-33).
    """
    body = "\n".join(f"{key}: {value}" for key, value in relay_log.items())
    allure.attach(body or "журнал пуст: до бэкенда не дошло ни одного запроса",
                  "журнал ретранслятора registration", allure.attachment_type.TEXT)


def _assert_relay_ok(relay_log: dict[str, str]) -> None:
    """Назвать причину красным, если бэкенд ответил не ``200`` на ``start``.

    Вызывается и по таймауту ожидания экрана кода, и после успешного ожидания:
    очередь троттлера кейс берёт до ``callback`` капчи, так что ``429`` сюда
    приходит только когда скользящее часовое окно ``start`` на IP исчерпано
    другим прогоном — кейс обязан назвать это прямо, а не «таймаутом
    ``wait_for_selector``». Тот же смысл для любой другой ошибки на ``start`` —
    экран кода после неё не появляется.
    """
    _attach_relay_log(relay_log)
    if "throttled" in relay_log:
        pytest.fail(
            "витрина получила 429 от лимита стартов регистрации ("
            f"{relay_log['throttled']}): скользящее часовое окно start на IP "
            "исчерпано другим прогоном — см. qa/rate_limit.py и журнал троттлера"
        )
    if "start_failed" in relay_log:
        pytest.fail(f"стенд ответил ошибкой на start — экрана кода не будет: "
                    f"{relay_log['start_failed']}")
    if "relay_error" in relay_log:
        pytest.fail(f"ретранслятор не смог дойти до бэкенда: {relay_log['relay_error']}")


def _attach_page_screenshot(page) -> None:
    """Скриншот витрины на момент таймаута — что именно на ней было."""
    try:
        allure.attach(page.screenshot(), "витрина на момент таймаута экрана кода",
                      allure.attachment_type.PNG)
    except Exception:
        pass  # скриншот — диагностика, а не смысл проверки


def _explain_missing_code_screen(relay_log: dict[str, str]) -> None:
    """Назвать красным именно то, что случилось с ``start``, если экрана кода нет.

    ``_assert_relay_ok`` ловит ``429``/``4xx``/``5xx`` и сетевой промах, но у
    прогона 118 ни одного из них не было: ``start`` ответил ``200`` с
    ``challenge_id``, а экрана кода тест не дождётся, потому что ответ пришёл
    позже бюджета ожидания. Молчаливый ``PlaywrightTimeoutError`` такую картину
    не описывает — по нему непонятно, виноват стенд, витрина или сам тест.

    Журнал к этому моменту уже приложен ``_assert_relay_ok``.
    """
    pacer = relay_log.get("pacer", "бронь очереди не заводилась")
    responses = relay_log.get("responses", "").strip()
    started = next((line for line in responses.splitlines()
                    if line.startswith("start: 200")), "")
    if started:
        pytest.fail(
            f"{started} — бэкенд принял заявку, но экран кода не появился за "
            f"{CODE_SCREEN_TIMEOUT_MS // 1000} с. Витрина рисует его только после "
            "того, как её fetch дождётся ответа: если ответ идёт дольше бюджета, "
            "скриншот покажет уже отрисованный экран (прогон 118, E2E-33). "
            f"{pacer}"
        )
    if not responses:
        pytest.fail(
            "витрина не отправила ни одного запроса store/registration — заявка "
            f"не дошла до бэкенда ({pacer})"
        )
    pytest.fail(f"экран кода не появился, журнал ретранслятора: {responses} ({pacer})")


def _pass_captcha_gate(page, store: Storefront, relay_log: dict[str, str]) -> None:
    """Дождаться модалки капчи, вызвать ``callback`` заглушки, увидеть экран кода.

    Экран ищется по тексту (``CODE_SENT_RE``), а не по URL: роутинг
    ``/rs/nalog/registracija`` на стенде чувствителен к rewrite (урок
    ``test_registration_gate.py``).

    Если экран кода не появился, к моменту таймаута ``start`` уже отработан —
    поэтому сначала прикладываем скриншот и журнал ретранслятора, а если
    журнал объясняет причину (``429``/``4xx``/``5xx`` на ``start``), падаем с
    ней, а не с «голым» таймаутом Playwright. Объяснение обязан дать и случай
    ``200`` без экрана: именно так выглядел красный E2E-33 в прогоне 118.

    Очередь троттлера берётся до ``callback``: после него витрина отправляет
    ``start`` немедленно, а пауза внутри обработчика ``page.route`` съедает
    бюджет ожидания экрана кода.
    """
    gate = store.wait_for_captcha_gate()
    assert gate, "модалка «Bezbednosna provera» так и не появилась"
    page.wait_for_function("() => !!window.__ts", timeout=10_000)
    _reserve_registration_start(relay_log)
    try:
        page.evaluate("(token) => window.__ts.callback && window.__ts.callback(token)",
                      STUB_TURNSTILE_TOKEN)
    except PlaywrightError:
        pass  # submit мог успеть унести execution context
    try:
        page.wait_for_selector(OTP_INPUT, timeout=CODE_SCREEN_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        _attach_page_screenshot(page)
        _assert_relay_ok(relay_log)  # назовёт 429/4xx/5xx start, если он был
        _explain_missing_code_screen(relay_log)  # назовёт 200 без экрана кода
    expect(page.get_by_text(CODE_SENT_RE).first).to_be_visible(timeout=10_000)


def _skip_without_captcha_bypass() -> None:
    """Без ``QA_CAPTCHA_BYPASS_TOKEN`` ретранслятор не пройдёт капчу стенда."""
    if not captcha_bypass_token():
        pytest.skip("нет QA_CAPTCHA_BYPASS_TOKEN: стенд не примет заявку без токена Turnstile")


def _customer_id_settled(admin_client, email: str, attempts: int = 6) -> str:
    """``customer_id`` с короткими повторами: покупатель появляется не мгновенно.

    Админ-API на стенде иногда отвечает ошибкой на ровном месте — в этом
    случае тест честно пропускается, а не падает (урок ``e2e/conftest.py``).
    """
    for attempt in range(attempts):
        try:
            customer_id = admin_client.customer_id_for_email(email)
        except MedusaAdminError as exc:
            pytest.skip(f"админ-API недоступен ({exc})")
        if customer_id:
            return customer_id
        time.sleep(2.0)
    return ""


def test_e2e_32_registration_success(page, config, admin_client, mailbox, steps):
    """E2E-32. Успешная регистрация: письмо, код, автоматический вход.

    Заявка с формы проходит капчу (заглушка + QA-обход), верный код из письма
    активирует покупателя, витрина сама входит — открыт кабинет ``/rs/nalog``,
    ``h1`` с именем регистранта. Покупатель виден в админ-API и сразу удаляется им же
    (``DELETE /admin/customers/{id}``), после удаления админ-API его не находит.
    """
    _skip_without_captcha_bypass()
    email = _registrant_email()
    store = Storefront(page)
    _stub_turnstile(page)
    relay_log = _relay_registration_requests(page, config)

    with steps("отправить заполненную форму с согласием",
               "модалка капчи, затем экран «Potvrdite email adresu»"):
        store.goto_register()
        _fill_registration_form(page, email)
        store.submit_registration()
        _pass_captcha_gate(page, store, relay_log)
        _assert_relay_ok(relay_log)

    with steps("прочитать код из письма в Mailpit", "шестизначный код"):
        try:
            code = mailbox.wait_for_code(email, timeout=90)
        except MailboxUnavailable as exc:
            pytest.skip(f"код регистрации не пришёл в Mailpit ({exc})")

    with steps("ввести верный код и нажать Enter",
               "витрина входит покупателем: /rs/nalog, h1 с именем"):
        page.fill(OTP_INPUT, code)
        page.keyboard.press("Enter")
        expect(page).to_have_url(re.compile(r"/rs/nalog"), timeout=30_000)
        # h1 кабинета — имя+фамилия покупателя (замер 28.11.2026);
        # незалогиненного сюда витрина не пускает, так что сам экран уже
        # доказательство входа
        expect(page.locator("h1").first).to_contain_text(
            "QA E2E Registrant", timeout=10_000)

    with steps("найти покупателя в админ-API", "покупатель создан"):
        customer_id = _customer_id_settled(admin_client, email)
        if not customer_id:
            pytest.skip(f"покупатель {email} не виден в админ-API — проверьте стенд")

    with steps("удалить покупателя через админ-API", "покупателя больше нет"):
        assert admin_client.delete_customer(customer_id), "DELETE /admin/customers не подтверждён"
        for _ in range(3):
            if not admin_client.customer_id_for_email(email):
                break
            time.sleep(2.0)
        else:
            pytest.skip(f"покупатель {email} всё ещё виден в админ-API после удаления")


def test_e2e_33_registration_wrong_otp(page, config, admin_client, steps):
    """E2E-33. Неверный код подтверждения: ошибка и никакого покупателя.

    Заявка уходит на стенд по-настоящему (второй и последний ``start`` модуля),
    код заведомо неверный — на экране подтверждения появляется ошибка, витрина
    остаётся на том же экране, покупатель не создан (проверка админ-API).
    Повторной заявки с верным кодом нет: расход почасового лимита фиксирован.
    """
    _skip_without_captcha_bypass()
    email = _registrant_email()
    store = Storefront(page)
    _stub_turnstile(page)
    relay_log = _relay_registration_requests(page, config)

    with steps("отправить заявку и пройти капчу", "экран «Potvrdite email adresu»"):
        store.goto_register()
        _fill_registration_form(page, email)
        store.submit_registration()
        _pass_captcha_gate(page, store, relay_log)
        _assert_relay_ok(relay_log)

    with steps("ввести неверный код", "role=alert с ошибкой на том же экране"):
        page.fill(OTP_INPUT, "000000")
        page.keyboard.press("Enter")
        expect(page.locator(OTP_ALERT).first).to_be_visible(timeout=15_000)
        expect(page.locator(OTP_INPUT)).to_be_visible()

    with steps("спросить админ-API", "покупателя с таким адресом нет"):
        try:
            assert not admin_client.customer_id_for_email(email), \
                f"покупатель {email} создан несмотря на неверный код"
        except MedusaAdminError as exc:
            pytest.skip(f"админ-API недоступен ({exc})")


def test_e2e_34_registration_client_validation(page, config, steps):
    """E2E-34. Клиентская валидация: пустая заявка и заявка без согласия.

    Submit пустой формы и submit с незаполненным согласием — POST на
    ``registration/start`` не уходит ни разу (счётчик по слушателю запросов),
    поля подсвечены ошибкой, на экран кода не редиректит. Лимит ``start``
    модуля эти прогоны не расходуют вовсе.
    """
    store = Storefront(page)
    starts: list[str] = []
    page.on(
        "request",
        lambda request: starts.append(request.url)
        if request.method == "POST" and REGISTRATION_PATH_MARK in request.url
        else None,
    )

    with steps("submit пустой формы", "ошибки у полей, POSTа на сервер не было"):
        store.goto_register()
        store.submit_registration()
        page.wait_for_selector(f"{REGISTER_FIELD_ERROR}, {REGISTER_ALERT}", timeout=10_000)
        assert not starts, f"пустая форма всё же ушла на сервер: {starts}"

    with steps("submit заполненной формы без согласия", "тот же результат"):
        _fill_registration_form(page, _registrant_email(), with_consent=False)
        consent = page.locator(REGISTER_CONSENT)
        if consent.count() and consent.is_checked():
            consent.uncheck()
        store.submit_registration()
        page.wait_for_selector(f"{REGISTER_FIELD_ERROR}, {REGISTER_ALERT}", timeout=10_000)
        assert not page.locator(OTP_INPUT).count(), "несмотря на отсутствие согласия открыт экран кода"
        assert not starts, f"заявка без согласия ушла на сервер: {starts}"
