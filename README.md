# Independent DesignCraft MCP adapter

This unpublished `0.1.0.dev0` Python candidate exposes one standalone DesignCraft
service through DCC-MCP Core and the official Python MCP SDK. Each software
adapter is maintained independently. PhotoCraft, FilmCraft, PdfCraft and
VectorCraft keep their existing distributions; this package neither imports
nor depends on `dcc-mcp-craft` or any sibling adapter.

The application engine retains layout, native formats and rendering. The
adapter supplies bounded live tool discovery, reviewed calls, packaged Skills,
readiness, an owned stdio session and explicit file admission. It reuses an
approved shared DCC-MCP Runtime instead of installing an interpreter.

```sh
dcc-mcp-designcraft info
dcc-mcp-designcraft doctor --cli /approved/path/designcraft-cli
dcc-mcp-designcraft serve --cli /approved/path/designcraft-cli --workspace /owned/output --input badge.png=/owned/badge.png
```

`doctor` only locates a CLI. Launcher `installed.json` hints do not establish
provenance or start/update an application. The serve command creates one
headless official session with explicit read/write roots; it never attaches
to a desktop app. Native initialization and live schema discovery must finish
before readiness. Core owns the selected instance and dynamically assigned
MCP port; tool names are under `designcraft_core__`.

The reviewed slice is a single nonfacing page, a staged static RGB/RGBA PNG
of at most512KiB (so its base64 fits the SDK's1MiB argument budget),
native save/fresh reopen, page PNG and ordinary PDF export. Placed PNG bytes
are passed through the official base64 alternative so the project embeds the
original bytes without an old session path. Native input must be a bounded
self-contained DesignCraft ZIP capability2; legacy JSON, IDML, INDD, external
links, fonts, XML/data sources, PDF/EPS/SVG assets and arbitrary `execute`
commands are excluded. `execute` admits only reviewed `file.exportPdf` params.
Official schemas remain live; the execution subset is policy, not a full
copied catalog.

Only POSIX descriptor-relative no-follow/create-new publication is supported.
Windows native mutations fail closed. Workspace files must remain task-owned;
official automation roots are access restrictions, not an OS sandbox against
other processes changing files. Native errors are completed errors; timeout,
EOF or uncertain publication revokes reuse without reconnect/replay.

Unit tests exercise actual Core and SDK against fixture children. Audited
Linux native acceptance separately verifies official release provenance,
save/reopen/export, exact embedded media, independent pixels/PDF and Core
AssetSync handoff. A source audit or unit pass does not prove a native run.
No desktop/GUI, Adobe binary compatibility, ICC/OCIO, arbitrary typography,
PyPI name, public distribution or publication success is claimed.

Adapter code is MIT. The local bounded SDK/file code retains attribution to
earlier audited MIT DCC-MCP work; it is copied for independent maintenance and
does not create an aggregate runtime dependency. Official DesignCraft
release code licenses/NOTICE are qualified separately; fonts, codecs,
trademarks, third-party assets and service terms retain their own conditions.
No vendor executable or font is bundled in the wheel.

## Install and enable the official CLI

`dccmcp` is the standard installation and enablement path for shell-capable
agents. The installer also provides `dcc-mcp-cli` as a compatibility alias.
Review the installer before running it. On Linux or macOS:

```bash
curl -fL https://raw.githubusercontent.com/dcc-mcp/dcc-mcp-cli/main/scripts/install-cli.sh -o install-cli.sh
cat install-cli.sh
sh ./install-cli.sh
```

On Windows PowerShell:

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/dcc-mcp/dcc-mcp-cli/main/scripts/install-cli.ps1 -OutFile .\install-cli.ps1
Get-Content -Raw .\install-cli.ps1
& .\install-cli.ps1
```

Keep the CLI current with `dccmcp update check` and `dccmcp update apply`.
Use the CLI to discover the DesignCraft adapter, review the returned JSON plan,
and then execute an approved installation:

```bash
dccmcp dcc-types
dccmcp list
dccmcp search --query "designcraft native roundtrip" --dcc-type designcraft
dccmcp describe <tool-slug>
dccmcp install --dcc-type designcraft --json
dccmcp install --dcc-type designcraft --execute --json
```

This adapter needs `dcc-mcp-core` 0.22.2 or newer and the approved shared
DCC-MCP Runtime for Python dependencies. The Core project keeps its existing
Python 3.7 compatibility declaration; this bounded DesignCraft candidate itself
uses Python 3.10 or newer because the audited native qualification code needs
that language level. See the
[adapter install runbook](https://dcc-mcp.github.io/dcc-mcp-core/guide/adapter-install-sop)
for verification, upgrade and removal steps.
