"""S1-7. Модерация отзыва: hide → проверит витрину → restore.

Сценарий про то, что делает лавка, когда отзыв ей не нравится: модератор прячет его
через админ-API, витрина перестаёт его отдавать, а потом отзыв возвращают на место.
Проверяются три вещи сразу:

* ``GET /admin/reviews`` отдаёт отзывы с ``status`` и ``version``;
* ``POST /admin/reviews/<id>`` телом ``{"status": ..., "version": ...}`` меняет только
  статус, а витрина (``GET /store/reviews``) показывает исключительно ``published``;
* оптимистичная блокировка: запрос со старым ``version`` отбит кодом ``409`` и
  ``REVIEW_CHANGED``, то есть два модератора не перетирают правки друг друга.

Отзыв тест создаёт сам — свои данные, а не чужие строки стэнда: раньше сценарий
брал первый попавшийся ``published`` и на стенде без опубликованных отзывов
просто пропускался. Поэтому сначала регистрация покупателя по OTP-письму и
``POST /store/reviews`` с обходом Turnstile (см. ``qa.reviews``), и только потом
модерация. За собой тестирующий гасит свой отзыв мягким удалением ``{"status":
"deleted", "version": N}`` и проверяет, что он исчез: на стенде не остаётся ни
мусора, ни изменённых чужих строк. Если модерация отзывов лежит (``503
REVIEWS_UNAVAILABLE``, см. TB-26), погасить отзыв нечем — сценарий пропускается,
а не оставляет на витрине неубранную запись.
"""

from __future__ import annotations

from typing import Any

import allure
import pytest

from qa.reviews import (
    REVIEW_BODY,
    REVIEW_PRODUCT_ID,
    admin_headers,
    captcha_bypass_hint,
    find_admin_review,
    moderation_state,
    new_email,
    post_review_status,
    publish_review,
    register_and_login,
    review_on_store,
    soft_delete_review,
    store_reviews,
)

pytestmark = [pytest.mark.scenario]


def _admin_row(admin_client, review_id: str) -> tuple[Any, int, Any]:
    """Строка своего отзыва в ``GET /admin/reviews`` — из неё берут ``version``."""
    return find_admin_review(admin_client.client, admin_headers(admin_client), review_id)


