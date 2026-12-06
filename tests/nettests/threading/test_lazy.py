"""
Copyright (c) .NET Foundation and Contributors
Copyright (c) FlpIt
SPDX-License-Identifier: MIT

Behavioral tests for FlpIt's Lazy implementation.

Test names and scenarios ported from:
- LazyTests.cs:
  https://github.com/dotnet/runtime/blob/main/src/libraries/System.Runtime/tests/System.Runtime.Tests/System/LazyTests.cs

Every upstream test keeps its name with a ``test_`` prefix; private helpers keep
their upstream names. Mapping to FlpIt's Python API:

- ``new Lazy<T>(...)`` is ``Lazy(...)``; without a value factory the type is given as
  ``Lazy[T]()``, and ``T()`` plays ``Activator.CreateInstance``. ``new Lazy<T>(T value)``
  is ``Lazy.from_value(value)``. ``Value`` / ``IsValueCreated`` / ``ToString()`` are
  ``value`` / ``is_value_created`` / ``str()``.
- ``LazyThreadSafetyMode.None`` / ``PublicationOnly`` / ``ExecutionAndPublication`` are
  ``NONE`` / ``PUBLICATION_ONLY`` / ``EXECUTION_AND_PUBLICATION``.
- ``ArgumentNullException`` / ``ArgumentOutOfRangeException`` / ``InvalidOperationException``
  are ``ArgumentNullError`` / ``ArgumentOutOfRangeError`` / ``InvalidOperationError``.
- ``MissingMemberException`` (no parameterless constructor) is the ``TypeError`` of
  calling ``T()``. ``string`` has no parameterless constructor in .NET, but ``str()``
  works in Python, so the cases that rely on that use ``NoDefaultCtor`` instead.
- ``TargetInvocationException``: .NET wraps the constructor's exception because it
  calls it through reflection. ``T()`` is a plain call, so the exception arrives as is.
- ``LazyInitializer.EnsureInitialized`` takes ``ref`` parameters, which Python has no
  counterpart for; it isn't ported, and its tests are skipped with that reason.
"""
from __future__ import annotations

from typing import Any

import pytest

from flpit.core.linq import ArgumentNullError, ArgumentOutOfRangeError, InvalidOperationError
from flpit.threading import Lazy, LazyThreadSafetyMode

EXECUTION_AND_PUBLICATION = LazyThreadSafetyMode.EXECUTION_AND_PUBLICATION
NONE = LazyThreadSafetyMode.NONE
PUBLICATION_ONLY = LazyThreadSafetyMode.PUBLICATION_ONLY

LAZY_INITIALIZER = "LazyInitializer.EnsureInitialized (ref parameters) is not ported"


class NoDefaultCtor:
    def __init__(self, x: int) -> None:
        pass


class HasDefaultCtor:
    pass


def VerifyLazy(lazy: Lazy[Any], expectedValue: Any, hasValue: bool, isValueCreated: bool) -> None:
    assert lazy.is_value_created == isValueCreated
    if hasValue:
        assert lazy.value == expectedValue
        assert lazy.is_value_created
    else:
        with pytest.raises(TypeError):  # MissingMemberException: value could not be created
            lazy.value
        assert not lazy.is_value_created


def test_Ctor() -> None:
    lazyString = Lazy[NoDefaultCtor]()
    VerifyLazy(lazyString, "", hasValue=False, isValueCreated=False)

    lazyObject = Lazy[int]()
    VerifyLazy(lazyObject, 0, hasValue=True, isValueCreated=False)


@pytest.mark.parametrize("isThreadSafe", [True, False])
def test_Ctor_Bool(isThreadSafe: bool) -> None:
    lazyString = Lazy[NoDefaultCtor](isThreadSafe)
    VerifyLazy(lazyString, "", hasValue=False, isValueCreated=False)


