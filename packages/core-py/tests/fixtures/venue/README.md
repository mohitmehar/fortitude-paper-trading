# Venue responses for tests

`make test` never calls the network, so the market-data adapter's tests run
against files in this directory through `httpx.MockTransport`.

**None of this is market data.** Every price, size, volume and id is invented.
Only the response *shape* (field names, types, row order, timestamp units)
follows the public APIs, because that is what the adapter has to parse.

- `sample/` is written by `make_sample.py` from a fixed seed.
- `synthetic/` is a small hand-written pack that the `recorded` feed serves by
  default. Its margin and funding values are deliberately different, and
  `services/engine/tests/pg/test_marketdata_pg.py` asserts on them.
