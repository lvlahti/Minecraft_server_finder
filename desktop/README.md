# Minecraft Finder native Windows preview

Build from this directory with stable Rust for Windows and a compatible linker.

```powershell
cargo test --locked
cargo build --release --locked
.\target\release\minecraft-finder.exe --self-test
```

The executable embeds the Minecraft theme font and dirt texture. It runs independently of the legacy client and its DLL. The smoke test uses synthetic data and closes automatically.

This preview reads saved Windows profiles without modifying them. Verify unknown SSH keys independently before trusting them for the session. The operator password is session-only. No live server is needed for tests. Manual connections are not persisted.

Implemented paths include password and private-key SSH, online/offline lists, bans, inventory viewing, basic player actions, world and startup settings, cached map tiles, health and plugin configuration. Writes require confirmation and are real on a connected server.

Keep the existing release installed for discovery, saved-profile management, SSH agent, advanced moderation and inventory editing, custom item studio, map editing, specialist plugin panels and updates. Do not replace the public release until these workflows and live compatibility are verified.
