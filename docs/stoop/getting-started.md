---
description: "Getting started with flpit-stoop: a first app with sync and async handlers, running it, and testing it with TestServer."
---
# Getting started

## A first app

Save this as `shop.py`:

```python
from dataclasses import dataclass

from flpit.stoop import CancellationToken, Stoop, Task

app = Stoop(title="Shop")


@dataclass
class Item:
    item_id: int
    name: str


@app.get("/items/{item_id:int}")
def get_item(item_id: int) -> Item:  # sync: runs on a pool worker
    return Item(item_id, "widget")


@app.post("/items", status_code=201)
async def create(item: Item, token: CancellationToken) -> Item:  # cancelled if the client leaves
    await Task.delay(0.1, token=token)
    return item
```

Dataclasses go out as JSON with camelCase names (`{"itemId": 7, "name": "widget"}`), the default of FlpIt's
[JSON](../guide/json.md) serializer.

## Run it

```bash
uv run stoop run shop:app --port 8000
```

Swagger UI is at `http://127.0.0.1:8000/docs`.

## Test it

`TestServer` runs the app's real request pipeline in the test process, without a socket:

```python
from flpit.stoop.testing import TestServer

from shop import app


def test_get_item():
    with TestServer(app) as server:
        client = server.create_client()
        response = client.get("/items/7")
        assert response.status_code == 200
        assert response.json() == {"itemId": 7, "name": "widget"}
```

More in [DI and testing](di-and-testing.md). The full feature list is in the
[README](https://github.com/riemar/flpit-stoop#features).
