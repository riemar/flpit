---
description: "Dependency injection in flpit-stoop, modelled on .NET's ServiceCollection, and testing with TestServer."
---
# DI and testing

## Dependency injection

The container is modelled on .NET's `Microsoft.Extensions.DependencyInjection`. Register services by type;
handlers and other services receive them by their annotations:

```python
from flpit.stoop import ServiceCollection, Stoop

services = ServiceCollection()
services.add_singleton(TodoRepository, InMemoryTodoRepository)
services.add_scoped(UnitOfWork)  # one per request

app = Stoop(services=services)


@app.get("/todos")
def todos(repo: TodoRepository, work: UnitOfWork) -> list[Todo]:  # injected by type
    return repo.all()
```

| .NET | flpit-stoop |
|---|---|
| `AddSingleton`, `AddScoped`, `AddTransient` | `add_singleton`, `add_scoped`, `add_transient` |
| Keyed services | keyed services |
| `IEnumerable<T>` | `list[T]` |
| `ValidateOnBuild`, `ValidateScopes` | missing services, cycles and captive dependencies fail when the container is built |
| `IDisposable`, `IAsyncDisposable` | `close()`, `dispose()` or `aclose()`, called in reverse order |
| Scrutor's `Decorate` | `decorate(IService, Wrapper)` |
| `ActivatorUtilities.CreateInstance` | `create_instance` |

A scoped service lives for one request and is closed after the response.

## Testing

`TestServer` is ASP.NET Core's `TestServer`: the real request pipeline (routing, binding, DI, middleware,
serialization) in the test process, with no socket.

```python
from flpit.stoop.testing import TestServer


def test_todos():
    with TestServer(app) as server:
        response = server.create_client().get("/todos")
        assert response.json() == [{"todoId": 1, "title": "write docs"}]
```

The server starts and stops the app (startup and shutdown hooks, hosted services) with the `with` block.
