"""Общие помощники сценариев про отзывы.

На стенде отзыв создаётся только витринным API (``POST /store/reviews``) и только
с обходом Cloudflare Turnstile, а гасится — админ-API мягким удалением: жёсткого
удаления в продукте нет. Поэтому и заведение покупателя, и публикация, и уборка
нужны всем сценариям отзывов, а не одному файлу. Здесь то, что эти сценарии
делают одинаково:

* обход капчи и покупатель, активированный по OTP-письму (``qa.mailbox``);
* ``POST /store/reviews`` и ``GET /store/reviews`` — публикация глазами витрины,
  которая отдаёт исключительно ``published``;
* ``GET /admin/reviews`` и ``POST /admin/reviews/<id>`` — отзыв читает и правит
  модератор;
* ``version`` — оптимистичная блокировка: отзыв, созданный через API витрины,
  стартует с ``version = 0`` (сиды стенда — с ``1``), и любая правка обязана
  прийти с актуальным номером, иначе ``409 REVIEW_CHANGED``.

Продуктовые отказы здесь не прячутся: ``503 REVIEWS_UNAVAILABLE`` (TB-26)
возвращается наружу как данные, а решение «skip или провал» принимает тест.
"""

from __future__ import annotations

import uuid
from typing import Any, Callable, Optional

import requests

from qa.http import CAPTCHA_BYPASS_ENV, captcha_bypass_token, with_captcha_bypass
from qa.medusa_admin import MedusaAdminError

#: товар каталога стенда (после пересидинга 2026-11 каталог получил новые id;
#: старого ``prod_0101H...`` больше нет — ``404 PRODUCT_NOT_FOUND``)
REVIEW_PRODUCT_ID = "prod_01M4R26AQMQTKE7PHGQV0F3TC5"

#: текст отзыва: один и тот же у всех сценариев, чтобы его было легко найти
#: в админке и отличить от покупательских строк стенда
REVIEW_BODY = "QA scenario review: quality feels solid, delivery was on time."


def captcha_bypass_hint() -> str:
    """Пустая строка, если обход Turnstile настроен; иначе текст для ``pytest.skip``.

    Заведение покупателя и пост отзыва идут через виджет капчи, который
    автоматизация пройти не может, поэтому без токена обхода сценария нет.
    """
    if captcha_bypass_token():
        return ""
    return f"{CAPTCHA_BYPASS_ENV} не задана: обойти Turnstile нечем"


def http_of(api_client) -> Any:
    """``MedusaStoreClient`` — обёртка; POST/GET с заголовками живут в ``.client``."""
    return api_client.client


def bearer(token: str) -> dict[str, str]:
    """Заголовок авторизации покупателя."""
    return {"Authorization": f"Bearer {token}"}


def admin_headers(admin_client) -> dict[str, str]:
    """Заголовок модератора для прямых вызовов админ-API."""
    return {"Authorization": f"Bearer {admin_client.login()}"}


def new_email(prefix: str, run_tag: str) -> str:
    """Уникальный на прогон адрес покупателя (отзыв привязан к паре товар/покупатель)."""
    return f"{prefix}-{run_tag}-{uuid.uuid4().hex[:8]}@example.com"


