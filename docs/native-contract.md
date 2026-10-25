# Fixed DesignCraft native qualification

This is an original interoperability acceptance example, not final promotional
artwork, desktop acceptance, InDesign binary compatibility or an ICC/OCIO proof.
The independent adapter and actual PdfCraft consumer remain separate
packages. No installed user desktop, document, font directory or account is used.

The case pins official DesignCraft **v0.13.0** at
`dcce40fb8731213c1f8e31cdd23444995afc62ce`. The official Linux x86_64 archive is
110947517 bytes, SHA-256
`5314d46bc520cf54835a2d1293351be1fed116228e055393019729f04e0f99c2`;
`SHA256SUMS.txt` has SHA-256
`e206efc0c20427b2a38759926aa99a25d09483da725279684b8ce411fba293a5`.
The single regular CLI member is 89647880 bytes with SHA-256
`cc7cf5867d1dcfb8aab8754284a2c2d6f980364f30bb231d29e5ad3b72edb0b6`.
It was read for hashing only locally. The fetch script checks the tag still
resolves to the audited commit, both archive/sums digests and the extracted
executable digest before any separate native case may execute it.

Root application code is MIT OR Apache-2.0. Exact-release `LICENSE-MIT`,
`LICENSE-APACHE` and `NOTICE` are retained under local audit evidence.
Fonts, assets, trademarks and PDF/other third-party components retain their
separate terms. The Python package does not redistribute the native executable.

## Predeclared work and oracles

1. Reuse the original, previously qualified VectorCraft 320x200 RGB PNG with
   SHA-256 `a3c7da85594ac1b08d0b2b7a94fa882e1c69a18e58d2d59cd8d332441dab2d25`.
   Core `FileAssetSyncStore` must publish revision1, reject a stale expected
   revision without changing the head, and materialize exactly those bytes
   beneath the consumer-owned directory. The public manifest contains no
   process-local absolute paths.
2. Through actual Core HTTP/MCP and the packaged DesignCraft Skill, create one
   320x200 point page, margins0, no facing pages. Place the original image at
   (0,0), width320. The adapter sends the staged bytes through the official
   base64 image API so the native document has no linked disk image.
3. Save `.designcraft`, export page0 PNG at scale1 and export ordinary PDF.
   A fresh Core/native process reopens the saved package, saves a separate
   native copy and exports the same PNG/PDF again.
4. Independent bounded ZIP/JSON inspection requires the native mimetype,
   formatversion2, exact title/page geometry, one graphic frame and one embedded
   PNG with exact producer bytes and no link. Legacy JSON, IDML, EPS, SVG, PDF
   assets, document fonts and external data are outside this profile.
5. Pillow decodes the complete 320x200 frame. The output must be opaque and
   full-frame RGB MAE against the exact source must be at most **2.0**, fixed
   before execution. Both native-session exports must be byte-identical PNGs.
6. Independent pypdf inspection requires one unencrypted, unrotated PDF page
   with MediaBox[0,0,320,200] and exactly one matching source DeviceRGB8 image
   plane. This is a numeric retention check, not color-management equivalence.
7. A separately supplied audited PdfCraft CLI and its existing adapter must
   actually open/info/render/close the exported PDF. Its72dpi preview is checked
   against the same source and MAE ceiling. The input PDF bytes remain unchanged.

Every native attempt and raw Core response enters the report before assertions;
failure, uncertain completion and cleanup errors remain explicit. Native output
publication requires the adapter's POSIX no-follow/create-new profile. Unit
tests, source inspection and hash checks never establish that this native case
ran. Root coordinates the separate Linux CI and retains that result's exact
adapter commit and artifact hashes.
