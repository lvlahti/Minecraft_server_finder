# Modern Windows Desktop

Modern has its own PySide6 interface and release track. The desktop editions share the Finder and Bridge libraries for network operations, SSH verification, on-disk result storage, and update downloads. Classic and Android remain available on their respective release tracks.

## Run and build

Use 64-bit Python 3.13 on Windows.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-modern.txt pyinstaller==6.22.3 pyinstaller-hooks-contrib==2026.10
.\.venv\Scripts\python.exe modern_finder.py
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -m unittest discover -s tests_modern
.\scripts\build-modern.ps1 -Python .\.venv\Scripts\python.exe
.\.venv\Scripts\python.exe scripts\smoke-modern-windows.py
```

The portable executable is in `dist/modern`. The [Modern build workflow](../.github/workflows/modern.yml) tests and packages Modern independently. GitHub Releases uses `modern-v2.*` and `Minecraft-Server-Finder-Modern.exe`. Preview builds can discover newer previews and stable Modern builds. Release downloads are verified using the GitHub asset's SHA-256 metadata before installation.

## Qt source and replacement libraries

This build includes unmodified Qt, PySide6 Essentials, and Shiboken6 6.12.1. License texts, notices, and corresponding upstream source links are in [assets/licenses/qt](../assets/licenses/qt). No changes to Qt or its bindings are required for this project. You can install alternative ABI-compatible wheels in the build environment and run from source or rebuild the executable. To package a folder with individually replaceable Qt libraries, pass `-ReplaceableQt` to the build script. Its Qt libraries are in the distribution's `_internal/PySide6` directory. Use manual replacement with this development build. You may modify the included LGPL libraries and reverse engineer the application to debug your changes.

## Alpha scope

| Workspace | Available in this build | Still needed for Classic parity |
| --- | --- | --- |
| Finder | Paged results, search, filters, sorting, pause and resume, refresh, history, saved scans, Java server list, CSV | Additional Classic details and shortcuts, on-demand Query player lists |
| Operator | Verified SSH, profiles, player roster, moderation, inventory slot moves, bans | Remaining player actions, item graphics and drag-and-drop, richer offline inventory workflows |
| Map and server | Terrain, markers, world selection, zoom and pan, area selection, WorldGuard overlays, health, whitelist membership and world time | Full map tools, server profile editing, rules, dimension management, remaining settings |
| Plugins | PlayerStatus overview and metrics, WorldGuard, WorldEdit, mobs, plugin detection | Plugin-specific administration for AuthMe, EssentialsX, LuckPerms and TimeLimit, and the remaining PlayerStatus workflows |
| Monitoring | Up/down polling and saved endpoint history | Full history and chart views |
| Desktop | Tabs, docks, command palette, themes, preferences, diagnostics and updater | Broader accessibility, usability and Windows version acceptance testing |

For server administration, use Bridge 1.19.0 on the tested Paper 26.3 line. Plugin-specific actions require the corresponding plugin, Bridge capabilities and authorization. The PySide6 workflow tests run without a real server and use an isolated Java Status Ping fixture for scan and refresh. The packaged smoke test verifies native x64 startup and clean shutdown on Windows.
