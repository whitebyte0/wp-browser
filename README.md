# wp-browser — WordPress plugin research dashboard

Triage the top WordPress plugins by static-analysis signal, track what you've
reviewed, and spin up an isolated WordPress instance for any plugin — from one
page.

```bash
pip install -r requirements.txt
python app.py            # http://localhost:5000
```

`python check_setup.py` verifies the install and reports what's missing.

---

## What it does

**Corpus tab** — every plugin above an install threshold, with:

| Column | Meaning |
|---|---|
| ✓ | Your "reviewed" mark. Persists; tinted rows are done. |
| Plugin | Name and slug |
| Installs | Active installs from the wordpress.org API |
| Findings | Normalised Psalm + Semgrep hits — `SQLi 247`, `RCE 84` … |
| VDP | Whether the vendor runs a disclosure programme (from Patchstack) |

Click any row for a drawer with the full findings, grouped by category, each
Psalm hit showing its **source → sink taint trace** with file and line.

Sort by any column. `Findings` sorts by worst category first, which is the
triage order the wp-labs pipeline is designed around.

**Lab tab** — per-plugin isolated WordPress + MariaDB via Docker. Spawn, get a
port and credentials (including the subscriber Application Password for
privilege-boundary testing), stop to destroy the volumes and reset to clean.

---

## Data sources

| Source | Used for | Populated by |
|---|---|---|
| `plugins_data.json` | catalog | **Fetch latest** button, or `wordpress_plugin_scraper.py` |
| `~/Documents/wp-labs/reports/{psalm,semgrep}/` | findings | the wp-labs analysis pipeline; **Reindex findings** builds the index |
| patchstack.com | VDP status | **Check VDP** button (3s between requests) |
| `~/Documents/wp-labs/plugins/` | lab spawn source | extracted plugin directories |
| `~/Documents/wp-labs/zips/` | downloads | the Download button |

Everything is cached in `research.db`. Your review state — tested marks, VDP
results, the findings index — survives restarts.

### Findings normalisation

Psalm reports sink types (`TaintedSql`), Semgrep reports CWEs (`CWE-89`). Both
map onto one vocabulary so the UI has a single chip set:

`rce · sqli · lfi · deserial · file-write · ssrf · xss · redirect · nonce · auth`

Two things the indexer corrects along the way:

- **Psalm config noise** — `UnusedIssueHandlerSuppression` rows sit in the same
  array as real results; only entries with a taint trace are kept.
- **Mis-filed reports** — some reports in the corpus are whole-corpus scans
  saved under a single plugin's filename (one holds 11.5k results spanning 602
  plugin directories). Findings are attributed by the path they came from, not
  by the report's filename, and deduplicated by fingerprint.

---

## Layout

```
app.py                    catalog + VDP endpoints, app wiring
findings.py               report parsing, normalisation, findings index
lab.py                    docker lab: JSON API + standalone CLI
wordpress_plugin_scraper.py

templates/index.html      shell: import map + #app, nothing else
static/
  css/tokens.css          every colour/space/type value, light + dark
  css/app.css             layout and components, tokens only
  vendor/                 Vue 3 ESM (vendored — works offline)
  js/
    main.js               mount
    api.js                the only module that calls fetch()
    format.js             display helpers
    composables/          usePlugins, useVdpCheck, useFindings, useLab,
                          useToast, useTheme
    components/           AppShell, PluginTable, PluginDrawer, FilterBar,
                          StatCards, FindingsCell, VdpCell, LabPanel, ui/
```

**No build step.** Components are plain ES modules resolved through an import
map; `python app.py` is the whole toolchain.

Theme follows the OS and can be overridden from the header; the choice persists
and is applied before first paint.

---

## API

```
GET  /api/plugins?min_installs&search&tested_only&vdp_filter&findings_filter
GET  /api/stats
POST /api/plugins/update                  re-run the scraper
POST /api/plugins/<slug>/test             mark reviewed
POST /api/plugins/<slug>/download         fetch zip into wp-labs/zips
GET  /api/plugins/<slug>/findings         full detail incl. taint traces

POST /api/plugins/check-vdp               {recheck_all: bool}
GET  /api/plugins/check-vdp-status

GET  /api/findings/summary
POST /api/findings/reindex
GET  /api/findings/reindex-status
GET  /api/findings/reports-available

GET  /lab/api/list | /lab/api/corpus
POST /lab/api/spawn | /lab/api/stop
```

Filtering happens server-side only; the client sorts.

## Lab CLI

The lab also works without the dashboard:

```bash
python lab.py list
python lab.py spawn contact-form-7 [--rw]
python lab.py wp contact-form-7 plugin list
python lab.py stop contact-form-7
```

Corpus location override: `WP_LAB_PLUGINS`. Reports override: `WP_LAB_REPORTS`.

## Exporting

```bash
python export_data.py --tested-only -o reviewed.csv
python export_data.py --min-installs 1000000
```
