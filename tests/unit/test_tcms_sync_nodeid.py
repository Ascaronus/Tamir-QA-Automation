"""Офлайновые проверки сопоставления Allure-результата с кейсом каталога.

Живой TCMS здесь не нужен: важна форма nodeid, которую синк подставляет в фильтр
`TestCase.script__exact`.  На этом уже спотыкались: сидинг пишет в `script` сырой
nodeid из `pytest --collect-only`, а Allure имя теста даёт без класса — класс лежит
отдельной меткой `subSuite`.  Из-за этого четыре кейса chat-upload показывали IDLE,
хотя тесты в отчёте были зелёные.
"""

from __future__ import annotations

import pytest

from scripts.tcms_sync_results import match_case, scripts_of

pytestmark = pytest.mark.unit

CHAT_TEST = "test_png_and_jpeg_appear_in_chat[chromium]"


def _result(name: str, package: str = "tests.e2e.test_chat_image_upload", suite: str = "") -> dict:
    """Результат в форме allure-pytest: `name` с параметрами, класс в `subSuite`."""
    labels = [{"name": "package", "value": package}]
    if suite:
        labels.append({"name": "suite", "value": package.split(".")[-1]})
        labels.append({"name": "subSuite", "value": suite})
    return {"name": name, "labels": labels}


def test_klassovyy_test_dayet_dva_nodeid_s_klassom_pervym():
    """Кейс в каталоге заведён с классом, поэтому он и должен искаться первым."""
    assert scripts_of(_result(CHAT_TEST, suite="TestChatImageUploadUi")) == [
        f"tests/e2e/test_chat_image_upload.py::TestChatImageUploadUi::{CHAT_TEST}",
        f"tests/e2e/test_chat_image_upload.py::{CHAT_TEST}",
    ]


def test_funktsionalnyy_test_bez_klassa_dayet_odin_nodeid():
    """Обычный тест из модуля: второй формы не добавляем, дублей фильтра не надо."""
    assert scripts_of(
        _result("test_guest_cart_survives_reload[chromium]", package="tests.e2e.test_guest_cart_persistence")
    ) == ["tests/e2e/test_guest_cart_persistence.py::test_guest_cart_survives_reload[chromium]"]


def test_bez_package_ili_imeni_sopostavleniya_ne_budet():
    """Пустой ключ отправил бы в TCMS запрос `script__exact=""` и нашёл бы мусор."""
    assert scripts_of({"name": "", "labels": [{"name": "package", "value": "tests.api.test_x"}]}) == []
    assert scripts_of({"name": "test_x", "labels": []}) == []


class _Katalog:
    """Подставка TCMS: знает только те `script`, что реально есть в каталоге."""

    def __init__(self, scripts: list[str]) -> None:
        self.scripts = set(scripts)
        self.zaprosy: list[str] = []

    def find(self, model: str, **query):
        assert model == "TestCase"
        script = query["script__exact"]
        self.zaprosy.append(script)
        return {"id": 127, "script": script, "text": ""} if script in self.scripts else None


def test_match_case_nakhodit_keys_s_klassom():
    """Регресс на 4 IDLE-кейса: каталог с классом раньше не находился вообще."""
    katalog = _Katalog(["tests/e2e/test_chat_image_upload.py::TestChatImageUploadUi::" + CHAT_TEST])
    case, script = match_case(katalog, scripts_of(_result(CHAT_TEST, suite="TestChatImageUploadUi")))
    assert case is not None and "::TestChatImageUploadUi::" in script


def test_match_case_ponimaet_i_staruyu_formu_bez_klassa():
    """Кейсы, заведённые до появления класса, не должны потеряться."""
    katalog = _Katalog(["tests/e2e/test_chat_image_upload.py::" + CHAT_TEST])
    case, script = match_case(katalog, scripts_of(_result(CHAT_TEST, suite="TestChatImageUploadUi")))
    assert case is not None and script == f"tests/e2e/test_chat_image_upload.py::{CHAT_TEST}"


def test_match_case_sobiraet_shagi_po_polnomu_nodeid():
    """`script` возвращаем, а не берем первую кандидатуру: шаги ключуются полным nodeid."""
    katalog = _Katalog(["tests/e2e/test_chat_image_upload.py::TestChatImageUploadUi::" + CHAT_TEST])
    _, script = match_case(katalog, scripts_of(_result(CHAT_TEST, suite="TestChatImageUploadUi")))
    assert script in katalog.scripts and script in katalog.zaprosy


def test_match_case_ne_pridumyvaet_keys_esli_keysa_net():
    """Теста нет в каталоге — идём дальше, а не пишем исполнение в первый попавшийся."""
    katalog = _Katalog([])
    case, script = match_case(katalog, scripts_of(_result(CHAT_TEST, suite="TestChatImageUploadUi")))
    assert case is None and script == ""
