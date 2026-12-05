"""Временные покупатели и сотрудники для E2E управления доступом к админке."""

import re
from contextlib import contextmanager
from dataclasses import dataclass
from secrets import token_urlsafe
from urllib.parse import urlencode
from uuid import uuid4


@dataclass
class StaffAccessCustomer:
    email: str
    grant_submitted: bool = False
    link_id: str = ""
    shortcut_user_ids: tuple[str, ...] = ()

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
            assert not (self.grant_submitted or self.shortcut_user_ids), "Покупатель исчез до проверки отзыва прав"
            return
        if self.grant_submitted or self.shortcut_user_ids:
            path = f"/admin/customers/{customer_id}/staff-link"
            state = admin.get(path)
            assert state is not None, admin.last_error
            link = state["link"]
            if link:
                if self.shortcut_user_ids:
                    assert link["mode"] == "shortcut" and link["user_id"] in self.shortcut_user_ids
                else:
                    assert link["mode"] == "admin" and link["email"] == self.email
                assert not self.link_id or self.link_id == link["id"], "Назначение изменилось"
                result = admin.post(path, {"action": "unlink", "link_id": link["id"]})
                assert result is not None and result["link"] is None, admin.last_error
                assert admin.get(path) == {"link": None}, "Назначение осталось активным"
        assert admin.delete_customer(customer_id), admin.last_error
        assert self.find(admin) is None, "Временный покупатель остался активным"


@contextmanager
def temporary_employee(admin, email):
    """Invite and activate a native employee, then remove this run's user and invite."""
    if not re.fullmatch(r"(?:qa-alt-)?qa-e2e-employee-[0-9a-f]{32}@example\.com", email):
        raise ValueError("Expected a run-owned employee address")

    def records(resource):
        query = urlencode({"email": email, "fields": "id,email"})
        body = admin.get(f"/admin/{resource}?{query}")
        assert body is not None, admin.last_error
        rows = body[resource]
        assert body["count"] == len(rows) <= 1, "Неоднозначный ответ при поиске временной записи"
        assert all(row["email"] == email for row in rows), "Сервер вернул запись с другой почтой"
        return rows

    assert not records("users") and not records("invites"), "Test employee already exists"
    try:
        created = admin.post("/admin/invites", {"email": email})
        assert created is not None, admin.last_error
        invite = created["invite"]
        assert invite["email"] == email
        http = admin.client
        registered = http.post("/auth/user/emailpass/register", publishable_key=False,
                               json={"email": email, "password": token_urlsafe(32)})
        assert registered.status_code in (200, 201), "Could not register the invited employee"
        accepted = http.post("/admin/invites/accept", publishable_key=False, params={"token": invite["token"]},
                             headers={"Authorization": "Bearer " + registered.json()["token"]},
                             json={"first_name": "QA", "last_name": "Employee"})
        assert accepted.status_code == 200, f"Invite acceptance returned HTTP {accepted.status_code}"
        employee = accepted.json()["user"]
        assert employee["email"] == email and employee["id"]
        yield employee
    finally:
        # Re-read by the unique exact email even when a creation response was lost.
        try:
            for user in records("users"):
                assert admin.delete("/admin/users/" + user["id"]) == {
                    "id": user["id"], "object": "user", "deleted": True}, admin.last_error
            assert not records("users")
        finally:
            for invite in records("invites"):
                assert admin.delete("/admin/invites/" + invite["id"]) == {
                    "id": invite["id"], "object": "invite", "deleted": True}, admin.last_error
            assert not records("invites")
