---
description: "flpit-stoop: a web framework in the style of ASP.NET Core's minimal APIs, on FlpIt's Task runtime, served by Granian, with ASP.NET Core's execution model. One process, threads, no asyncio event loop in the request path."
---
# flpit-stoop

**A web framework on FlpIt's Task runtime, with ASP.NET Core's execution model.**

[flpit-stoop](https://github.com/riemar/flpit-stoop) is a web framework in the style of ASP.NET Core's minimal
APIs, with ASP.NET Core's execution model. Granian's Rust threads accept connections and do the HTTP work; your handlers
run on FlpIt's thread pool. One process, no
asyncio event loop in the request path, and on free-threaded Python the handlers run in parallel.

The API will look familiar to FastAPI users; underneath it runs like ASP.NET Core.

```bash
uv add flpit-stoop        # or: pip install flpit-stoop
```

*A stoop is the falcon's high-speed dive. The kestrel is a falcon, which is also where ASP.NET Core's Kestrel
server got its name.*

!!! note "Status"
    0.1.0, alpha: the API may still change. stoop is also FlpIt's real-world test bench: it is where the Task
    runtime runs under load.

## How it runs

```
 Granian (Rust)                              FlpIt Task runtime (Python thread pool)
 ─────────────────────────────────           ────────────────────────────────────────
 accept · TLS · HTTP/1 + HTTP/2 · WS   ──►   match the route
                                              ├─ sync handler  → one pool work item
                                              └─ async handler → Task.run
 response                              ◄──   written straight from the worker
```

- **No event loop in between.** Granian normally hands each request to an asyncio loop. stoop posts it straight
  onto the FlpIt pool.
- **Sync handlers are the fast path.** A plain `def` handler is matched, run and answered in one work item, with no
  coroutine and no Task object. A blocking call holds a worker, and the pool adds workers, as .NET's does.
- **Async handlers** are `async def` on FlpIt Tasks: `await Task.delay(...)`, `CancellationToken`, `Task.when_all`.

## What it has

- Routing with ASP.NET-style constraints (`{id:int}`, `{id:uuid}`), route groups, middleware.
- Parameter binding from path, query, headers and body; validation errors as ASP.NET Core's `ValidationProblemDetails`.
- Dependency injection modelled on .NET's: singleton, scoped and transient lifetimes, keyed services, decorators,
  validation when the container is built.
- A `CancellationToken` per request, cancelled when the client disconnects or the route times out.
- Static files, forms and uploads, streaming, server-sent events, WebSockets, OpenAPI with Swagger UI.
- `TestServer`, like ASP.NET Core's: tests drive the real request pipeline without sockets.

Next: [Getting started](getting-started.md) · [DI and testing](di-and-testing.md) · [Benchmarks](benchmarks.md)