def register_and_login(api_client, mailbox, email: str, steps: Callable, *, password: str | None = None) -> str:
    """Заводит покупателя по OTP-коду из письма и возвращает Bearer-токен входа."""
    http = http_of(api_client)
    password = password or f"Qa!{uuid.uuid4().hex}x"

    with steps("зарегистрировать покупателя", "start вернул 200"):
        response = http.post(
            "/store/registration/start", json=with_captcha_bypass({"email": email})
        )
        assert response.status_code == 200, (
            f"start регистрации вернул {response.status_code}: {http.json_of(response)!r}"
        )
        challenge_id = str(http.json_of(response).get("challenge_id") or "")
        assert challenge_id, "регистрация без challenge_id"

    with steps("активировать покупателя по коду из письма", "200 и verified = true"):
        code = mailbox.wait_for_code(email)
        response = http.post(
            "/store/registration/verify",
            json={
                "email": email,
                "challenge_id": challenge_id,
                "code": code,
                "password": password,
                "first_name": "QA",
                "last_name": "Review",
                "phone": "+381 64 1234567",
                "postal_code": "11070",
                "city": "Beograd",
                "country_code": "rs",
                "terms_accepted": True,
            },
        )
        assert response.status_code == 200, (
            f"verify регистрации вернул {response.status_code}: {http.json_of(response)!r}"
        )

    with steps("войти покупателем", "emailpass отдаёт token"):
        response = http.post("/auth/customer/emailpass", json={"email": email, "password": password})
        assert response.status_code == 200, (
            f"вход свежего покупателя не прошёл: {response.status_code} {response.text!r}"
        )
        logged_in = http.json_of(response)
        token = str(logged_in.get("token") or logged_in.get("access_token") or "")
        assert token, f"в ответе входа нет token: {sorted(logged_in)!r}"
        return token


def publish_review(api_client, token: str, *, product_id: str, rating: int = 5,
                   body: str = REVIEW_BODY) -> dict[str, Any]:
    """``POST /store/reviews`` телом с обходом капчи; возвращает объект отзыва.

    Ответ ``201`` обязателен: без своего отзыва сценарий модерации не собрать,
    а молча пропустить такое — значит потерять проверку модерации целиком.
    """
    http = http_of(api_client)
    response = http.post(
        "/store/reviews",
        json=with_captcha_bypass({"product_id": product_id, "rating": rating, "body": body}),
        headers=bearer(token),
    )
    assert response.status_code == 201, (
        f"POST /store/reviews вернул {response.status_code}: {http.json_of(response)!r}"
    )
    review = (http.json_of(response) or {}).get("review") or {}
    assert str(review.get("id") or "").startswith("rev_"), f"id отзыва в ответе: {review!r}"
    return review


def store_reviews(api_client, product_id: str) -> dict[str, Any]:
    """Список отзывов товара глазами покупателя — именно его отдаёт карточка товара."""
    return api_client._get(f"/store/reviews?product_id={product_id}&offset=0")


def review_ids_on_store(api_client, product_id: str) -> list[str]:
    """id отзывов, которые витрина отдаёт по товару (там только ``published``)."""
    return [str(item.get("id") or "") for item in store_reviews(api_client, product_id).get("reviews") or []]


def review_on_store(api_client, review_id: str, product_id: str) -> bool:
    """Видит ли витрина отзыв (в ``GET /store/reviews`` выходят только ``published``)."""
    return review_id in review_ids_on_store(api_client, product_id)


def find_admin_review(client, headers: dict[str, str], review_id: str) -> tuple[Optional[dict], int, Any]:
    """Строка отзыва в ``GET /admin/reviews``; ``(None, код, тело)``, если строки нет.

    Свежий отзыв админка отдаёт первым, но список листается, поэтому проходим
    до трёх страниц по 100. Если вместо списка пришла ошибка (``503
    REVIEWS_UNAVAILABLE``), возвращаем её код и тело — по ним видно, что
    модерация лежит (TB-26), а не то, что отзыва просто нет.
    """
    for offset in (0, 100, 200):
        response = client.get(
            f"/admin/reviews?limit=100&offset={offset}&fields=id,status,version",
            headers=headers,
            publishable_key=False,
        )
        body = client.json_of(response) or {}
        rows = body.get("reviews")
        if not isinstance(rows, list):
            return None, response.status_code, body
        for row in rows:
            if str(row.get("id")) == review_id:
                return row, response.status_code, body
        if len(rows) < 100:
            break
    return None, 200, None