def test_Ctor_ValueFactory() -> None:
    lazyString = Lazy(lambda: "foo")
    VerifyLazy(lazyString, "foo", hasValue=True, isValueCreated=False)

    lazyInt = Lazy(lambda: 1)
    VerifyLazy(lazyInt, 1, hasValue=True, isValueCreated=False)


def test_Ctor_ValueFactory_NullValueFactory_ThrowsArguentNullException() -> None:
    with pytest.raises(ArgumentNullError, match="valueFactory"):
        Lazy(None)  # type: ignore[arg-type]  # Value factory is null


def test_Ctor_LazyThreadSafetyMode() -> None:
    lazyString = Lazy[NoDefaultCtor](PUBLICATION_ONLY)
    VerifyLazy(lazyString, "", hasValue=False, isValueCreated=False)


def test_Ctor_LazyThreadSafetyMode_InvalidMode_ThrowsArgumentOutOfRangeException() -> None:
    with pytest.raises(ArgumentOutOfRangeError, match="mode"):
        Lazy[str](NONE - 1)  # Invalid thread saftety mode
    with pytest.raises(ArgumentOutOfRangeError, match="mode"):
        Lazy[str](EXECUTION_AND_PUBLICATION + 1)  # Invalid thread saftety mode


@pytest.mark.parametrize("isThreadSafe", [True, False])
def test_Ctor_ValueFactor_Bool(isThreadSafe: bool) -> None:
    lazyString = Lazy(lambda: "foo", isThreadSafe)
    VerifyLazy(lazyString, "foo", hasValue=True, isValueCreated=False)


def test_Ctor_ValueFactory_Bool_NullValueFactory_ThrowsArgumentNullException() -> None:
    with pytest.raises(ArgumentNullError, match="valueFactory"):
        Lazy(None, False)  # type: ignore[arg-type]  # Value factory is null


def test_Ctor_ValueFactor_LazyThreadSafetyMode() -> None:
    lazyString = Lazy(lambda: "foo", PUBLICATION_ONLY)
    VerifyLazy(lazyString, "foo", hasValue=True, isValueCreated=False)

    lazyInt = Lazy(lambda: 1, PUBLICATION_ONLY)
    VerifyLazy(lazyInt, 1, hasValue=True, isValueCreated=False)


def test_Ctor_ValueFactor_LazyThreadSafetyMode_Invalid() -> None:
    with pytest.raises(ArgumentNullError, match="valueFactory"):
        Lazy(None, PUBLICATION_ONLY)  # type: ignore[arg-type]  # Value factory is null

    with pytest.raises(ArgumentOutOfRangeError, match="mode"):
        Lazy(lambda: "foo", NONE - 1)  # Invalid thread saftety mode
    with pytest.raises(ArgumentOutOfRangeError, match="mode"):
        Lazy(lambda: "foof", EXECUTION_AND_PUBLICATION + 1)  # Invalid thread saftety mode


def test_ToString_DoesntForceAllocation() -> None:
    lazy = Lazy(lambda: 1)
    assert str(lazy) != "1"
    assert not lazy.is_value_created

    tmp = lazy.value
    assert str(lazy) == "1"


def Value_Invalid_Impl(x: list[Lazy[int] | None], lazy: Lazy[int]) -> None:
    x[0] = lazy
    with pytest.raises(InvalidOperationError):
        lazy.value


def test_Value_Invalid() -> None:
    x: list[Lazy[int] | None] = [None]  # stands in for the ref local

    def f() -> int:
        return x[0].value  # type: ignore[union-attr]

    Value_Invalid_Impl(x, Lazy(f))
    Value_Invalid_Impl(x, Lazy(f, True))
    Value_Invalid_Impl(x, Lazy(f, False))
    Value_Invalid_Impl(x, Lazy(f, EXECUTION_AND_PUBLICATION))
    Value_Invalid_Impl(x, Lazy(f, NONE))

    # When used with LazyThreadSafetyMode.PublicationOnly this causes a stack overflow
    # Value_Invalid_Impl(x, Lazy(f, PUBLICATION_ONLY))


