---
description: "flpit-stoop against FastAPI on uvicorn: one Redis round trip per request, sync and async handlers, free-threaded Python 3.14. How to rerun it."
---
# Benchmarks

## One Redis round trip per request

Each request sends `PING` to Redis over a pooled connection and waits for `+PONG`: a short piece of real I/O.
Both frameworks speak the protocol by hand with their own I/O, so the numbers compare the runtimes, not a client
library. FastAPI uses the plain code a FastAPI app would use: pydantic models, `def` handlers on its thread pool,
`async def` handlers with asyncio streams.

Python 3.14.10 free-threaded, 8 CPUs: the server on 3 cores, the load generator (`oha`, 64 connections) on 4
others. Each cell is the median of 3 runs of 10 s.

| req/s | sync handler | async handler |
|---|---:|---:|
| flpit-stoop | 32,828 | 22,952 |
| FastAPI + uvicorn | 4,323 | 7,730 |
| FastAPI + uvicorn, 3 workers | 5,781 | 13,884 |

| p50 / p99 latency (ms) | sync handler | async handler |
|---|---:|---:|
| flpit-stoop | 1.93 / 2.76 | 2.76 / 4.58 |
| FastAPI + uvicorn | 15.02 / 15.75 | 8.11 / 11.98 |
| FastAPI + uvicorn, 3 workers | 10.74 / 44.79 | 4.42 / 7.77 |

- **Sync is stoop's strongest mode**, as in ASP.NET Core: a blocking call on a pool worker costs less than
  suspending and resuming a coroutine for a wait this short.
- **FastAPI is fastest with `async def`**, because the request stays on its event loop; its `def` handlers go
  through a thread pool and back to the loop.

## Run it yourself

The scripts are in the flpit-stoop repository, under `bench/`:

```bash
git clone https://github.com/riemar/flpit-stoop && cd flpit-stoop
docker run -d --rm --name bench-redis -p 6379:6379 redis:7 --save "" --appendonly no
uv run --group bench python bench/compare_fastapi.py --endpoints redis-sync,redis-async \
    --server-cpus 0-2 --client-cpus 4-7
```

Without `--endpoints` it measures plaintext, JSON, an async handler and parameter binding; `--servers ...,kestrel`
adds ASP.NET Core on Kestrel in a container. Options and setup: [bench/README.md](https://github.com/riemar/flpit-stoop/blob/main/bench/README.md).
