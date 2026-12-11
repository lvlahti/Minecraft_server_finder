# Changelog

## Classic 1.26.0 (unreleased)

- Finalizes the Windows 98-style Classic edition from the 1.25 preview line.
- Includes the cached live map, region and cartography tools, WorldGuard, WorldEdit, mob controls, and all earlier operator integrations.
- Includes Android 1.21.0, Bridge 1.19.0 for Paper/Purpur 26.3, TimeLimit 1.4.1, and PlayerStatus 0.1.0-finder.4 in the milestone candidate.
- Classic and Android support independent update tracks. The planned unprefixed migration release will offer matching binaries to older installations.

## v1.25.0-preview.1

- Windows Map shows online player skin heads, supports Space-drag, and can draw or edit WorldGuard selections.
- **Plugins → WorldGuard** adds player memberships, region geometry, owners and members, parent and priority, single or bulk flag changes, and a map overlay.
- **Plugins → WorldEdit** adds selection previews, common block operations, a server clipboard, schematics, undo/redo, and editable panel limits.
- **Server → Mobs** uses larger checkbox images and keeps the whole Enabled cell clickable.

## v1.24.0-preview.1

- Windows Operator Panel adds **Server → Mobs**, with Minecraft spawn categories, a searchable catalog, per-world archival and restoration, and live and archived counts.
- View species defaults and edit or reset base attributes such as scale, health, and movement speed. Settings persist across restarts and apply to loaded and future mobs in the selected world.
- Manage natural mob spawning, mob drops, and mob griefing per world. The Mobs tab requires Bridge 1.18.0.

## v1.23.0-preview.1

- Windows Map actions add multi-player teleport with a surface preview and optional height, EssentialsX warp and jail creation and deletion, and searchable local markers with custom colors.
- Follow online players across worlds, select a rectangular block area and copy its corners, or toggle and filter PlayerStatus events from the last 24 hours.
- Map actions require Bridge 1.17.0. The event layer requires PlayerStatus 0.1.0-finder.4.

## v1.22.0-preview.4

- Windows map terrain is cached locally as reusable world-coordinate tiles with multiple zoom levels.
- Import a PNG world map export as a coordinate-aligned layer below live markers.

## v1.22.0-preview.3

- Map panning moves the canvas immediately. Terrain frames are compressed and unchanged images are skipped.
- Bridge 1.16.0 reads saved terrain in bounded batches independently of the app's refresh and preserves chunk surfaces in a server-side cache.

## v1.22.0-preview.2

- Map zoom scales the terrain smoothly and preserves the view during loading. Close zoom shows individual blocks.
- Bridge 1.15.0 progressively renders previously generated terrain even when those chunks are unloaded.

## v1.22.0-preview.1

- Windows Operator Panel gained a live, zoomable world map with player, spawn, warp, and jail markers.
- PlayerStatus history can open recorded event coordinates directly on the map.
- Bridge 1.14.0 supplies terrain from loaded chunks. This release ships the Windows app and Bridge.

## v1.21.0-preview.1

- Windows PlayerStatus now opens **Delete History** separately from comparisons. Delete all event types for selected profiles or one recorded event type for selected profiles or all players.
- Compare Players supports adding all metrics in a category and deleting an individual column from its heading's context menu.
- **Server → Rules** configures timed PvP jail and permanent jail at a kill threshold through EssentialsX. Settings and counts persist on the server.
- Fresh Bridge installations enable all feature switches. Existing configuration values are respected. This release adds Windows and server updates.

## v1.20.0-preview.1

- Browse offline PlayerStatus profiles and load their saved statistics by UUID.
- Compare online and offline players using paginated, configurable stat columns and a shared date filter.
- Delete selected players' audit logs, run an immediate age-based cleanup, or independently set the automatic cleanup interval and retention in days. Bulk deletion requires two confirmations.
- The new PlayerStatus tools use Bridge 1.12.0 and PlayerStatus 0.1.0-finder.2.

## v1.18.0-preview.1

- Updated the Android Operator Panel with the classic layout, adaptive phone/tablet views, server profiles, TimeLimit and plugin controls, and verified APK updates.

- TimeLimit date exceptions accept Gregorian or Solar Hijri dates, including Persian digits, and display both dates.
- Player Balance lists **All**, **Online**, **Offline**, and individual players. TimeLimit 1.4.0 adds per-player unlimited playtime, username exemptions and an unlimited-for-everyone switch.

