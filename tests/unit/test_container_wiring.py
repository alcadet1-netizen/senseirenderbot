"""Контейнер обязан собирать все сервисы, которые использует main.py.

Регрессия: поля `_backup_service`/`_data_hygiene` добавили, а свойства —
нет; прод упал на старте (`AttributeError: 'Container' object has no
attribute 'backup_service'`). Этот тест ловит любой разрыв «поле есть,
свойства нет» для всех полей контейнера.
"""
import inspect

from src.core.config import Settings
from src.core.container import Container


class FakeMongo:
    """Ленивое дерево атрибутов: database.backups.find_one и т.п."""

    def __init__(self):
        object.__setattr__(self, '_children', {})

    def __getattr__(self, name):
        if name not in self._children:
            self._children[name] = FakeMongo()
        return self._children[name]


def make_container():
    return Container(settings=Settings(), mongo_client=FakeMongo())


def test_backup_service_property_builds_and_caches():
    container = make_container()
    service = container.backup_service  # раньше: AttributeError на старте
    assert service is container.backup_service  # ленивая сборка кэшируется


def test_data_hygiene_property_builds_and_caches():
    container = make_container()
    service = container.data_hygiene
    assert service is container.data_hygiene


def test_every_lazy_field_has_a_matching_property():
    """Поля-сервисы без свойства = будущий прод-пад при старте main.py."""
    properties = {
        name for name, value in inspect.getmembers(Container, lambda m: isinstance(m, property))
    }
    lazy_fields = {f for f in Container.__dataclass_fields__ if f.startswith('_')}
    missing = {field.lstrip('_') for field in lazy_fields} - properties
    assert not missing, f'поля без свойств: {missing}'
