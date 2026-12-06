from unittest.mock import Mock

import pytest

from qa.order_telegram import verify_delivery

pytestmark = pytest.mark.unit


def delivery(state, order_id="order_42"):
    return {"order_id": order_id, "display_id": 42, "state": state, "error_code": None}


def test_waits_until_telegram_confirms_this_order(monkeypatch):
    """Проверка заказа ждёт подтверждения доставки Telegram."""
    monkeypatch.setattr("qa.order_telegram.time.sleep", lambda _: None)
    admin = Mock()
    admin.get.side_effect = [
        {"enabled": True, "delivery": row}
        for row in [None, delivery("pending"), delivery("sending"), delivery("sent")]
    ]
    verify_delivery(admin, "order_42", "42")
    assert [call.args for call in admin.get.call_args_list] == [("/admin/orders/order_42/telegram-delivery",)] * 4


@pytest.mark.parametrize("enabled,row", [
    (False, None), (True, delivery("failed")), (True, delivery("review")),
    (True, delivery("stopped")), (True, delivery("sent", "order_other")),
])
def test_missing_or_wrong_confirmation_fails(enabled, row):
    """Сбой доставки или подтверждение другого заказа завершают проверку ошибкой."""
    admin = Mock()
    admin.get.return_value = {"enabled": enabled, "delivery": row}
    with pytest.raises(AssertionError):
        verify_delivery(admin, "order_42", "42")


def test_no_event_fails_at_deadline(monkeypatch):
    """Если заказ не попал в очередь за 90 секунд, проверка падает."""
    monkeypatch.setattr("qa.order_telegram.time.monotonic", Mock(side_effect=[0, 91]))
    admin = Mock()
    admin.get.return_value = {"enabled": True, "delivery": None}
    with pytest.raises(AssertionError, match="90 секунд"):
        verify_delivery(admin, "order_42", "42")
