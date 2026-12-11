# Release policy

Each edition has its own automatic update track. The All Editions release uses `bundle-v*` and collects builds for manual download.

| Product | Tags | Update artifact |
| --- | --- | --- |
| Classic Desktop | `classic-v1.*` | `Minecraft-Server-Finder-Classic.exe` |
| Minecraft Theme Desktop | `minecraft-theme-v1.*` | `Minecraft-Server-Finder-Minecraft-Theme.exe` |
| Modern Desktop | `modern-v2.*` | `Minecraft-Server-Finder-Modern.exe` |
| Android | `android-v*` | `Minecraft-Server-Finder-Android.apk` |
| Bridge | `bridge-v*` | `Minecraft-Finder-Bridge-Paper-26.3.jar` for the currently supported server line |

Build releases from verified source commits. Check every release artifact against its SHA-256 and preserve the updater's HTTPS, size, product, channel, and file validation. Android APKs require the project's existing release signing identity and an increasing version code. Windows Authenticode signing is optional. Disclose unsigned Windows executables and possible SmartScreen warnings in release notes.

Use `v1.26.0` as the one-time migration release for old updaters. Its legacy EXE and APK match the initial dedicated releases. Do not publish Modern under an unprefixed tag or the legacy executable name.

Mark incomplete Modern builds with their actual prerelease stage. Retain the Classic release and its tagged source when publishing new editions.
