# 0016. Headlines come from GDELT's 15-minute files, not its search service

Date: 2026-12-26

## Status

Accepted.

## Context

GDELT's search service (the DOC API)
answered most requests with HTTP 429. GDELT also publishes every article it saw as one zipped file each
15 minutes, in a public Google Cloud Storage bucket. On 26 Dec 2026, 145 of 145 files asked
for came back.

## Decision

- `news_fetch` reads `lastupdate.txt`, then each 15-minute file it has not read, newest
  first. What was read is kept in memory; a restart re-reads from 30 minutes before the
  last good cycle, and never more than 12 hours.
- Files are unzipped a line at a time, off the event loop, with limits on the zipped and
  unzipped size.
- `research/instruments.py` decides whose headline it is from the title. The files carry
  every subject, so gold, silver and Apple headlines must also carry a market word and
  none of a list of others (medals, thefts, mining companies, phone tips).
- The fetcher may reach `storage.googleapis.com` for GDELT's own folder only, because
  that host serves anyone's files.
- An instrument is called up to date only when the newest file was read and is under 45
  minutes old. A stalled source shows "not available", never "no new headlines".
- Screening, storage, the 48-hour window and the 20-headline limit are unchanged.
- The search service code is removed, and with it `GDELT_DOC_API_URL`, which nothing read.

## Consequences

- About 350 MB is downloaded a day. Each file took about 0.1 s to read on a development
  machine.
- The time shown is still when GDELT saw the article. Publishers' own times are used only
  to drop old pages, because many write local time as if it were UTC.
- The word lists will let some noise through and miss some real headlines. They were tuned
  on three days of files.
- GDELT's terms still need the credit and link that the news screen carries.
