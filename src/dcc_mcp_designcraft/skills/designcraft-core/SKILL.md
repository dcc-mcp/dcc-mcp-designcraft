---
name: designcraft-core
description: Discover reviewed official DesignCraft MCP tools and create, save, freshly reopen and export a bounded self-contained layout through its headless engine.
compatibility: Python 3.10+; official MCP SDK; approved shared DCC-MCP Runtime
metadata:
  dcc-mcp:
    dcc: designcraft
    layer: application
    version: "0.1.0"
    requires_in_process: true
    tools: tools.yaml
    tags: [pipeline]
---

Load this Skill on the selected standalone DesignCraft service. Use native_tools
and native_describe to read the installed official schemas and reviewed subset.
native_call runs a single admitted call through one owned SDK session; never
replay an edit after a timeout/EOF or an uncertain artifact result.

The reviewed workflow uses one nonfacing page in points, explicitly staged
static RGB/RGBA PNG, native ZIP capability2 save/fresh reopen, page-zero PNG
and PDF export. Paths are logical basenames. The adapter uses the official
base64 image alternative to embed exact staged pixels without a linked path.
It validates native ZIPs and embedded PNGs before opening. Only reviewed
file.exportPdf parameters are allowed through execute; it is not a generic
command, script, desktop, IDML/INDD, font or profile import interface.

Start with native_describe. Configure source paths with the operator-owned
--input mapping before starting the service; do not send absolute paths to
agent-facing tools. Saves/exports create new artifacts without overwrite.
Fresh reopen means a new Core/native session with a staged saved project.
Use Core FileAssetSyncStore in operator workflows for cross-tool manifests;
consumer import and color/unit choices remain explicit product operations.

The CLI is headless with explicit automation read/write roots. It never
attaches to a GUI. Native mutations require POSIX no-follow/create-new support
and fail closed on Windows. Automation roots are not an OS security sandbox.
Unit evidence does not qualify an official runtime, typography, Adobe binary
formats, all product functions, ICC/OCIO or desktop interaction.
