# CamoFox

[CamoFox](https://github.com/jo-inc/camofox-browser) (MIT, Jo Inc.) is a
Firefox-based browser server with fingerprint masking and a REST API for agents.
In this harness it is the **default browser for public archive pages** that
reject plain HTTP clients, and the transport for the scripts in
`connectors/browser/`.

```bash
tools/camofox/setup.sh   # clone pinned v1.13.0, apply patch, npm install, fetch browser
tools/camofox/run.sh     # serve on http://127.0.0.1:9377
```

The upstream tree is not vendored. `setup.sh` clones it into
`tools/camofox/camofox-browser/` (git-ignored) and applies
`geoip-and-camoufox-0.12.patch`:

- `camoufox-js` 0.10.2 → 0.12.0;
- GeoIP is always on, so language, time zone and coordinates follow your real
  exit IP instead of a hard-coded San Francisco profile when no proxy is set.

Profiles, cookies and traces live in `artifacts/camofox/`, separate from your
everyday browser. The server binds to loopback only; keep it that way.

## What it does not do

CamoFox makes a page see a consistent, ordinary browser. It is **not** a
guaranteed Cloudflare bypass: on some sites (reputation of the IP, WAF rules)
you still get an interactive Turnstile check. The harness does not click those
checks for you; the job goes to `needs_input` and a human finishes it in a
visible browser session (see `genealogy browser-open --headed`).

## Typical flow

1. Open a tab through the REST API (or let an agent do it), log in by hand if
   the site needs an account.
2. Run a connector against that tab, e.g.
   `node connectors/browser/download_camofox_case_images.mjs TAB USER OUT all`.
3. Register the downloaded frames: `genealogy archive-scan OUT --queue-ocr`.
