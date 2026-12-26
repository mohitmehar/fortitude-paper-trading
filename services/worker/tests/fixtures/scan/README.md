# Scanner fixtures

These files are **hand-written** to the response shapes the venues document for their
public market-data endpoints. They are not recordings of live responses: the build
environment had no network and CI never calls it. Numbers are made up.

Before trusting the scanner on live data, replace them with real recorded responses
(one `curl` per file) and re-run the tests; a shape mismatch shows up as a
`ScanParseError` in the report, not as a wrong number.

`ideas_feed.json` is a made-up listing on a `.test` domain, including a listing whose
description is code and one carrying a `code` field the parser must ignore.