## v1.17.0-preview.1

- Replaced the TimeLimit YAML editor with forms for quota, refill, weekdays, multiple time ranges, date exceptions, and messages. Requires TimeLimit 1.3.0.
- Added the Minecraft server-list profile to the Operator Panel header. Edit the styled description and 64 × 64 PNG icon with Bridge 1.10.0.
- Added two confirmations for bulk quota and attribute resets, clearing a full inventory, and restoring scan settings.

## v1.16.0-preview.1

- Added **Plugins → TimeLimit** for editing the quota and refill policy, weekly calendar and date overrides, and player messages. The tab also reads and adjusts individual player balances.
- Added live **Time Left** to the online roster and the latest stored balance to the offline roster. Requires TimeLimit 1.2.0 and Bridge 1.9.0.

## v1.15.0-preview.1

- Added **Automatic Update** to the Windows app. The updater finds newer Windows releases on GitHub, verifies the EXE with SHA-256, and replaces and restarts the portable app after confirmation.

## v1.14.0-preview.1

- Added visual formatting to moderation reasons. Select text and choose a color swatch or style directly in the editor.
- Added clock-based **Custom…** world time and revision-checked **Clear Inventory** for live inventories.
- Added EssentialsX jail release settings, online inmate management, and LuckPerms jail permission shortcuts. AuthMe settings include login and registration timeouts supported by the installed version.
- Added click-to-edit primary roles and a LuckPerms panel for groups, player permissions, tracks, and context settings.
- Improved Windows SSH credential reuse when typing a saved connection and after successful SSH with a rejected operator password.

## v1.13.0-preview.2

- Added Minecraft colors and styles to desktop Kick and Ban reasons, with formatting menus and a preview. This includes player, group, and AuthMe account bans.
- Moved Warps, Jails, and Entities to **Plugins → EssentialsX**.
- Bridge 1.6.0 can delete selected warps and jails using EssentialsX's own commands.

## v1.13.0-preview.1

- Added an **Archived** view and reversible removal of offline profiles by UUID. Online and offline rosters show AuthMe last login, LuckPerms primary group, and Minecraft playtime when available.
- The Windows SSH form uses DPAPI to remember only the SSH credential and requests the operator password for each connection. Existing saved credentials are migrated to the new format.
- Added permanent and timed native bans, remaining ban duration, and a timed Burn action.
- Added EssentialsX Warps, Jails, and Homes, and controls for world spawn, EssentialsSpawn, the default game mode, and loaded entity snapshots by world and type.
- Added the **Plugins** tab with AuthMe registration limits and account management, plus EssentialsX jail and teleport settings.
- Bridge 1.5.0 enables all six operator permissions in its default configuration.

## v1.12.0

- Bundled the verified Windows `1.11.0-preview.2`, Android `1.12.0-preview.1`, and Bridge `1.4.0` builds in one release.
- Added a download table for Windows, Android, Paper and Purpur 26.3, and Paper and Spigot 1.21.11.

## v1.12.0-android-preview.1

- Added an Android 7.0+ preview for ARM64 and x86-64, with a touch interface for Finder and Operator Panel.
- Reused the Java and Bedrock status scanner, result library, saved scans, CSV exports, player lists, monitoring and SSH Bridge client.
- Added Android document picker support for Java multiplayer lists and Minecraft client artwork, and Android Keystore support for remembered operator credentials.

## v1.11.0-preview.2

- Changed Teleport to handle its dialog and response without a nested Tk event loop and close the dialog on disconnect.
- Added local crash and callback stack traces for the windowed app.
- Added the displayed panel version, an AuthMe setup action, and a Bridge version message for Whitelist.

## v1.11.0-preview.1

- Combined the SSH and operator login into one connection form with saved servers and an Advanced section.
- Added optional Windows-protected remembered credentials and in-app verification for changed SSH host keys.
- Added Bridge 1.4.0 and a **Whitelist** section for enabling the native whitelist and adding or removing players.

## v1.10.0-preview.1

