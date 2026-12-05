"""Уборка тестовых данных не должна трогать стендовый аккаунт покупателя.

Стендовый покупатель, под которым :mod:`tests.e2e.test_registered_customer_journey`
входит на сайт, формально подходит под шаблон ``qa-*@example.com`` — тот же, по
которому :mod:`qa.medusa_admin` находит данные прогона. Заведён он один раз и
переживает прогоны, поэтому правило «не удаляем» живёт в самом клиенте, а не в
головах автора теста.
"""

from __future__ import annotations

import pytest

from qa.medusa_admin import MedusaAdminClient, keep_emails

pytestmark = pytest.mark.unit

STAGING_ACCOUNT = {"id": "cus_staging", "email": "qa-e2e-20261124@example.com"}
RUN_CUSTOMER = {"id": "cus_run", "email": "qa-20261124T120000@example.com"}
MANUAL_CUSTOMER = {"id": "cus_manual", "email": "manager@tamir.rs"}


class _NoTransport:
    """HTTP не нужен: список покупателей подменяем целиком."""


def _admin(customers) -> MedusaAdminClient:
    admin = MedusaAdminClient(_NoTransport())
    admin.list_all = lambda path, key, fields, limit=50, max_pages=20: list(customers)  # type: ignore[assignment]
    return admin


def test_keep_emails_from_environment(monkeypatch) -> None:
    """``QA_WEB_EMAIL`` — тот же секрет, что читает e2e-джоб, и он в списке неприкосновенных."""
    monkeypatch.setenv("QA_WEB_EMAIL", "QA-E2E-20261124@example.com")
    monkeypatch.setenv("QA_KEEP_EMAILS", "qa-old@example.com, qa-third@example.test")
    assert keep_emails() == {
        "qa-e2e-20261124@example.com",
        "qa-old@example.com",
        "qa-third@example.test",
    }


def test_staging_account_is_not_removable(monkeypatch) -> None:
    """Стендовый аккаунт возвращается отдельно и в список удаления не попадает."""
    monkeypatch.setenv("QA_WEB_EMAIL", STAGING_ACCOUNT["email"])
    admin = _admin([STAGING_ACCOUNT, RUN_CUSTOMER, MANUAL_CUSTOMER])

    removable, kept = admin.find_qa_customers()
    assert [c["id"] for c in removable] == [RUN_CUSTOMER["id"]]
    assert [c["id"] for c in kept] == [STAGING_ACCOUNT["id"]]


def test_clean_skips_protected_and_orders_only(monkeypatch) -> None:
    """``clean`` удаляет только данные прогона, а ``--orders-only`` — вообще никого."""
    monkeypatch.setenv("QA_WEB_EMAIL", STAGING_ACCOUNT["email"])
    admin = _admin([STAGING_ACCOUNT, RUN_CUSTOMER])
    admin.find_qa_orders = lambda run_tag="": []  # type: ignore[assignment]

    deleted: list[str] = []
    monkeypatch.setattr(admin, "delete_customer", lambda cid: deleted.append(cid) or True)

    summary = admin.clean()
    assert deleted == [RUN_CUSTOMER["id"]]
    assert summary["customers_deleted"] == 1
    assert summary["customers_kept"] == 1

    deleted.clear()
    summary = admin.clean(orders_only=True)
    assert deleted == []
    assert summary["customers_deleted"] == 0


@pytest.mark.parametrize("changed_link", [False, True])
@pytest.mark.parametrize("mode", ["admin", "shortcut"])
def test_staff_access_teardown_after_interrupted_grant(changed_link, mode):
    """Сбой после назначения отзывает временные права, а изменённую связь сохраняет."""
    from unittest.mock import Mock
    from qa.staff_access import StaffAccessCustomer

    customer = StaffAccessCustomer.new()
    customer.grant_submitted = mode == "admin"
    customer.shortcut_user_ids = ("other_fixture_user", "user_qa") if mode == "shortcut" else ()
    customer.link_id = "original"
    link = {"id": "later" if changed_link else "original", "mode": mode, "email": customer.email, "user_id": "user_qa"}
    admin = Mock()
    admin.get.side_effect = [
        {"customers": [{"id": "cus_test", "email": customer.email}]},
        {"link": link}, {"link": None}, {"customers": []},
    ]
    admin.post.return_value = {"link": None}
    if changed_link:
        with pytest.raises(AssertionError, match="Назначение изменилось"):
            customer.cleanup(admin)
        admin.post.assert_not_called()
        admin.delete_customer.assert_not_called()
    else:
        customer.cleanup(admin)
        admin.post.assert_called_once_with("/admin/customers/cus_test/staff-link",
                                           {"action": "unlink", "link_id": "original"})
        admin.delete_customer.assert_called_once_with("cus_test")



def test_employee_cleanup_after_lost_accept_response():
    """Потеря ответа при принятии приглашения не оставляет активного сотрудника."""
    from unittest.mock import Mock, call
    from qa.staff_access import temporary_employee

    email = "qa-e2e-employee-" + "f" * 32 + "@example.com"
    admin = Mock()
    empty_users = {"count": 0, "users": []}
    empty_invites = {"count": 0, "invites": []}
    admin.get.side_effect = [
        empty_users, empty_invites,
        {"count": 1, "users": [{"id": "user_test", "email": email}]}, empty_users,
        {"count": 1, "invites": [{"id": "invite_test", "email": email}]}, empty_invites,
    ]
    admin.post.return_value = {"invite": {"email": email, "token": "fixture-invite"}}
    registration = Mock(status_code=200)
    registration.json.return_value = {"token": "fixture-identity"}
    admin.client.post.side_effect = [registration, TimeoutError("accept response lost")]
    admin.delete.side_effect = [
        {"id": "user_test", "object": "user", "deleted": True},
        {"id": "invite_test", "object": "invite", "deleted": True},
    ]
    with pytest.raises(TimeoutError, match="accept response lost"), temporary_employee(admin, email):
        pytest.fail("An incomplete fixture must not enter the test")
    assert admin.delete.call_args_list == [call("/admin/users/user_test"), call("/admin/invites/invite_test")]
