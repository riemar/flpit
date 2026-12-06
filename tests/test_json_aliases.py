"""JProp aliases: further JSON names accepted when reading, never written. Both backends."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated

import pytest

from flpit.json import JProp, JsonDeserializationError, JsonSerializerOptions, JsonUnknownFieldHandling
from flpit.json import _native

msgspec_backend = pytest.importorskip("flpit.json._msgspec", reason="msgspec not installed").Backend
BACKENDS = [pytest.param(msgspec_backend, id="msgspec"), pytest.param(_native.Backend, id="native")]


@dataclass
class Paging:
    page_size: Annotated[int, JProp("page_size", aliases=("limit", "per_page"))] = 20
    cursor: str | None = None


@dataclass
class Required:
    page_size: Annotated[int, JProp("page_size", aliases=("limit",))]


@dataclass
class PolicyName:
    page_size: Annotated[int, JProp(aliases=("limit",))] = 20  # name from the naming policy: pageSize


@dataclass
class Tags:
    tags: Annotated[list[str], JProp("tags", aliases=("labels",))] = field(default_factory=list)


@dataclass
class Outer:
    paging: Annotated[Paging, JProp("paging", aliases=("page",))]


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize(("raw", "expected"), [
    ('{"page_size":50}', 50),
    ('{"limit":30}', 30),
    ('{"per_page":40}', 40),
    ("{}", 20),
    ('{"limit":30,"page_size":50}', 50),       # the field's own name wins
    ('{"per_page":40,"limit":30}', 30),        # then the aliases in the order given
])
def test_any_name_is_read(backend, raw, expected):
    assert backend.deserialize(raw, Paging).page_size == expected


@pytest.mark.parametrize("backend", BACKENDS)
def test_only_the_name_is_written(backend):
    out = backend.serialize(Paging(page_size=50), Paging)
    assert '"page_size":50' in out
    assert "limit" not in out and "per_page" not in out


@pytest.mark.parametrize("backend", BACKENDS)
def test_required_field_is_satisfied_by_an_alias_and_missing_without(backend):
    assert backend.deserialize('{"limit":7}', Required).page_size == 7
    with pytest.raises(JsonDeserializationError, match="page_size"):
        backend.deserialize("{}", Required)


@pytest.mark.parametrize("backend", BACKENDS)
def test_alias_value_is_type_checked(backend):
    with pytest.raises(JsonDeserializationError):
        backend.deserialize('{"limit":"many"}', Paging)


@pytest.mark.parametrize("backend", BACKENDS)
def test_aliases_are_exact_names_and_the_field_keeps_its_policy_name(backend):
    assert backend.deserialize('{"pageSize":5}', PolicyName).page_size == 5
    assert backend.deserialize('{"limit":6}', PolicyName).page_size == 6
    assert '"pageSize":6' in backend.serialize(PolicyName(page_size=6), PolicyName)


@pytest.mark.parametrize("backend", BACKENDS)
def test_default_factory_and_nested_dataclasses(backend):
    assert backend.deserialize('{"labels":["a"]}', Tags).tags == ["a"]
    assert backend.deserialize("{}", Tags).tags == []
    assert backend.deserialize('{"page":{"limit":3}}', Outer).paging.page_size == 3


@pytest.mark.parametrize("backend", BACKENDS)
def test_aliases_are_known_fields(backend):
    strict = JsonSerializerOptions(unknown_field_handling=JsonUnknownFieldHandling.disallow)
    assert backend.deserialize('{"limit":3}', Paging, strict).page_size == 3
    with pytest.raises(JsonDeserializationError):
        backend.deserialize('{"limits":3}', Paging, strict)


@pytest.mark.parametrize("backend", BACKENDS)
def test_an_alias_that_is_another_fields_name_is_rejected(backend):
    @dataclass
    class Clash:
        page_size: Annotated[int, JProp("page_size", aliases=("cursor",))] = 20
        cursor: str | None = None

    with pytest.raises(ValueError, match="cursor"):
        backend.deserialize("{}", Clash)


@pytest.mark.parametrize("backend", BACKENDS)
def test_aliases_on_properties_are_rejected(backend):
    @dataclass
    class WithProperty:
        size: int = 1

        @property
        def doubled(self) -> Annotated[int, JProp("doubled", aliases=("twice",))]:
            return self.size * 2

    with pytest.raises((ValueError, JsonDeserializationError), match="only supported on fields"):
        backend.deserialize("{}", WithProperty)


def test_jprop_validates_its_arguments():
    with pytest.raises(TypeError):
        JProp()
    with pytest.raises(TypeError):
        JProp("a", aliases="limit")  # a string, not a sequence of names
    with pytest.raises(TypeError):
        JProp("a", aliases=("",))
    with pytest.raises(ValueError):
        JProp("a", aliases=("a",))
    with pytest.raises(ValueError):
        JProp("a", aliases=("b", "b"))