class InitiallyExceptionThrowingCtor:
    counter = 0

    @staticmethod
    def getValue() -> int:
        InitiallyExceptionThrowingCtor.counter += 1
        if InitiallyExceptionThrowingCtor.counter < 5:
            raise Exception()
        return InitiallyExceptionThrowingCtor.counter

    def __init__(self) -> None:
        self.Value = InitiallyExceptionThrowingCtor.getValue()


def Ctor_ExceptionRecovery_MemberData() -> list[Lazy[InitiallyExceptionThrowingCtor]]:
    return [
        Lazy[InitiallyExceptionThrowingCtor](),
        Lazy[InitiallyExceptionThrowingCtor](True),
        Lazy[InitiallyExceptionThrowingCtor](False),
        Lazy[InitiallyExceptionThrowingCtor](EXECUTION_AND_PUBLICATION),
        Lazy[InitiallyExceptionThrowingCtor](NONE),
        Lazy[InitiallyExceptionThrowingCtor](PUBLICATION_ONLY),
    ]


def test_Ctor_ExceptionRecovery() -> None:
    for lazy in Ctor_ExceptionRecovery_MemberData():
        InitiallyExceptionThrowingCtor.counter = 0
        result = None
        for _ in range(10):
            try:
                result = lazy.value
            except Exception:
                pass
        assert result is not None
        assert result.Value == 5


class _Counter:
    value = 0


def Value_ExceptionRecovery_IntImpl(lazy: Lazy[int], counter: _Counter, expected: int) -> None:
    counter.value = 0
    result = 0
    for _ in range(10):
        try:
            result = lazy.value
        except Exception:
            pass
    assert expected == result


def Value_ExceptionRecovery_StringImpl(lazy: Lazy[str], counter: _Counter, expected: str | None) -> None:
    counter.value = 0
    result = None
    for _ in range(10):
        try:
            result = lazy.value
        except Exception:
            pass
    assert expected == result


def test_Value_ExceptionRecovery() -> None:
    counter = _Counter()  # set in test function

    def fint() -> int:
        counter.value += 1
        if counter.value < 5:
            raise Exception()
        return counter.value

    def fobj() -> str:
        counter.value += 1
        if counter.value < 5:
            raise Exception()
        return str(counter.value)

    Value_ExceptionRecovery_IntImpl(Lazy(fint), counter, 0)
    Value_ExceptionRecovery_IntImpl(Lazy(fint, True), counter, 0)
    Value_ExceptionRecovery_IntImpl(Lazy(fint, False), counter, 0)
    Value_ExceptionRecovery_IntImpl(Lazy(fint, EXECUTION_AND_PUBLICATION), counter, 0)
    Value_ExceptionRecovery_IntImpl(Lazy(fint, NONE), counter, 0)
    Value_ExceptionRecovery_IntImpl(Lazy(fint, PUBLICATION_ONLY), counter, 5)

    Value_ExceptionRecovery_StringImpl(Lazy(fobj), counter, None)
    Value_ExceptionRecovery_StringImpl(Lazy(fobj, True), counter, None)
    Value_ExceptionRecovery_StringImpl(Lazy(fobj, False), counter, None)
    Value_ExceptionRecovery_StringImpl(Lazy(fobj, EXECUTION_AND_PUBLICATION), counter, None)
    Value_ExceptionRecovery_StringImpl(Lazy(fobj, NONE), counter, None)
    Value_ExceptionRecovery_StringImpl(Lazy(fobj, PUBLICATION_ONLY), counter, str(5))


class MyException(Exception):
    def __init__(self, value: int) -> None:
        super().__init__(value)
        self.Value = value


class ExceptionInCtor:
    def __init__(self, value: int = 99) -> None:
        raise MyException(value)


def _throw_99() -> int:
    raise MyException(99)


