"""Проверка подтверждения Telegram для заказа, оформленного на стенде."""

import time
from urllib.parse import quote


def verify_delivery(admin, order_id, number):
    deadline = time.monotonic() + 90
    path = f"/admin/orders/{quote(order_id, safe='')}/telegram-delivery"
    while True:
        result = admin.get(path)
        assert result is not None, admin.last_error
        row = result["delivery"]
        if row is not None:
            assert row["order_id"] == order_id and str(row["display_id"]) == str(number)
            if row["state"] == "sent":
                return
            assert row["state"] in {"pending", "sending"}, f"Заказ №{number}: {row['state']} ({row['error_code']})"
        assert result["enabled"], "На стенде выключены уведомления о заказах в TAMIR Chat → Telegram"
        assert time.monotonic() < deadline, f"Заказ №{number}: за 90 секунд Telegram не подтвердил отправку, запись: {row}"
        time.sleep(2)