@allure.story("Модерация отзыва")
@allure.severity(allure.severity_level.CRITICAL)
def test_hide_review_then_restore(api_client, admin_client, mailbox, run_tag, steps):
    """Лавка прячет отзыв, витрина его теряет, затем отзыв возвращается покупателю."""
    store = api_client

    hint = captcha_bypass_hint()
    if hint:
        pytest.skip(hint)

    with steps("проверить, что модерация отзывов жива", "GET /admin/reviews = 200"):
        moderation_ok, moderation_note = moderation_state(admin_client)
        if not moderation_ok:
            # Без админки отзывов нечем ни скрыть отзыв, ни погасить его после
            # сценария, поэтому тест не создаёт на витрине неубираемую запись.
            pytest.skip(f"отзыв не создаём: модерация недоступна ({moderation_note})")

    token = register_and_login(store, mailbox, new_email("qa-mod", run_tag), steps)

    review_id = ""
    cleanup_note = ""
    try:
        with steps("опубликовать отзыв, который будут модерировать",
                   "201 и отзыв сразу виден витрине"):
            review = publish_review(store, token, product_id=REVIEW_PRODUCT_ID, body=REVIEW_BODY)
            review_id = str(review.get("id") or "")
            product_id = REVIEW_PRODUCT_ID
            assert review_on_store(store, review_id, product_id), (
                f"свежий отзыв {review_id} не появился в GET /store/reviews — "
                "на стенде публикация без модерации сломана, модерировать нечего"
            )
            allure.attach(
                f"отзыв {review_id}, товар {product_id}",
                "что модерируем",
                allure.attachment_type.TEXT,
            )

        with steps("найти свой отзыв в админке", "строка со status = published и version"):
            row, list_status, body = _admin_row(admin_client, review_id)
            assert row is not None, (
                f"свежего отзыва {review_id} нет в GET /admin/reviews "
                f"(HTTP {list_status} {body!r})"
            )
            assert str(row.get("status") or "") == "published", (
                f"отзыв создан со status = {row.get('status')!r}, ожидался published"
            )
            version = row.get("version")
            assert isinstance(version, int), f"у отзыва {review_id} нет version: {row!r}"

        with steps("до модерации витрина показывает отзыв",
                   "отзыв есть в GET /store/reviews, count учитывает его"):
            before = store_reviews(store, product_id)
            count_before = int(before.get("count") or 0)
            assert count_before >= 1, f"товар {product_id} и до модерации отдаёт count={count_before}"
            assert review_on_store(store, review_id, product_id), (
                f"отзыв {review_id} и до модерации не виден витрине"
            )

        with steps("модератор прячет отзыв", "POST /admin/reviews/<id> вернул success = true"):
            status, body = post_review_status(
                admin_client, review_id, {"status": "hidden", "version": version}
            )
            assert status in (200, 201) and isinstance(body, dict) and body.get("success") is True, (
                f"скрыть отзыв не удалось: HTTP {status} {body!r}"
            )

        with steps("витрина больше не отдаёт скрытый отзыв",
                   "отзыва нет в списке, count уменьшился на 1"):
            after = store_reviews(store, product_id)
            assert not review_on_store(store, review_id, product_id), (
                f"скрытый отзыв {review_id} всё ещё виден на витрине"
            )
            count_after = int(after.get("count") or 0)
            assert count_after == count_before - 1, (
                f"count на витрине {count_after}, ожидалось {count_before - 1}"
            )

        with steps("повторный POST с устаревшим version", "409 и code = REVIEW_CHANGED"):
            status, body = post_review_status(
                admin_client, review_id, {"status": "published", "version": version}
            )
            assert status == 409, f"устаревшая версия принята: HTTP {status} {body!r}"
            # review-http.reviewFailure отдаёт { code, message } — обе части одинаковые
            code = body.get("code") if isinstance(body, dict) else None
            assert code == "REVIEW_CHANGED", f"код ошибки {code!r}, ожидался REVIEW_CHANGED"

        with steps("вернуть отзыв и перечитать витрину",
                   "POST с актуальным version дал success, отзыв снова виден, count как был"):
            row, list_status, body = _admin_row(admin_client, review_id)
            assert isinstance(row, dict), (
                f"админка не отдаёт актуальную версию отзыва {review_id} "
                f"(HTTP {list_status} {body!r})"
            )
            fresh = row.get("version")
            assert isinstance(fresh, int), f"у отзыва {review_id} нет version: {row!r}"
            status, body = post_review_status(
                admin_client, review_id, {"status": "published", "version": fresh}
            )
            assert status in (200, 201) and isinstance(body, dict) and body.get("success") is True, (
                f"вернуть отзыв не удалось: HTTP {status} {body!r}"
            )
            assert review_on_store(store, review_id, product_id), (
                f"отзыв {review_id} не вернулся на витрину"
            )
            back = int(store_reviews(store, product_id).get("count") or 0)
            assert back == count_before, f"count на витрине {back}, до модерации было {count_before}"
            allure.attach(
                f"отзыв {review_id}: status = published, count = {back} — как до правки",
                "витрина восстановлена",
                allure.attachment_type.TEXT,
            )

        with steps("погасить свой отзыв", "мягкое удаление принято админкой"):
            cleanup_note = soft_delete_review(admin_client, review_id)

        with steps("отзыв убран с витрины", "review_id исчез из GET /store/reviews"):
            # Витрина отдаёт только ``published``: её ответ и есть проверка уборки,
            # поэтому протёкший отзыв тест уже не спрячет заметкой в отчёте.
            assert not review_on_store(store, review_id, product_id), (
                f"отзыв {review_id} остался опубликованным на стенде — уборка не прошла: "
                f"{cleanup_note or 'админка не ответила (см. TB-26)'}"
            )
            if cleanup_note:
                allure.attach(cleanup_note, "уборка: замечание к админ-API", allure.attachment_type.TEXT)
            cleanup_note = ""
            review_id = ""
    finally:
        if review_id:
            cleanup_note = cleanup_note or soft_delete_review(admin_client, review_id)

    if cleanup_note:
        # Сюда попадаем, только если шаг про витрину не дошёл до конца: тогда
        # протечка не проверена и её нужно показать в отчёте отдельным провалом.
        allure.attach(cleanup_note, "уборка отзыва", allure.attachment_type.TEXT)
        pytest.fail(f"уборка отзыва не подтверждена: {cleanup_note}")
