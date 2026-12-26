# Third-party notices

Every file in this repository that was copied or ported from another project is listed
here, and carries this header as its first line:

```python
# Ported from <owner/repo>@<commit sha> (<licence>). Modified.
```

`scripts/check_licences.py` fails CI if a `# Ported from` header has no entry below, or
if an entry names a licence outside the allow-list. 

## Entry format

Each port gets one section, in this shape:

```markdown
## <owner/repo> — <licence>

- **Upstream:** https://github.com/<owner>/<repo>
- **Commit:** <full sha> (<tag or version>, retrieved <date>)
- **Files here:** <path>, <path>
- **Files upstream:** <path>, <path>
- **What changed:** <one or two sentences>
- **Licence text:** <verbatim upstream LICENSE, and NOTICE where the licence requires it>
```

## Ports

None.

## Dependencies whose licence asks for attribution

Not ports: these are unmodified dependencies, installed from the registry. They are listed
because their licence asks for a notice, or because rule 10 asks that a judgement about a
licence be written down rather than remembered.

## tradingview/lightweight-charts — Apache-2.0

- **Upstream:** https://github.com/tradingview/lightweight-charts
- **Version:** `lightweight-charts@5.2.1`, pinned exactly in `apps/web/package.json`
  (retrieved 7 Nov 2026)
- **Licence:** Apache License 2.0, as declared in the package's `package.json` and in the
  `LICENSE` file shipped inside it. There is no `NOTICE` file in the distribution, so there
  is nothing further to reproduce under section 4(d).
- **Used by:** `apps/web/lib/chart/lightweight-engine.ts`, the one file in the repo that
  imports it. Everything above it goes through the `ChartEngine` interface in
  `apps/web/lib/chart/engine.ts`, so KLineChart (also Apache-2.0) could replace it.
- **Attribution:** the library's own on-chart mark is left on (`attributionLogo: true`), and
  every chart page carries a line naming it. Spec 04 requires both.
- **Not modified.** No file from it is copied into this repository.

### A drawing plugin was considered and not added

`deepentropy/lightweight-charts-drawing` (`lightweight-charts-drawing@0.6.3`) is **MIT**, and
spec 04 and the PRD both name it. Its licence therefore passes rule 10. It was **not** added,
because spec 04 adopts a plugin only after a two-hour spike proving it draws lines and zones,
supports order lines and works on touch — and that spike cannot be run in this environment,
which has no device to test touch dragging on. Shipping a dependency whose behaviour has not
been checked is the thing the spike exists to prevent.

The order lines are drawn on our own overlay instead
(`apps/web/components/chart/fort-chart.tsx`), which spec 04's chart-stack section expects in
any case: "order lines ... with dragging added by us". If the spike is run later and passes,
the plugin replaces the drawing tools only; the order lines stay ours.
