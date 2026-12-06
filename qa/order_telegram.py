"""Проверка подтверждённой Telegram доставки для конкретного заказа стенда."""

import time
from urllib.parse import urlencode


def verify_delivery(admin, group, order_id, number):
    deadline = time.monotonic() + 90
    path = "/admin/tamir-chat/order-notifications?" + urlencode({"order_id": order_id})
    while True:
        config = admin.get(path)
        assert config is not None, admin.last_error
        assert config["enabled"] and config["chatId"] == group, "Изменилась группа уведомлений"
        rows = config["recent"]
        if rows:
            assert len(rows) == 1 and rows[0]["order_id"] == order_id and str(rows[0]["display_id"]) == number
            assert rows[0]["chat_id"] == group, "Заказ поставлен в очередь для другой Telegram-группы"
            if rows[0]["state"] == "sent":
                return
            assert rows[0]["state"] in {"pending", "sending"}, f"Telegram: {rows[0]['state']} {rows[0]['error_code']}"
        assert time.monotonic() < deadline, f"Нет подтверждения Telegram по заказу №{number}: {rows}"
        time.sleep(2)
