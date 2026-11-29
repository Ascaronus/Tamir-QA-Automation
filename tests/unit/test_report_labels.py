"""Реестр меток «Функциональности» Allure: он обязан покрывать все тесты.

Вкладка «Функциональность» в отчёте строится из меток ``feature`` и ``story``.
Метки навешивает хук ``pytest_collection_modifyitems`` по реестру
``qa/report_labels.py``, поэтому реестр должен покрывать каждый тестовый файл —
иначе тест сваливается в общий список и в отчёте непонятно, за что он отвечает.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from qa.report_labels import (
    ALLOWED_FEATURES,
    DEFAULT_FEATURE,
    FEATURE_BY_FILE,
    MAX_STORY_LEN,
    MAX_TITLE_LEN,
    STORY_BY_FILE,
    display_title,
    feature_for,
    file_key,
    has_allure_label,
    story_for,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"


def all_test_files() -> list[str]:
    """Все тестовые файлы репозитория путями как в реестре."""

    return sorted(p.relative_to(REPO_ROOT).as_posix() for p in TESTS_DIR.rglob("test_*.py"))


def docstrings_of_all_tests() -> list[tuple[str, str | None]]:
    """nodeid каждой тестовой функции репозитория и её докстринг (если есть)."""

    found: list[tuple[str, str | None]] = []
    for path in sorted(TESTS_DIR.rglob("test_*.py")):
        nodeid = path.relative_to(REPO_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                found.append((f"{nodeid}::{node.name}", ast.get_docstring(node)))
    return found


def test_every_test_file_has_a_folder_in_the_report() -> None:
    """Ни один тест не должен остаться за папками «Функциональности»."""

    missing = [f for f in all_test_files() if f not in FEATURE_BY_FILE]
    assert not missing, f"Нет вкладки для файлов: {missing}"


def test_registry_has_no_stale_entries() -> None:
    """Удалённый или переименованный файл оставляют в реестре — это мусор."""

    for key in sorted({*FEATURE_BY_FILE, *STORY_BY_FILE}):
        assert (REPO_ROOT / key).exists(), f"В реестре файл, которого нет: {key}"


def test_features_come_from_the_business_vocabulary() -> None:
    """Вкладки верхнего уровня — бизнес-области, а не имя модуля с тестами."""

    for file_key_, feature in sorted(FEATURE_BY_FILE.items()):
        assert feature in ALLOWED_FEATURES, f"{file_key_}: неизвестная вкладка {feature!r}"


def test_stories_are_short_and_readable() -> None:
    """Подпапка читается в дереве отчёта: короткая, без точки и пустоты."""

    for key, story in sorted(STORY_BY_FILE.items()):
        assert story, f"{key}: пустая история"
        assert len(story) <= MAX_STORY_LEN, f"{key}: история длиннее {MAX_STORY_LEN} знаков"
        assert not story.endswith("."), f"{key}: история с точкой на конце"


def test_story_names_do_not_collide_inside_a_feature() -> None:
    """Два файла с одной историей слипаются в дереве в одну папку."""

    seen: dict[tuple[str, str], str] = {}
    for file_key_, feature in sorted(FEATURE_BY_FILE.items()):
        story = STORY_BY_FILE.get(file_key_, "")
        if not story:
            continue
        pair = (feature, story)
        assert pair not in seen, f"История {story!r} в вкладке {feature!r} у {seen[pair]} и {file_key_}"
        seen[pair] = file_key_


def test_unknown_files_still_land_in_a_folder() -> None:
    """Файл вне реестра попадает в «Инфраструктуру QA», а не в общий список."""

    class _Item:
        location = ("tests/new/test_unregistered.py", 1, "test_x")

    assert feature_for(_Item()) == DEFAULT_FEATURE
    assert story_for(_Item()) == DEFAULT_FEATURE


def test_paths_normalize_to_forward_slashes() -> None:
    """pytest на Windows отдаёт обратные слеши — реестр сверяем по прямым."""

    class _Item:
        location = (r"tests\e2e\test_admin.py", 12, "test_admin")

    assert file_key(_Item()) == "tests/e2e/test_admin.py"

    class _UnixItem:
        location = ("./tests/e2e/test_admin.py", 12, "test_admin")

    assert file_key(_UnixItem()) == "tests/e2e/test_admin.py"


def test_labels_for_a_known_test_file() -> None:
    """Собранный тест получает вкладку и историю своего файла."""

    class _Item:
        location = ("tests/e2e/test_wishlist.py", 30, "test_wishlist_add")

    assert feature_for(_Item()) == "Избранное"
    assert story_for(_Item()) == "Добавление товаров в избранное"


def test_author_labels_win() -> None:
    """Свой ``@allure.story`` автора не перекрываем реестром."""

    class _Item:
        location = ("tests/e2e/test_wishlist.py", 30, "test_wishlist_add")

        def iter_markers(self, name: str = ""):
            if name == "allure_label":
                yield pytest.mark.allure_label("Своя история", label_type="story")

    assert has_allure_label(_Item(), "story")
    assert not has_allure_label(_Item(), "feature")


def test_title_comes_from_the_docstring_first_line() -> None:
    """Листок отчёта подписывают по-русски первой строкой докстринга."""

    class _Item:
        @staticmethod
        def function():
            """Товар добавляется в избранное из карточки."""

    item = _Item()
    item.obj = item.function
    assert display_title(item) == "Товар добавляется в избранное из карточки."


def test_title_escapes_braces_and_marks_params() -> None:
    """Allure форматирует заголовок: фигурные скобки экранируем, параметры видны."""

    class _Item:
        @staticmethod
        def function():
            """Фильтр «{brand}» оставляет только брендовые товары."""

    item = _Item()
    item.obj = item.function
    assert display_title(item) == "Фильтр «{{brand}}» оставляет только брендовые товары."
    assert display_title(item, parametrized=True).endswith("({param_id})")


def test_test_without_docstring_gets_no_title() -> None:
    """Без докстринга оставляем имя теста: придумывать за автора нечем."""

    class _Item:
        @staticmethod
        def function():
            pass

    item = _Item()
    item.obj = item.function
    assert display_title(item) == ""


def test_every_test_def_has_a_docstring() -> None:
    """Каждый тест подписан по-русски: докстринг — единственный источник подписи."""

    missing = [nodeid for nodeid, doc in docstrings_of_all_tests() if not doc]
    assert not missing, f"Тесты без докстринга выйдут в отчёт именем функции: {missing}"


def test_docstring_titles_fit_the_report_limit() -> None:
    """Первая строка докстринга проходит в шаблон Allure: запас от лимита есть."""

    for nodeid, doc in docstrings_of_all_tests():
        if not doc:
            continue
        first = next((line.strip() for line in doc.splitlines() if line.strip()), "")
        assert len(first) <= MAX_TITLE_LEN - 10, f"{nodeid}: подпись {len(first)} знаков"