def moderation_state(admin_client) -> tuple[bool, str]:
    """Жива ли модерация отзывов: ``(да, "")`` или ``(нет, текст для skip)``.

    Проверка идёт до создания отзыва: без ``GET /admin/reviews`` погасить свой
    отзыв нечем, а неубранный отзыв остаётся опубликованным на витрине стенда.
    """
    client = admin_client.client
    try:
        response = client.get(
            "/admin/reviews?limit=1&offset=0&fields=id,status,version",
            headers=admin_headers(admin_client),
            publishable_key=False,
        )
    except (requests.RequestException, MedusaAdminError) as exc:
        return False, f"GET /admin/reviews не ответил: {exc}"
    if response.status_code in (200, 201):
        return True, ""
    body = client.json_of(response) or {}
    code = body.get("code") or body.get("error_code") or body.get("message") or "?"
    hint = " — см. TB-26 (модератор без карточки покупателя)" if response.status_code == 503 else ""
    return False, f"GET /admin/reviews вернул {response.status_code} {code}{hint}"


def post_review_status(admin_client, review_id: str, payload: dict[str, Any]) -> tuple[int, Any]:
    """``POST /admin/reviews/<id>`` сырьём: нужны и код ответа, и тело с ``error_code``.

    ``MedusaAdminClient.post`` при ошибке возвращает ``None`` и не даёт прочитать
    код ошибки, поэтому шаг идёт прямо через HTTP-транспорт. Секреты не печатаем.
    """
    client = admin_client.client
    response = client.post(
        f"/admin/reviews/{review_id}",
        json=payload,
        headers=admin_headers(admin_client),
        publishable_key=False,
    )
    return response.status_code, client.json_of(response)


def soft_delete_review(admin_client, review_id: str) -> str:
    """Гасит отзыв мягким удалением и проверяет, что он ушёл; "" если вышло.

    ``POST /admin/reviews/<id>`` сверяет ``version`` с текущей строкой: не
    совпала — ``409 REVIEW_CHANGED``. Отзыв, созданный через API витрины,
    стартует с ``version = 0`` (сиды стенда — с ``1``), поэтому сначала берём
    актуальную ``version`` из админ-списка, а её номер и запасные версии.
    После правки строка обязана исчезнуть из админ-списка или перестать быть
    ``published`` — это и проверяем, поэтому протекающий отзыв тест не спрячет.
    """
    client = admin_client.client
    last_status = 0
    try:
        headers = admin_headers(admin_client)
        row, list_status, _ = find_admin_review(client, headers, review_id)
        if row is None and list_status not in (200, 201):
            return (
                f"GET /admin/reviews вернул {list_status}: удалить и проверить отзыв "
                "нечем — см. TB-26"
            )
        versions: list[int] = []
        if isinstance(row, dict) and isinstance(row.get("version"), int):
            versions.append(row["version"])
        versions.extend([0, 1, 2, 3])
        for version in dict.fromkeys(versions):
            last_status, body = post_review_status(
                admin_client, review_id, {"status": "deleted", "version": version}
            )
            if last_status in (200, 201) and isinstance(body, dict) and body.get("success"):
                break

        row, list_status, _ = find_admin_review(client, headers, review_id)
        if row is None:
            if list_status in (200, 201):
                return ""
            return (
                f"проверить уборку не удалось: GET /admin/reviews вернул {list_status} "
                "— см. TB-26"
            )
        status = str(row.get("status") or "")
        if status != "published":
            return ""
        return (
            f"отзыв {review_id} остался status = published "
            f"(POST /admin/reviews/{review_id} вернул {last_status})"
        )
    except (requests.RequestException, MedusaAdminError) as exc:  # сеть/таймаут — не провал сценария
        return f"уборка не выполнена: {exc}"
    return (
        f"POST /admin/reviews/{review_id} (status = deleted) вернул {last_status}: "
        "права модератора есть только у admin@tamir.local, а у учётки прогона их нет"
    )