def Value_Func_Exception_MemberData() -> list[Lazy[int]]:
    return [
        Lazy(_throw_99),
        Lazy(_throw_99, True),
        Lazy(_throw_99, False),
        Lazy(_throw_99, EXECUTION_AND_PUBLICATION),
        Lazy(_throw_99, NONE),
        Lazy(_throw_99, PUBLICATION_ONLY),
    ]


@pytest.mark.parametrize("lazy", Value_Func_Exception_MemberData())
def test_Value_Func_Exception(lazy: Lazy[int]) -> None:
    with pytest.raises(MyException):
        lazy.value


def Value_FuncCtor_Exception_MemberData() -> list[Lazy[ExceptionInCtor]]:
    return [
        Lazy(lambda: ExceptionInCtor(99)),
        Lazy(lambda: ExceptionInCtor(99), True),
        Lazy(lambda: ExceptionInCtor(99), False),
        Lazy(lambda: ExceptionInCtor(99), EXECUTION_AND_PUBLICATION),
        Lazy(lambda: ExceptionInCtor(99), NONE),
        Lazy(lambda: ExceptionInCtor(99), PUBLICATION_ONLY),
    ]


@pytest.mark.parametrize("lazy", Value_FuncCtor_Exception_MemberData())
def test_Value_FuncCtor_Exception(lazy: Lazy[ExceptionInCtor]) -> None:
    with pytest.raises(MyException):
        lazy.value


def Value_TargetInvocationException_MemberData() -> list[Lazy[ExceptionInCtor]]:
    return [
        Lazy[ExceptionInCtor](),
        Lazy[ExceptionInCtor](True),
        Lazy[ExceptionInCtor](False),
        Lazy[ExceptionInCtor](EXECUTION_AND_PUBLICATION),
        Lazy[ExceptionInCtor](NONE),
        Lazy[ExceptionInCtor](PUBLICATION_ONLY),
    ]


@pytest.mark.parametrize("lazy", Value_TargetInvocationException_MemberData())
def test_Value_TargetInvocationException(lazy: Lazy[ExceptionInCtor]) -> None:
    with pytest.raises(MyException):  # TargetInvocationException: no reflection wrapper in Python
        lazy.value


def Exceptions_Func_Idempotent_MemberData() -> list[Lazy[int]]:
    return [
        Lazy(_throw_99),
        Lazy(_throw_99, True),
        Lazy(_throw_99, False),
        Lazy(_throw_99, EXECUTION_AND_PUBLICATION),
        Lazy(_throw_99, NONE),
    ]


@pytest.mark.parametrize("x", Exceptions_Func_Idempotent_MemberData())
def test_Exceptions_Func_Idempotent(x: Lazy[int]) -> None:
    with pytest.raises(Exception) as e:
        x.value
    with pytest.raises(Exception) as again:
        x.value
    assert e.value is again.value


def Exceptions_Ctor_Idempotent_MemberData() -> list[Lazy[ExceptionInCtor]]:
    return [
        Lazy(lambda: ExceptionInCtor(99)),
        Lazy(lambda: ExceptionInCtor(99), True),
        Lazy(lambda: ExceptionInCtor(99), False),
        Lazy(lambda: ExceptionInCtor(99), EXECUTION_AND_PUBLICATION),
        Lazy(lambda: ExceptionInCtor(99), NONE),
    ]


@pytest.mark.parametrize("x", Exceptions_Ctor_Idempotent_MemberData())
def test_Exceptions_Ctor_Idempotent(x: Lazy[ExceptionInCtor]) -> None:
    with pytest.raises(Exception) as e:
        x.value
    with pytest.raises(Exception) as again:
        x.value
    assert e.value is again.value


def Exceptions_Func_NotIdempotent_MemberData() -> list[Lazy[int]]:
    return [Lazy(_throw_99, PUBLICATION_ONLY)]


