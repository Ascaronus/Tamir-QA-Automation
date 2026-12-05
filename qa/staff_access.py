"""Временный покупатель для E2E выдачи административного доступа."""

from dataclasses import dataclass
from urllib.parse import urlencode
from uuid import uuid4


@dataclass
class StaffAccessCustomer:
    email: str
    grant_submitted: bool = False
    link_id: str = ""
    shortcut_user_id: str = ""

    @classmethod
    def new(cls):
        return cls(f"qa-e2e-staff-{uuid4().hex}@example.com")

    def find(self, admin):
        query = urlencode({"email": self.email, "fields": "id,email"})
        body = admin.get(f"/admin/customers?{query}")
        assert body is not None, admin.last_error
        matches = body["customers"]
        assert len(matches) <= 1 and all(row["email"] == self.email for row in matches)
        return matches[0]["id"] if matches else None

    def cleanup(self, admin):
        customer_id = self.find(admin)
        if not customer_id:
            assert not (self.grant_submitted or self.shortcut_user_id), "Покупатель исчез до проверки отзыва прав"
            return
        if self.grant_submitted or self.shortcut_user_id:
            path = f"/admin/customers/{customer_id}/staff-link"
            state = admin.get(path)
            assert state is not None, admin.last_error
            link = state["link"]
            if link:
                if self.shortcut_user_id:
                    assert (link["mode"], link["user_id"]) == ("shortcut", self.shortcut_user_id)
                else:
                    assert link["mode"] == "admin" and link["email"] == self.email
                assert not self.link_id or self.link_id == link["id"], "Назначение изменилось"
                result = admin.post(path, {"action": "unlink", "link_id": link["id"]})
                assert result is not None and result["link"] is None, admin.last_error
                assert admin.get(path) == {"link": None}, "Назначение осталось активным"
        assert admin.delete_customer(customer_id), admin.last_error
        assert self.find(admin) is None, "Временный покупатель остался активным"