- The SSH form collapses after connection. Operator Panel now has **Players** and **Server** tabs.
- **Players** contains live online players, searchable offline profiles, and bans. Added offline profile bans and read-only saved inventories through compatible OpenInv installations.
- Dropping a stack onto **Trash** in a live inventory deletes it. Bridge checks that the inventory revision still matches.
- Right-click **Players** for group moderation, game modes, teleport, heal, kill, freeze, and attributes across online players.
- Bridge 1.3.0 supports optional AuthMeReloaded account status, password changes, unregister, and logout for individual profiles. Enable `authme-admin` on the server.

## v1.9.0-preview.1

- Bridge 1.2.0 uses an operator-chosen password over SSH. The bridge saves a salted verifier during setup. Inventory, moderation, player management, and server settings are enabled by default.
- Added Server Settings for PvP, weather, difficulty, time, keep inventory, tick rate, and tick freeze. Added one-click moderation and player actions, including kill and movement freeze.
- Added editing and resetting the base values of supported player attributes. Finder shows effective values after modifiers.
- Added automatic artwork detection from Fabric and other matching local Minecraft client archives, with an explicit JAR picker.

## v1.8.0-preview.1

- Choose Minecraft Server Finder or Operator Panel at startup. Operator Panel connects over SSH and keeps player, ban, and open inventory views updated.
- Added confirmed kick, ban, and unban actions and a live slot editor with drag-and-drop swaps. Bridge 1.1.0 enables each write permission through its server configuration.
- Added Game Mode, teleport to players or coordinates, and Heal & Feed in the player context menu.
- Item icons can come from a Minecraft client render export or local client textures. Added Windows copy, paste, and cut shortcuts for Persian keyboard layouts.

## v1.7.0-preview.2

- Added a preview of Operator Panel and its companion Java server plugin. A server operator can pair the panel with a server to view the online roster, UUIDs, player portraits, ping, and optionally read a selected player's inventory.
- The bridge reports the versions of enabled OpenInv and AuthMe plugins.
- Added a dedicated bridge build for Paper 26.3 on Java 25.
- Added **Connect via SSH** in Operator Panel for remote bridges. A selected result fills in the SSH host and Finder opens the encrypted connection on request.

## v1.6.0

- Added live search and filters across full scans, favorites, tags, notes, and indicators for servers saved in Java.
- Added `.mcscan` files, per-result last check times, and selected-server refresh and actions in the context menu.
- Added optional monitoring notifications for missed checks, recovery, and available player slots.
- Removed Auth Mode and Uptime from the app. Monitoring retains status, charts, and downtime history.

## v1.5.0

- **Auth Mode** reports the setting from operator-provided configuration for a selected server. Uncertain cases show **Unknown**.
- **Online Players** shows names and available UUIDs published in the Java status sample. Search, copy, refresh, and an operator-enabled Java Query are available for the selected server.
- **Uptime** and **Server Monitoring** show persisted observations, response time and player history, and downtime events for opted-in servers.

## v1.4.0

- Added a **Saved Servers** popup for sorting, editing, and removing saved Java multiplayer entries.
- **Add Servers** saves Java addresses directly to the selected game folder. Refresh the game's Multiplayer screen to load the changes.
- Removed Microsoft sign-in, Account Manager, and Whitelist checks, including the Whitelist column in the results and CSV.

## v1.3.0

- **Refresh Servers** updates the discovered endpoints in place and marks servers that do not reply.
- The **Icon** column uses the same width as the server row height.
- **Add to Minecraft** imports multiple selected Java servers and opens Minecraft Launcher, TLauncher, or a chosen launcher. Bedrock opens the official add-server link for each selected server in turn.
- A configured build opens Microsoft sign-in in the browser from a single button. The publisher supplies the Mojang-approved app ID. Live sign-in for the public build is pending that approval.

## v1.2.0

- Added optional browser sign-in through Microsoft with a configurable Mojang-approved Client ID, Java profile and entitlement, active skin, session refresh, and Windows DPAPI cache storage.
- Added a cancellable, user-confirmed Whitelist check for one Java server using its official management interface. The table and CSV include the result, and the detail panel shows the reason.
- Added server icons, a 64×64 preview, inline NetherNet icon support, pixel fallback, and an image cache.
- Windows 11 x64 tests cover the packaged scanner and local TCP, UDP, HTTP, and WebSocket fixtures. Live Microsoft and Minecraft sign-in depends on approval for the app's Client ID.