def Exceptions_Ctor_NotIdempotent_MemberData() -> list[Lazy[ExceptionInCtor]]:
    return [
        Lazy[ExceptionInCtor](),
        Lazy[ExceptionInCtor](True),
        Lazy[ExceptionInCtor](False),
        Lazy[ExceptionInCtor](EXECUTION_AND_PUBLICATION),
        Lazy[ExceptionInCtor](NONE),
        Lazy[ExceptionInCtor](PUBLICATION_ONLY),
        Lazy(lambda: ExceptionInCtor(99), PUBLICATION_ONLY),
    ]


@pytest.mark.parametrize("x", Exceptions_Func_NotIdempotent_MemberData())
def test_Exceptions_Func_NotIdempotent(x: Lazy[int]) -> None:
    with pytest.raises(Exception) as e:
        x.value
    with pytest.raises(Exception) as again:
        x.value
    assert e.value is not again.value


@pytest.mark.parametrize("x", Exceptions_Ctor_NotIdempotent_MemberData())
def test_Exceptions_Ctor_NotIdempotent(x: Lazy[ExceptionInCtor]) -> None:
    with pytest.raises(Exception) as e:
        x.value
    with pytest.raises(Exception) as again:
        x.value
    assert e.value is not again.value


@pytest.mark.parametrize("mode", [EXECUTION_AND_PUBLICATION, NONE])
def test_Value_ThrownException_DoesntCreateValue(mode: LazyThreadSafetyMode) -> None:
    def factory() -> str:
        raise ZeroDivisionError()

    lazy = Lazy(factory, mode)

    with pytest.raises(ZeroDivisionError) as exception1:
        lazy.value
    with pytest.raises(ZeroDivisionError) as exception2:
        lazy.value
    assert exception1.value is exception2.value

    assert not lazy.is_value_created


def test_Value_ThrownException_DoesntCreateValue_PublicationOnly() -> None:
    def factory() -> str:
        raise ZeroDivisionError()

    lazy = Lazy(factory, PUBLICATION_ONLY)

    with pytest.raises(ZeroDivisionError) as exception1:
        lazy.value
    with pytest.raises(ZeroDivisionError) as exception2:
        lazy.value
    assert exception1.value is not exception2.value

    assert not lazy.is_value_created


@pytest.mark.skip(reason=LAZY_INITIALIZER)
def test_EnsureInitialized_SimpleRefTypes() -> None: ...


@pytest.mark.skip(reason=LAZY_INITIALIZER)
def test_EnsureInitialized_SimpleRefTypes_Invalid() -> None: ...


@pytest.mark.skip(reason=LAZY_INITIALIZER)
def test_EnsureInitialized_ComplexRefTypes() -> None: ...


@pytest.mark.skip(reason=LAZY_INITIALIZER)
def test_EnsureInitialized_ComplexRefTypes_Invalid() -> None: ...


@pytest.mark.skip(reason=LAZY_INITIALIZER)
def test_LazyInitializerComplexValueTypes() -> None: ...


def test_Ctor_Value_ReferenceType() -> None:
    lazyString = Lazy.from_value("abc")
    VerifyLazy(lazyString, "abc", hasValue=True, isValueCreated=True)


def test_Ctor_Value_ValueType() -> None:
    lazyObject = Lazy.from_value(123)
    VerifyLazy(lazyObject, 123, hasValue=True, isValueCreated=True)


@pytest.mark.skip(reason=LAZY_INITIALIZER)
def test_EnsureInitialized_FuncInitializationWithoutTrackingBool_Uninitialized() -> None: ...


@pytest.mark.skip(reason=LAZY_INITIALIZER)
def test_EnsureInitialized_FuncInitializationWithoutTrackingBool_Initialized() -> None: ...


@pytest.mark.skip(reason=LAZY_INITIALIZER)
def test_EnsureInitializer_FuncInitializationWithoutTrackingBool_Null() -> None: ...
