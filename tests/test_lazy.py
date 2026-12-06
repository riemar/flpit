"""Lazy under concurrency, and AsyncLazy. The ported .NET tests are in nettests/threading/test_lazy.py."""
from __future__ import annotations

import gc
import threading
import weakref

import pytest

from flpit.task import Task
from flpit.threading import AsyncLazy, Lazy, LazyThreadSafetyMode

THREADS = 32


def read_concurrently(lazy: Lazy[object]) -> list[object]:
    """``lazy.value`` from many threads released at once."""
    barrier = threading.Barrier(THREADS)
    results: list[object] = [None] * THREADS

    def read(i: int) -> None:
        barrier.wait()
        results[i] = lazy.value

    threads = [threading.Thread(target=read, args=(i,)) for i in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return results


# -- Lazy ------------------------------------------------------------------------------------------

def test_execution_and_publication_runs_the_factory_once():
    calls = []
    entered = threading.Event()

    def factory():
        calls.append(1)
        entered.set()
        threading.Event().wait(0.05)  # keep the others arriving while it runs
        return object()

    lazy = Lazy(factory)
    results = read_concurrently(lazy)
    assert len(calls) == 1
    assert all(r is results[0] for r in results)


def test_publication_only_publishes_one_value():
    calls = []
    release = threading.Barrier(THREADS)

    def factory():
        calls.append(1)
        try:
            release.wait(5)  # all start the factory before any publishes
        except threading.BrokenBarrierError:
            pass
        return object()

    lazy = Lazy(factory, LazyThreadSafetyMode.PUBLICATION_ONLY)
    results = read_concurrently(lazy)
    assert len(calls) > 1  # ran concurrently
    assert all(r is results[0] for r in results)  # yet everyone got the published one
    assert lazy.value is results[0]


def test_the_factory_is_released_after_creation():
    class Captured:
        pass

    def make_factory():
        captured = Captured()
        return (lambda: captured is not None), weakref.ref(captured)

    factory, ref = make_factory()
    lazy = Lazy(factory)
    del factory
    assert lazy.value is True
    gc.collect()
    assert ref() is None  # the factory and what it captured are gone; the value stays


def test_lazy_without_a_type_or_factory_explains_itself():
    with pytest.raises(TypeError, match=r"Lazy\[T\]\(\)"):
        Lazy().value


def test_repr():
    lazy = Lazy(lambda: 5)
    assert repr(lazy) == "Lazy(<value not created>)"
    lazy.value
    assert repr(lazy) == "Lazy(value=5)"


# -- AsyncLazy -------------------------------------------------------------------------------------

def test_async_lazy_starts_once_for_concurrent_callers():
    calls = []
    gate = threading.Event()

    async def factory():
        calls.append(1)
        await Task.run(gate.wait, 10)
        return object()

    lazy = AsyncLazy(factory)
    assert not lazy.is_started

    async def get():
        return await lazy

    tasks = [Task.run(get) for _ in range(THREADS)]
    gate.set()
    results = [t.result() for t in tasks]
    assert len(calls) == 1
    assert all(r is results[0] for r in results)
    assert lazy.is_value_created
    assert lazy.task is lazy.task


def test_async_lazy_accepts_a_plain_factory():
    lazy = AsyncLazy(lambda: 7)
    assert lazy.task.result() == 7


def test_async_lazy_retries_after_a_failure_by_default():
    attempts = []

    async def factory():
        attempts.append(1)
        if len(attempts) == 1:
            raise ConnectionError("first try fails")
        return "connected"

    lazy = AsyncLazy(factory)
    with pytest.raises(ConnectionError):
        lazy.task.result()
    assert not lazy.is_value_created
    assert lazy.task.result() == "connected"
    assert len(attempts) == 2
    assert lazy.task.result() == "connected"
    assert len(attempts) == 2


def test_async_lazy_keeps_the_failure_without_retry():
    attempts = []

    async def factory():
        attempts.append(1)
        raise ConnectionError("fails")

    lazy = AsyncLazy(factory, retry_on_failure=False)
    first = lazy.task
    with pytest.raises(ConnectionError):
        first.result()
    assert lazy.task is first
    assert len(attempts) == 1


def test_async_lazy_validates_its_factory():
    with pytest.raises(TypeError):
        AsyncLazy(None)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        AsyncLazy(5)  # type: ignore[arg-type]


def test_async_lazy_concurrent_first_reads_share_one_start():
    # Many threads reach the first read at once, again and again: one start per AsyncLazy.
    for _ in range(50):
        calls = []
        lazy = AsyncLazy(lambda: calls.append(1))
        barrier = threading.Barrier(THREADS)
        seen = []

        def first_read():
            barrier.wait()
            seen.append(lazy.task)

        threads = [threading.Thread(target=first_read) for _ in range(THREADS)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        lazy.task.wait(10)
        assert len(calls) == 1
        assert all(task is seen[0] for task in seen)
