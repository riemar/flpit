"""msgspec backend for flpit.json.

Builds msgspec Structs mirroring the dataclasses (renamed fields, omitted
defaults, unknown-field policy), decodes into them and converts the result into
the real dataclasses. Types msgspec does not know go through the registry via
dec_hook / enc_hook.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import dataclasses
import re
import sys
import threading
import types
import typing
from dataclasses import MISSING, dataclass
from functools import lru_cache
from typing import Any, ForwardRef, get_args, get_origin, get_type_hints

import msgspec

from flpit.json import _core
from flpit.json._core import (
    JsonDefaultHandling,
    JsonDeserializationError,
    JsonSerializationError,
    JsonSerializerOptions,
    JsonUnknownFieldHandling,
    _allows_none,
    _apply_naming_policy,
    _field_aliases,
    _field_directives,
    _get_property_directive,
    _is_dataclass_type,
    _nested_dataclasses,
)

class _WireCollection[T](list):  # type: ignore[type-arg]
    """Stand-in for registered collections (e.g. FlpList) inside generated structs.

    A list subclass, so msgspec encodes it natively; the dataclass side gets the
    registered collection type back through ``_dec_hook``.
    """


# ---------------------------------------------------------------------
# Generated type metadata
# ---------------------------------------------------------------------

@dataclass(slots=True, eq=False)
class _WireType:
    source: type
    """The source type to build a msgspec.struct for"""
    hints: dict[str, Any]
    namespace: types.ModuleType
    """the name space we are targeting"""
    mode: str = "encode"
    """"decode" structs hold registered collections as plain lists (decoded natively),
    "encode" structs as _WireCollection (filled from FlpList & co. through the hook)."""
    struct: type | None = None
    aliased: list[tuple[str, tuple[str, ...], str, Any, Any, bool]] = dataclasses.field(default_factory=list)
    """Decode mode: (field, alias attributes, JSON name, default, default factory, implicit None) per aliased field."""

    @property
    def module_name(self: _WireType) -> str:
        return self.namespace.__name__

    @property
    def class_name(self: _WireType) -> str:
        return self.source.__name__

    @property
    def ref_name(self: _WireType) -> str:
        identity = (
            f"{self.source.__module__}_{self.source.__qualname__}_{self.mode}"
        )
        return "_ref_" + re.sub(r"\W", "_", identity)


# ---------------------------------------------------------------------

def _generated_module(source: type) -> types.ModuleType:
    """Generates the required module definition for our runtime only dynamic msgspec.struct"""
    name = f"flpit.json._generated.{source.__module__}"

    module = sys.modules.get(name)
    if module is None:
        module = types.ModuleType(name)
        sys.modules[name] = module

    return module


def _rewrite_type(
        tp: Any,
        owner: _WireType,
        graph: dict[type, _WireType],
        *,
        resolve: bool = False,
) -> Any:
    """Replace source dataclasses with generated Structs or ForwardRefs."""
    if tp is getattr(typing, "Self", None):
        info = owner
        return info.struct if resolve else ForwardRef(info.ref_name)

    if _is_dataclass_type(tp):
        info = graph[tp]
        return info.struct if resolve else ForwardRef(info.ref_name)

    if isinstance(tp, list):
        return [
            _rewrite_type(item, owner, graph, resolve=resolve)
            for item in tp
        ]

    if isinstance(tp, tuple):
        return tuple(
            _rewrite_type(item, owner, graph, resolve=resolve)
            for item in tp
        )

    origin = get_origin(tp)

    if origin is None or origin is typing.Literal:
        if origin is None and _core.collection_handler(tp) is not None:
            return list if owner.mode == "decode" else _WireCollection[Any]
        return tp

    args = get_args(tp)

    if _core.collection_handler(origin) is not None:
        # FlpList[T] & co. travel as plain lists inside the generated structs:
        # msgspec encodes them natively; _dec_hook rebuilds the real type on the dataclass side.
        wire_generic: Any = list if owner.mode == "decode" else _WireCollection
        return wire_generic[_rewrite_type(args[0], owner, graph, resolve=resolve) if args else Any]

    if origin is typing.Annotated:
        base = _rewrite_type(
            args[0], owner, graph, resolve=resolve
        )
        return typing.Annotated[(base, *args[1:])]

    rewritten: tuple[Any, ...] = tuple(
        _rewrite_type(arg, owner, graph, resolve=resolve)
        for arg in args
    )

    if origin in (typing.Union, types.UnionType):
        union: Any = typing.Union # with all the magic here, there's no way to make typing really happy
        return union[rewritten]

    params = rewritten[0] if len(rewritten) == 1 else rewritten

    try:
        return origin[params]
    except (TypeError, AttributeError) as exc:
        copier = getattr(tp, "copy_with", None)
        if copier is not None:
            return copier(rewritten)

        raise TypeError(
            f"Cannot rewrite annotation {tp!r}"
        ) from exc


# ---------------------------------------------------------------------
# Graph discovery
# ---------------------------------------------------------------------


def _discover_graph(
        roots: tuple[type, ...],
        mode: str = "encode",
) -> dict[type, _WireType]:
    """Discover reachable dataclasses and resolve their annotations."""
    graph: dict[type, _WireType] = {}
    pending = list(roots)

    while pending:
        source = pending.pop()

        if source in graph:
            continue

        info = _WireType(
            source=source,
            hints=get_type_hints(source, include_extras=True),
            namespace=_generated_module(source),
            mode=mode,
        )
        graph[source] = info

        for field in dataclasses.fields(source):
            annotation, ignored, included, _ = _field_directives(
                info.hints[field.name]
            )
            if ignored:
                continue

            pending.extend(_nested_dataclasses(annotation))

    return graph


# ---------------------------------------------------------------------
# Struct construction
# ---------------------------------------------------------------------


def _struct_fields(
        info: _WireType,
        graph: dict[type, _WireType],
        jso: JsonSerializerOptions,
) -> list[tuple[Any, ...]]:
    definitions: list[tuple[Any, ...]] = []
    dataclass_fields = {f.name for f in dataclasses.fields(info.source)}

    # 1. Process regular fields (regardless of init=True or init=False)
    for field in dataclasses.fields(info.source):
        source_annotation = info.hints[field.name]
        annotation, ignored, included, json_name = _field_directives(source_annotation)

        if ignored:
            continue

        # If the field starts with an underscore, it MUST have JInclude or JProp attached!
        if field.name.startswith("_") and not (included or json_name is not None):
            continue

        annotation = _rewrite_type(annotation, info, graph)
        wire_name = json_name if json_name is not None else _apply_naming_policy(field.name, jso.naming_policy)

        # Resolve structural field default values cleanly
        if field.default is not MISSING:
            default_val = field.default
            has_default = True
        elif field.default_factory is not MISSING:
            default_val = msgspec.field(default_factory=field.default_factory)
            has_default = True
        elif _allows_none(annotation):
            default_val = None
            has_default = True
        else:
            default_val = MISSING
            has_default = False

        field_options: dict[str, Any] = {"name": wire_name}
        if has_default:
            if field.default_factory is not MISSING:
                field_options["default_factory"] = field.default_factory
            else:
                field_options["default"] = default_val

        aliases = _field_aliases(source_annotation)
        if aliases and info.mode == "decode":
            # msgspec has no aliases: each one is a hidden field of its own, and the struct's
            # __post_init__ resolves them. The field itself starts UNSET to tell "absent" apart.
            attributes = tuple(f"_flpit_alias_{field.name}_{i}" for i in range(len(aliases)))
            definitions.append((field.name, annotation, msgspec.field(name=wire_name, default=msgspec.UNSET)))
            for attribute, alias in zip(attributes, aliases):
                definitions.append((attribute, annotation, msgspec.field(name=alias, default=msgspec.UNSET)))
            info.aliased.append((
                field.name, attributes, wire_name,
                field.default, field.default_factory,
                field.default is MISSING and field.default_factory is MISSING and _allows_none(annotation),
            ))
            continue

        spec = (field.name, annotation, msgspec.field(**field_options))
        definitions.append(spec)

    # 2. Process properties automatically
    # A snapshot: msgspec stores its type cache on the class, so another thread may add to this dict meanwhile.
    for name, value in vars(info.source).copy().items():
        if isinstance(value, property) and name not in dataclass_fields:
            # Extract the type annotation directly from the getter function signature
            if value.fset is not None:
                _, _, included, json_name = _get_property_directive(value.fset)

                if included or json_name is not None:
                    raise ValueError(
                        f"{info.source.__qualname__}.{name}: "
                        "fplit.json with msgspec backend doesn't support "
                        "JProp/JInclude on property setters"
                    )

            annotation, ignored, included, json_name = _get_property_directive(value.fget)

            if not included and json_name is None:
                continue
            if _field_aliases(get_type_hints(value.fget, include_extras=True).get("return")):
                raise ValueError(f"{info.source.__qualname__}.{name}: JProp aliases are only supported on fields")

            annotation = _rewrite_type(annotation, info, graph)
            wire_name = json_name if json_name is not None else _apply_naming_policy(name, jso.naming_policy)

            # Map the field into the C-struct. Default to None so the inbound parser never complains.
            spec = (name, annotation, msgspec.field(name=wire_name, default=None))
            definitions.append(spec)


    return definitions


def _register_forward_refs(
        graph: dict[type, _WireType],
) -> None:
    """Expose every graph reference in each participating module."""
    namespaces = []

    for info in graph.values():
        if not any(info.namespace is ns for ns in namespaces):
            namespaces.append(info.namespace)

    for namespace in namespaces:
        for info in graph.values():
            setattr(namespace, info.ref_name, info.struct)


def _behavior_namespace(source: type) -> dict[str, Any]:
    return {
        name: value
        for name, value in vars(source).copy().items()
        if (
                not name.startswith("__")
                and (callable(value) or isinstance(value, property))
        )
        # pyrefly: ignore [implicit-any-lambda]
    } | {  "__class__": property(lambda self, cls=source: cls) }


def _create_structs(
        graph: dict[type, _WireType],
        jso: JsonSerializerOptions,
) -> None:
    """Create the generated msgspec structs for every node in the graph."""
    for wt in graph.values():
        fields = _struct_fields(wt, graph, jso)
        _check_wire_names(wt.source, fields)
        namespace = _behavior_namespace(wt.source)
        if wt.aliased:
            namespace["__post_init__"] = _resolve_aliases(wt.aliased)
        wt.struct = msgspec.defstruct(
            wt.class_name,
            fields,
            module=wt.module_name,
            namespace=namespace,
            rename=None,
            kw_only=True,  # optional fields may precede required ones (dataclass order)
            omit_defaults=jso.default_handling.value == JsonDefaultHandling.exclude,
            forbid_unknown_fields=jso.unknown_field_handling.value == JsonUnknownFieldHandling.disallow,
        )


def _check_wire_names(source: type, fields: list[tuple[Any, ...]]) -> None:
    seen: dict[str, str] = {}
    for attribute, _, options in fields:
        wire = options.name if options.name is not None else attribute
        owner = attribute.split("_flpit_alias_", 1)[1].rsplit("_", 1)[0] if attribute.startswith("_flpit_alias_") else attribute
        if wire in seen and seen[wire] != owner:
            raise ValueError(f"{source.__qualname__}: '{owner}' and '{seen[wire]}' both map to JSON name '{wire}'")
        seen.setdefault(wire, owner)


def _resolve_aliases(aliased: list[tuple[str, tuple[str, ...], str, Any, Any, bool]]) -> Any:
    unset = msgspec.UNSET

    def __post_init__(self: Any) -> None:
        for name, attributes, wire, default, factory, implicit_none in aliased:
            if getattr(self, name) is unset:
                value = next((getattr(self, a) for a in attributes if getattr(self, a) is not unset), unset)
                if value is unset:
                    if default is not MISSING:
                        value = default
                    elif factory is not MISSING:
                        value = factory()
                    elif implicit_none:
                        value = None
                    else:
                        raise ValueError(f"Object missing required field `{wire}`")
                setattr(self, name, value)
            for attribute in attributes:
                setattr(self, attribute, unset)

    return __post_init__


def _validate_structs(graph: dict[type, _WireType]) -> None:
    """Force msgspec to inspect each generated struct after refs are registered."""
    for wt in graph.values():
        msgspec.inspect.type_info(wt.struct)


def _publish_structs(graph: dict[type, _WireType]) -> None:
    # Publish the readable generated class names.
    for wt in graph.values():
        setattr(wt.namespace, wt.class_name, wt.struct)


def _build_graph(
        roots: tuple[type, ...],
        jso: JsonSerializerOptions,
        mode: str = "encode",
) -> dict[type, _WireType]:
    graph = _discover_graph(roots, mode)
    _create_structs(graph, jso)
    _register_forward_refs(graph)
    _validate_structs(graph)
    _publish_structs(graph)
    return graph


# ---------------------------------------------------------------------
# Cache and public API
# ---------------------------------------------------------------------

# we must only build new when the
_jso_registry: dict[str, JsonSerializerOptions] = {}
_registry_lock = threading.Lock()


@lru_cache(maxsize=None)
def _wrapped_lru(roots: tuple[type, ...], jso_id: str, mode: str = "encode"):
    with _registry_lock:
        jso = _jso_registry[jso_id]

    return _build_graph(roots, jso, mode)


@lru_cache(maxsize=None)
def _cached_wire_type(target_type: object, jso_id: str, mode: str = "encode"):
    roots = tuple(_nested_dataclasses(target_type))

    if not roots:
        raise TypeError(
            "Only @dataclass are supported!, "
            f"got {target_type!r}"
        )

    graph_roots = tuple(sorted(set(roots), key=id))
    graph = _wrapped_lru(graph_roots, jso_id, mode)

    return _rewrite_type(
        target_type,
        graph[roots[0]],
        graph,
        resolve=True,
    )


def wire_type_for(target_type: type, jso: JsonSerializerOptions, mode: str = "encode") -> type:
    """Generated struct type for ``target_type``; ``mode="decode"`` for decoding JSON."""
    jso_id = jso.fingerprint

    with _registry_lock:
        _jso_registry[jso_id] = jso

    return _cached_wire_type(target_type, jso_id, mode)



# ---------------------------------------------------------------------
# Registry hooks
# ---------------------------------------------------------------------

_PLAIN_ITEMS: frozenset[Any] = frozenset({int, float, str, bool, Any, type(None)})


def _not_array(obj: Any) -> bool:
    return isinstance(obj, (str, bytes, bytearray, Mapping)) or not isinstance(obj, Iterable)


def _make_hook(tp: Any) -> typing.Callable[[Any], Any]:
    """Build the conversion for one unknown type once; ``_dec_hook`` caches it per type."""
    origin = get_origin(tp) or tp
    args = get_args(tp)
    item = args[0] if args else Any

    if origin is _WireCollection:
        # struct side of a registered collection: a validated plain list
        as_list: Any = list[item]

        _ensure_type_info(as_list)

        def wire(obj: Any) -> Any:
            if type(obj) is not list:
                if _not_array(obj):
                    raise msgspec.ValidationError(f"Expected `array`, got `{type(obj).__name__}`")
                obj = list(obj)
            return _WireCollection(msgspec.convert(obj, as_list, from_attributes=True, dec_hook=_dec_hook))
        return wire

    collection = _core.collection_handler(origin)
    if collection is not None:
        factory = collection.factory
        base: Any = (collection.base if not args
                     else tuple[item, ...] if collection.base is tuple
                     else typing.cast(Any, collection.base)[item])
        # Items coming from the struct side were validated already; plain values need no second pass.
        reuse = collection.base is list and item in _PLAIN_ITEMS
        _ensure_type_info(base)

        def dataclass_side(obj: Any) -> Any:
            # Lists here come from decoded structs (msgspec validated them); plain items need no second pass.
            if reuse and (type(obj) is list or type(obj) is _WireCollection):
                return factory(obj)
            if type(obj) is not list:
                if _not_array(obj):
                    raise msgspec.ValidationError(f"Expected `array`, got `{type(obj).__name__}`")
                obj = list(obj)
            return factory(msgspec.convert(obj, base, from_attributes=True, dec_hook=_dec_hook))
        return dataclass_side

    handler = _core.value_handler(tp)
    if handler is not None:
        decode = handler.decode

        def value(obj: Any) -> Any:
            if isinstance(obj, tp):
                return obj
            try:
                return decode(obj)
            except (ValueError, TypeError) as exc:
                raise msgspec.ValidationError(f"Invalid `{tp.__name__}`: {exc}") from exc
        return value

    def unsupported(obj: Any) -> Any:
        raise msgspec.ValidationError(f"flpit.json: unsupported type {getattr(tp, '__qualname__', tp)!r}")
    return unsupported


_hooks: dict[Any, typing.Callable[[Any], Any]] = {}
_hooks_version = -1


def _dec_hook(tp: Any, obj: Any) -> Any:
    """Called by msgspec for every type it doesn't know (registry types).

    It runs on three occasions: decoding JSON (obj is the raw JSON value),
    converting the generated Struct into the dataclass and converting the
    dataclass into the Struct when serializing. The work per type is prepared
    once (``_make_hook``) and cached until the registry changes.
    """
    global _hooks_version
    if _hooks_version != _core._registry_version:
        _core.registry_version()          # loads the defaults on first use
        _hooks.clear()
        _hooks_version = _core._registry_version
    try:
        hook = _hooks[tp]
    except KeyError:
        hook = _hooks[tp] = _make_hook(tp)
    except TypeError:                     # unhashable annotation
        hook = _make_hook(tp)
    return hook(obj)


def _enc_hook(obj: Any) -> Any:
    handler = _core.value_handler(type(obj))
    if handler is not None:
        return handler.encode(obj)
    if _core.collection_handler(type(obj)) is not None:
        return list(obj)
    raise NotImplementedError(f"flpit.json: cannot serialize {type(obj).__qualname__}")


_type_info_ready: set[Any] = set()
_type_info_lock = threading.Lock()


def _ensure_type_info(tp: Any) -> None:
    """Have msgspec build its information for ``tp`` (and the types in it) on one thread, before first use.

    msgspec builds that information lazily, on a type's first decode or convert, and caches it on the type.
    On free-threaded Python, threads using a type for the first time at once can crash the interpreter (a
    segmentation fault in msgspec._core, msgspec 0.22): one thread reads the information while another is
    still building it. Once it is complete, concurrent use is safe. So the first use of each type runs here,
    under a lock; afterwards this is one set lookup.
    """
    try:
        if tp in _type_info_ready:
            return
    except TypeError:  # unhashable: nothing to remember it by; msgspec does not cache it on a type either
        return
    with _type_info_lock:
        if tp in _type_info_ready:
            return
        try:
            msgspec.json.Decoder(type=tp, dec_hook=_dec_hook)
        except (TypeError, ValueError):
            pass  # not a type msgspec handles itself: the conversion goes through the hooks
        _type_info_ready.add(tp)


@lru_cache(maxsize=256)
def _get_decoder(wire_type: Any):
    _ensure_type_info(wire_type)
    return msgspec.json.Decoder(type=wire_type, dec_hook=_dec_hook)


_JSON_ENCODER = msgspec.json.Encoder(enc_hook=_enc_hook)

class Backend:
    name = "msgspec"


    @staticmethod
    def deserialize[T](
            data: bytes | str,
            target: type[T],
            jso: JsonSerializerOptions | None = None
    ) -> T:
        if data is None:
            raise JsonDeserializationError("data must not be None")

        if jso is None:
            jso = JsonSerializerOptions()

        wire_type = wire_type_for(target, jso, "decode")

        try:
            parsed = _get_decoder(wire_type).decode(data)

            if jso.native:
                return parsed

            _ensure_type_info(target)
            result = msgspec.convert(
                parsed,
                target,
                from_attributes=True,
                dec_hook=_dec_hook,
            )

            return result
        except msgspec.MsgspecError as exc:
            raise JsonDeserializationError(str(exc)) from exc

    @staticmethod
    def serialize[T](
            data: Any,
            target: type[T],
            jso: JsonSerializerOptions | None = None
    ) -> str:
        if data is None:
            raise JsonSerializationError("data must not be None")

        return Backend.serialize_bytes(data, target, jso).decode("utf-8")

    @staticmethod
    def serialize_bytes[T](
            data: Any,
            target: type[T],
            jso: JsonSerializerOptions | None = None
    ) -> bytes:
        if jso is None:
            jso = JsonSerializerOptions()

        wire_type = wire_type_for(target, jso)
        _ensure_type_info(wire_type)
        try:
            wire_obj = msgspec.convert(data, wire_type, from_attributes=True, dec_hook=_dec_hook)
            return _JSON_ENCODER.encode(wire_obj)
        except msgspec.MsgspecError as exc:
            raise JsonSerializationError(str(exc)) from exc

    @staticmethod
    def serialize_to[T](
            it: Iterable[T],
            target: type[T],
            output: typing.BinaryIO | typing.TextIO,
            jso: JsonSerializerOptions | None = None,
    ) -> None:
        import io
        if jso is None:
            jso = JsonSerializerOptions()

        if isinstance(output, io.TextIOBase):
            def write(data: bytes) -> None:
                output.write(data.decode("utf-8"))

        elif isinstance(
                output,
                (io.BufferedIOBase, io.RawIOBase),
        ):
            def write(data: bytes) -> None:
                output.write(data)
        else:
            raise TypeError("output must be ByteWriter or TextWriter")

        first = True
        wire_type = wire_type_for(target, jso)
        _ensure_type_info(wire_type)

        write(b"[")

        for item in iter(it):
            if not first:
                write(b",")

            wire_obj = msgspec.convert(item, wire_type, from_attributes=True, dec_hook=_dec_hook)
            write(_JSON_ENCODER.encode(wire_obj))
            first = False

        write(b']')
