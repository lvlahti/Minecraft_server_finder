# Minecraft Server Finder

Find Minecraft servers and manage authorized servers from a desktop app. The default branch contains the Minecraft-themed edition. Results show the server address, edition, version, player count, response time, and message of the day.

## Download and run

Download each edition from the [All Editions release](https://github.com/lvlahti/Minecraft_server_finder/releases/latest). The source branches are listed below.

| Edition | Source branch |
| --- | --- |
| Minecraft Theme | [main](https://github.com/lvlahti/Minecraft_server_finder/tree/main) |
| Classic (Windows 98) | [windows98-theme](https://github.com/lvlahti/Minecraft_server_finder/tree/windows98-theme) |
| Modern (Qt preview) | [modern](https://github.com/lvlahti/Minecraft_server_finder/tree/modern) |
| Android | [apk](https://github.com/lvlahti/Minecraft_server_finder/tree/apk) |

Open the portable Windows executable or install the signed Android APK. Choose **Minecraft Server Finder** or **Operator Panel** at startup. For Operator Panel, install the matching Bridge JAR on the Minecraft server and connect over SSH.

The All Editions release includes Finder Bridge, release notes, a compatibility manifest, and SHA-256 sums. Optional integrations are available in the consolidated plugin collection. The Windows executables are unsigned and may trigger SmartScreen warnings. [TimeLimit, PlayerStatus and CustomItems](https://github.com/lvlahti/lvl-minecraftplugin/releases/latest) · [Release policy](docs/release-policy.md)

### Update the Windows app

Open **Automatic Update** from the startup window or Operator Panel, or choose **Help → Automatic Update** in the finder. When an update is available, save any scan you want to keep and click **Update and Restart**. The app checks the download against GitHub's SHA-256, replaces the portable EXE in its current folder, and opens again. Saved settings and profiles live in the app data folder.

Minecraft Theme uses `minecraft-theme-vX.Y.Z`. Classic, Modern, and Android use their own update tags. The unprefixed compatibility release is for older Classic and Android updaters. If Windows blocks writes to the EXE, download the matching edition from the All Editions release. Install a matching Bridge on the server separately. [Legacy updater migration](https://github.com/lvlahti/Minecraft_server_finder/releases/tag/v1.26.0)

On Android, Java multiplayer lists and client art archives open through the document picker. [Android source and build instructions](https://github.com/lvlahti/Minecraft_server_finder/blob/apk/android/README.md)

1. Enter the first and last IPs of a network you manage or have permission to check. You can also enter an IPv4 CIDR such as `192.168.0.0/22` in **Start IP or CIDR**. The end field is disabled in CIDR mode and the full block is checked. Use the same IP twice to check one host.
2. Select Java Edition, Bedrock Edition, or both. The default ports are `25565` for Java and `19132` for Bedrock. Enable **Custom port** to use one port for all selected editions.
3. Choose **Start**. **Live** displays new results as they arrive. **Pause** lets current checks finish and holds the remaining IPs until you resume. **Stop** cancels the remaining checks and keeps all results collected so far.
4. Use **Prev** and **Next** to browse results. Clicking a column sorts the results collected at that moment. Choose **Live** to return to new results. Select a row to read its message or double-click it to copy its address. **Export CSV** saves every result collected when you confirm the export.

After a scan, choose **Refresh Servers** to update the saved servers' status using their original edition and port. It uses the timeout and worker settings from the scan. **No reply** means the server did not answer the refresh. The app keeps the last known details and leaves the ping field empty in subsequent CSV exports.

There is no fixed address cap inside a single private, loopback, or link-local network. Public IPv4 ranges accept up to 1,024 addresses per scan. **Parallel IPs** accepts 1–128 and controls how many addresses are checked at once. **Timeout (ms)** accepts 1–120,000 per status attempt. A scan can run until it completes or you stop it. The ping column measures the time to receive the status response, including connection setup where applicable.

The scanner takes addresses as workers become available. All found servers are kept in a temporary database on disk for the current scan. The window reads them one page at a time, and CSV export runs in the background. Large result sets use space on the drive containing the Windows temporary folder.

**RAM** shows the current Windows working set for the application. **Traffic** shows the total bytes sent and received by the scan sockets, including HTTP data and TLS records where used. TCP/IP headers and network retransmissions are outside this counter. The scan log reports sent and received totals separately when the scan ends.

Java checks use the server-list status protocol over TCP. Bedrock checks use NetherNet server information over HTTP or HTTPS and RakNet status pings over UDP. HTTPS requires a trusted certificate valid for the scanned IP. A server must answer a status request to appear in the results. [Java status protocol reference](https://github.com/PrismarineJS/node-minecraft-protocol/blob/master/docs/API.md#mcpingoptions-callback) · [Mojang NetherNet guide](https://mojang.github.io/bedrock-protocol-docs/guides/nether-net-onboarding-guide/) · [RakNet status reference implementation](https://github.com/PrismarineJS/bedrock-protocol/blob/master/src/rak.js)

The **Icon** column shows a 32×32 thumbnail, and selecting a row shows the 64×64 icon in the details panel. Java icons come from the status response. NetherNet icons are available when a server supplies a 64×64 PNG as an inline `favicon` or `icon` value. Other Bedrock responses and missing or invalid images show a pixel icon. The results database and image cache reuse the received data throughout the current scan.

## Find and save results

Use **Search** to find addresses, messages, versions, or your tags and notes across the entire scan. **Filters** adds edition, version, maximum ping, minimum players, free slots, tags, and favorites. Filters apply as results arrive. **Clear** restores the full list.

**File → Save Scan** writes all results to a `.mcscan` file with their last check times, icons, and published player lists. **File → Open Scan** restores the results and their settings, ready for a manual refresh.

Right-click a row to refresh that server, copy its address, view players, add it to Minecraft, or open monitoring. Select several visible rows and use **Scan → Refresh Selected** or **F5** to check them together. **Edit Tags and Note** and **Add to Favorites** keep your annotations in the local Finder library. **In Java** marks addresses found in the selected Java game folder's multiplayer list.

## Online Players

Click the **Players** count or choose **Tools → Online Players** for the selected result. The app saves the names and optional UUIDs that Java publishes with its ordinary status reply. **Refresh** requests a new status reply. **Query** requests the player list once from the selected Java server's operator-enabled UDP port. Query supplies names when available. [Java status and player sample](https://github.com/PrismarineJS/node-minecraft-protocol/blob/master/docs/API.md#mcpingoptions-callback)

The window shows how many names were returned and how many players the server reported online. A status sample may be partial, and ordinary Bedrock status reports a count. **Player list unavailable** indicates the response did not contain usable names. Use **Search** to filter by name or UUID and **Copy** to copy the selection or the filtered list. The list is saved with the current scan result. [Bedrock NetherNet status](https://mojang.github.io/bedrock-protocol-docs/guides/nether-net-onboarding-guide/)

## Server monitoring

Right-click a result and choose **Monitoring**, or choose **Monitoring** on a saved Java server. **Start Monitoring** saves that exact endpoint and checks status while Finder is open. The default interval is 60 seconds and can be set to 5 seconds or longer. **Stop Monitoring** stops future checks for the selected endpoint. Use **Tools → Monitoring** to reopen saved monitors and resume checks after restarting Finder.

The summary shows online or offline observations, first and last replies, last check, average response time, and peak reported players. **Offline** means a scheduled check received no valid status reply. **Unknown** covers stopped monitoring and periods without a recent check.

Enable the desired **Notifications** before starting each monitor. Finder shows a temporary desktop notification after two consecutive missed replies, when a confirmed outage recovers, or when a previously full server reports a free slot. Preferences are saved per server, and notifications also appear in the session log.

The **Ping & Players** and **Downtime History** tabs offer newer and older pages. A chart breaks the line across missing observations. A downtime entry has a recovery time only when a subsequent online check was observed in the same continuous run. History is kept in `%LOCALAPPDATA%\Minecraft Server Finder\monitoring.sqlite3`.

## Add results to Minecraft

Hold **Ctrl** or **Shift** to select servers on the current results page, then choose **Add to Minecraft**.

- **Java Edition** writes the selected addresses to the chosen installation's multiplayer list when you select **Add Servers**. The default game folder is `%APPDATA%\.minecraft`. Use **Browse** for another Minecraft Launcher profile or a custom TLauncher game folder. If Java is already open, refresh its **Multiplayer** screen to read the updated list before editing the list in the game. [TLauncher game folder settings](https://tlauncher.org/en/settings.html)
- **Bedrock Edition** opens Minecraft for Windows with its Add External Server request. Complete each request in the game before adding the next server from Finder. [Microsoft Bedrock deep links](https://learn.microsoft.com/en-us/minecraft/creator/reference/content/deep-links?view=minecraft-bedrock-stable#addexternalserver)

## Saved Java servers

Choose **Saved Servers** in the toolbar or **Tools** menu. The popup reads the Java multiplayer list from the displayed game folder. Click a column heading to sort by name, address, port, or resource-pack setting. Click it again to reverse the order.

Select one row, edit its name or address, and choose **Save Edit**. Use the address field for a custom port, such as `example.com:25570` or `[::1]:25570`. Select several rows with **Ctrl** or **Shift**, then choose **Remove Selected** and confirm. **Reload** rereads the saved list if it changes outside Finder. Finder saves the previous list in `servers.dat.finder-backup` beside the list before each change.

The **History** tab stores the last 20 scan ranges, settings, and summaries on this computer. Select a scan and choose **Use settings** to load its configuration. CSV is the way to save the full server list. The history database is at `%LOCALAPPDATA%\Minecraft Server Finder\history.sqlite3`.

## Operator Panel

Open **Operator Panel** at startup or under **Tools** in Finder. The panel connects through SSH to a server that runs **Minecraft Finder Bridge**. The player list refreshes automatically and shows online players, UUIDs, ping, and available portraits. Enabled integrations appear under **Detected plugins**.

For **Paper or Purpur 26.3**, build the bridge with JDK 25 and Maven 3.9 from the repository root. Use the resulting `operator-bridge/target/Minecraft-Finder-Bridge-Paper-26.3.jar` with your Java 25 server.

```powershell
mvn -f operator-bridge/pom.xml clean package
```

The Bridge targets Paper/Purpur 26.3 with Java 25. The output is `operator-bridge/target/Minecraft-Finder-Bridge-Paper-26.3.jar`.

Use `/finderbridge help` for Bridge commands and `/finderbridge check-update` to check for a new Bridge JAR on GitHub. The manual check requires `finderbridge.update`, granted to operators by default. The Bridge checks at startup unless `check-updates: false` is set in its `config.yml`. The check only reports available versions. Both JARs are attached to the [Bridge release](https://github.com/lvlahti/Minecraft_server_finder/releases/tag/bridge-v1.8.0).

On Paper or Purpur 26.3, install Bridge and [TimeLimit from the plugin collection](https://github.com/lvlahti/lvl-minecraftplugin/blob/main/plugins/TimeLimit/README.md) on the same server. **Plugins → TimeLimit** has forms for quotas, refills, weekdays, time ranges, dates and messages. Check an open day and use **Hours…** to set one or more ranges. With no custom ranges, a checked day is open all day. Weekly overnight ranges can continue into the following day. Date exceptions accept Gregorian and Solar Hijri input and override the whole local date. **Quota & refill → Exempt players** lets you add usernames and remove selected entries. **Save & Apply** validates the settings before writing.

**Player balance** starts with **All**, **Online**, and **Offline**, followed by individual usernames. **Unlimited** pauses the quota. Only a username listed as **Exempt** can also skip TimeLimit's scheduled hours. The unlimited-for-everyone switch applies to future joins until switched off.

With Bridge `server-settings` enabled, **Edit Profile…** changes the Minecraft server-list description and icon. Use a 64 × 64 PNG and up to two lines for the description. The profile is saved in Bridge's `server-profile.json` and applied to status responses without a restart. The Operator Panel's connection status refers to its SSH connection to Bridge.

```powershell
mvn -f operator-bridge/pom.xml clean package
```

1. Install the JAR for your server version in `plugins/`. Update the EXE and the Bridge together for the new operator actions and keep one Bridge JAR installed. Preserve `plugins/MinecraftFinderBridge/config.yml`. On a fresh install, start the server once to create the config.
2. Set `operator-password: 'your-password'` in the server config and restart. Enter the same password in Finder. Bridge hashes the password and saves the verifier on startup. Set a new value in `operator-password` and restart to rotate it.
3. In **SSH Connection**, enter the SSH host and user, the SSH password, and the operator password. Click **Connect**. Opening **Operator Panel** from a server result fills the SSH host. The **Advanced** section contains SSH port (default `22`), Bridge port (default `8765`), private-key authentication, and SSH agent support.
4. For a new SSH host, compare the displayed fingerprint with one obtained through your hosting console or a trusted SSH client before approving it. If an SSH host key changes, enter the independently verified new fingerprint in the panel. Finder saves the verified key for that host and port in its own key store.

Authenticated SSH connections appear under **Saved server**. Windows DPAPI encrypts the SSH password or private-key passphrase for the current Windows account. Finder can reuse it when the SSH host, port, user, and authentication method match the saved connection. When the form says an SSH credential is saved, leave its field blank and enter the operator password. **Forget Server** removes the selected connection and its saved SSH credential.

The operator password authorizes the configured operations. Finder reaches Bridge on the server's IPv4 loopback address through the SSH connection. A dedicated SSH account can be restricted to local TCP forwarding to `127.0.0.1:8765` with `MaxSessions 0`. Skin portraits are downloaded separately from Minecraft's texture host as needed.

The SSH form collapses after connection. Click **SSH Connection** to reopen it. The **Players** tab contains **Online**, **Offline**, and **Bans**. The **Server** tab contains the server and world settings. The **Plugins** tab opens the available integrations.

Bridge 1.7.0 defaults its permission flags to `true` on a fresh installation. They cover inventory reading, inventory writing, moderation, player management, server settings, AuthMe administration, and LuckPerms administration. Existing installations use their saved permission values.

Right-click an online player to **Kick**, **Ban**, or **Open Inventory**. **Offline** lists profiles known to this server with search and pagination. Right-click an offline profile to copy its UUID, issue a ban, or view its saved inventory if a compatible OpenInv installation allows offline access. **Remove from Offline** archives the selected UUID from Finder's directory and name matching. Under **Archived**, right-click the profile and select **Restore to Offline** to put it back. A rejoin restores that profile automatically.

With Bridge 1.5.0, **Last Login** shows AuthMe's timestamp in local time, **Role** shows the LuckPerms primary group, and **Playtime** uses the server's Minecraft play-time statistic. A dash indicates unavailable data. **Ban** supports both permanent and timed native profile bans. **Bans** displays the type and time remaining and lets you unban a profile.

For **Kick** and **Ban**, write the reason, select text, and click a color swatch or a style such as **Bold**. The editor displays the formatting directly. **Reset** clears formatting from the selection. An empty field uses the server's default reason.

**Game Mode** offers Survival, Creative, Adventure, and Spectator. **Teleport** sends the selected player to another online player or to X, Y, and Z in a selected world. **Heal & Feed**, **Kill**, **Freeze**, and **Unfreeze** take effect when selected. Player movement freeze lasts for the current login on the server. **Attributes** shows the supported base, effective, and default values and accepts a new base value through **Apply**. **Reset** restores the selected default. Bridge logs operations on the server.

**Burn** takes a duration in seconds. When EssentialsX is installed, **Teleport** also offers Warps and Homes. The all-player Home action uses each player's home named `home` or their first home by name. **Homes** lists the saved coordinates for an online or offline profile. **Jail** takes a named EssentialsX jail and a duration in minutes. EssentialsX handles the submitted jail command and its timer.

Right-click the main **Players** tab header for actions on all online players. The panel gets a fresh roster for group commands and reports applied and skipped players. Players who leave before their action are skipped. For teleport to a player, the destination is excluded. The inventory browser opens one online player's inventory at a time. Group attributes show one sample set of values and apply the selected base value or each player's default to the group.

**Server** shows the current tick rate and frozen state. Choose a world for PvP, weather, difficulty, time presets, and keep inventory. Tick controls apply to the server and the world controls apply to the chosen world. Settings use the server API's runtime state and persistence.

With Bridge 1.11.0, **Health** shows Paper's TPS and average tick time, Java heap usage, free disk space on the world volume, and recent tagged plugin warnings and errors from the server log. The table shows plugin, level, and time. The tab reads live measurements while open.

**Server → Teleport after login…** sets a server-wide destination or overrides it for individual usernames. Choose **Last position**, **Home**, **Custom coordinates**, or **Warp**. Home and Warp use EssentialsX. **Use server default** removes an individual override. If an assigned destination is unavailable, the player remains at their normal position. With AuthMe, teleport waits until successful authentication. Players jailed through EssentialsX stay in jail.

**Server → Dimension access…** controls entry to each loaded world through portals, commands, and plugin teleports. Clear **Allow everyone to enter** to grant entry only to listed usernames, UUIDs, and effective LuckPerms groups. Leave a destination open to allow all players. World loading, respawning, and the server's own portal requirements remain governed by Minecraft.

**Plugins → PlayerStatus** requires [PlayerStatus 0.1.0-finder.4](https://github.com/lvlahti/lvl-minecraftplugin/releases/tag/playerstatus-v0.1.0-finder.4) and Bridge 1.13.0 for the new Windows player and log tools. Choose **Offline** to browse the server directory, or enter a username or UUID. The date filters use UTC days. **Switch server** opens the connection controls. Individual categories load on demand. **Live Status** refreshes while the selected player is online and the view is open. Item art comes from an installed Minecraft client or a selected client archive.

**Compare Players** lists online and offline profiles with a shared date filter. Windows supports up to 40 visible columns. Choose **All** in the statistic picker to add the entire category and right-click a statistic heading to delete a column. For example, choose **Mining → Iron** to count normal and deepslate iron ore. Where the statistic has a breakdown, enter a specific resource ID such as `stone`. Results load 40 players at a time. Profiles with no recorded statistics show **No Data**.

On Windows, open **Delete History** in PlayerStatus. Select one or several players and choose the event type. A specific event type can also be deleted for all players. **Player Kill** entries are recorded going forward by PlayerStatus 0.1.0-finder.3. **Log Settings** sets the automatic interval and retention separately in days. **Clean Up Now** applies a one-time age cutoff to recorded events. These actions preserve accumulated statistics and player profiles.

To allow administrators using the Bridge operator password to view stored activity and exact coordinates, set `player-status-audit: true` in the Bridge config and restart the server. Fresh Bridge configurations enable audit management. Existing explicit settings are preserved. This is separate from the plugin's in-game `lvlplayerstatus.audit` permission.

The Windows Operator Panel's **Map** tab shows a top-down view of the selected world. Pan by dragging and zoom with the mouse wheel or buttons. It shows the world spawn and online players, plus warps and jails when EssentialsX is available. Terrain is progressively rendered from loaded and saved chunks. Bridge reads saved chunks asynchronously without generating new terrain. Bridge caches terrain under `plugins/MinecraftFinderBridge/map-cache`, including the latest surface of chunks visited by online players. The Windows app receives compressed frames and skips unchanged images. Windows stores terrain tiles and imported images in `operator-map.sqlite3`. It redraws cached terrain locally across nearby zoom levels and asks Bridge for new or changed tiles. **Import PNG** accepts a Xaero map export or another north-up image. Enter the world X/Z at its upper-left edge and its blocks per pixel. **Imported layer** toggles the overlay. Map access requires Bridge 1.16.0 and its `server-settings` switch. From a selected PlayerStatus history row, **Open on Map** centers the recorded location if that world is loaded.

Right-click the map to teleport selected players, create a warp or jail through EssentialsX, add a named local marker with a custom color, or copy a point. The destination preview chooses a safe surface by default. Fill the Y override to use a specific height. Warp and jail markers have a delete action with confirmation. **Find** searches the current world or accepts X and Z. To follow a player, right-click their marker. Panning stops following.

**Select Area** lets you drag between opposite corners. The four X/Z corners and inclusive block width and length are shown and can be copied. **Layers** toggles marker types. Its PlayerStatus layer filters the last 24 hours of audit events in the visible area. The event layer requires PlayerStatus 0.1.0-finder.4 and Bridge audit access. Map administration requires Bridge 1.17.0 with the corresponding server and player management permissions.

Hold **Space** and drag to move the map while an area or polygon tool is active. Online markers include each player's cached skin head when the server publishes a texture.

**Plugins → WorldGuard** requires Bridge 1.19.0 and WorldGuard with its WorldEdit dependency. Use **Players** to find an online or known offline player's regions and **Regions** to create, reshape, or manage regions in the selected world. Ctrl-click several rows and choose **Flags** to change one named flag on those regions. **World Flags** edits that world's global region. The map can show and edit regions in the visible area. Flags, owners, members, parents, and priorities use WorldGuard's own data.

**Plugins → WorldEdit** provides rectangle and polygon selections, common block edits, schematic management, and a destination preview on the map. Clipboard, undo, and redo are scoped to the panel session. The settings page controls the Bridge panel's limits, within WorldEdit's configured block limit. Set `worldedit-admin: false` or `worldguard-admin: false` in Bridge to disable either integration. Both are optional. See [WorldEdit for Paper](https://hangar.papermc.io/EngineHub/WorldEdit/) and [WorldGuard for 26.3](https://dev.bukkit.org/projects/worldguard/files/9420358).

**Server → Rules** on Windows configures timed jail after a PvP kill and permanent jail after a configurable kill threshold. Pick each jail from EssentialsX. Permanent jail takes priority and its release is handled by EssentialsX. Bridge counts PvP kills while either rule is enabled and stores the count in each player's saved data. Both rules start disabled.

**Server → Mobs** on Windows requires Bridge 1.18.0 and its `server-settings` option. Select a world and search by species or Minecraft spawn category. Clear a species checkbox to archive its mobs and block new spawns in that world. Check it again to restore archived mobs and allow spawns. Bridge archives mobs from unloaded areas when those areas load. Mobs in vehicles, carrying passengers, or without a usable snapshot may be skipped. The table shows loaded and archived counts.

Select a species and open **Attributes** to see its Minecraft defaults, set a numeric base override, or reset an override. Overrides apply to existing and future mobs and are stored per world and species. The world rules above the table control natural spawning, mob loot, and mob griefing for the entire selected world.

Use **Default Game Mode** to change the Minecraft server's default. **Set Spawn** shows and updates the selected world's spawn. Beside **Set time**, click **Custom…** and enter a clock time such as `5:20 PM` for the selected world.

**Plugins → EssentialsX → Warps & Jails** lists named locations and creates entries from a world and coordinates. With Bridge 1.6.0, select an entry and use **Delete Warp** or **Delete Jail** to remove it through EssentialsX. With EssentialsX Spawn loaded, that dialog also shows and sets the default EssentialsSpawn point.

In **Plugins → EssentialsX**, choose a world and open **Entities** to see categories and counts. Clearing a type saves snapshots of its loaded entities, removes the saved entities, and blocks new spawns for that type in the selected world. Selecting it again attempts to restore the saved snapshots. Unloaded areas and entities that cannot be safely snapshotted, such as mounted entities, are outside this operation. The dialog shows the count of skipped entities and keeps saved snapshots that could not be restored for a retry.

With Bridge 1.4.0, **Server → Whitelist** shows Minecraft's native whitelist. Use **Enable whitelist** to turn it on or off. Enter a Java username and click **Add**, or select an existing entry and click **Remove selected**. You can prepare the player list before enabling it.

If the window exits unexpectedly, check `%LOCALAPPDATA%\Minecraft Server Finder\diagnostics.log`. It records the running version, normal window closure, and locally captured stack traces.

The live inventory window refreshes about once a second. Drag a stack to an empty slot to move it, onto another stack to swap the two, or onto **Trash** to delete the whole stack. **Clear Inventory** empties the displayed hotbar, storage, armor, and off-hand slots when the inventory revision still matches. The bridge rejects outdated revisions and incompatible equipment moves.

**Plugins → AuthMe → Accounts** lists registered accounts and the associated player UUID when the name resolves uniquely. Use the list to unregister an account or ban its known player UUID. **Settings** includes registration limits, password lengths, and login or registration timeouts supported by the installed AuthMe version. **Apply** writes the settings and requests AuthMe's reload.

**Plugins → EssentialsX → Jail** sets whether the sentence counts only while the player is online and the destination on release. **Jailed Players** lists jailed players who are online and can release them or change the remaining time. **Jail Permissions** edits direct rules for the selected LuckPerms group, including exemptions, interaction, and allowed commands.

Click a player's **Role** cell to assign an existing LuckPerms group. A role change replaces the previous direct permanent primary membership when present and verifies the effective group according to LuckPerms' configured policy. **Plugins → LuckPerms** manages groups and display properties, player or group nodes with contexts and expiration, track order, and primary group and context settings.

Open **AuthMe** from an online or offline player to see registration and login status, submit a password change, unregister the account, or log out a signed-in player. These requests use the public AuthMe v3 API. Use **Refresh** to see the latest status. Finder clears the masked new-password field on submit and sends the password through the authenticated SSH connection. If the player menu shows **AuthMe Setup**, check `authme-admin` in `plugins/MinecraftFinderBridge/config.yml` and the server log for AuthMe API availability.

Finder automatically reads matching vanilla or Fabric client textures, including block textures. Use **Client JAR…** to select another installed client archive. For inventory renders, use [Icon Exporter](https://modrinth.com/mod/icon-exporter) and `/iconexporter export` in your Minecraft client. Finder looks for `icon-exports-x64` in the local game folder. **Item Icons…** selects a different export directory. Rendered icons take priority over raw textures. Slots with missing artwork show a placeholder, and variants can display the base icon.

On Windows, Ctrl+C, Ctrl+V, and Ctrl+X work in editing fields with Persian and Latin keyboard layouts.

## Run and test from source

Install 64-bit Python 3.13 for Windows with the Tcl/Tk option enabled. In PowerShell, open the repository directory and run:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe server_finder.py
```

Run the test suite from the same directory. The tests use local protocol fixtures and temporary Java server lists.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Build the Windows executable

From the repository directory, using the environment created above:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm --onefile --windowed `
  --name Minecraft-Server-Finder-Minecraft-Theme --icon assets/finder.ico --version-file assets/version.txt `
  --add-data "assets/finder.ico:assets" --add-data "assets/Jalaali-LICENSE.txt:assets" --add-data "assets/fonts:assets/fonts" `
  --add-data "assets/dirt-texture.png:assets" `
  --copy-metadata PyNBT --copy-metadata mutf8 --copy-metadata filelock --copy-metadata dnspython --copy-metadata paramiko server_finder.py
```

Open `dist\Minecraft-Server-Finder-Minecraft-Theme.exe` to run the portable build. The app's updater accepts `minecraft-theme-v*` releases with that filename.

The startup background repeats the dirt texture from an installed Minecraft client. Its pixels stay the same size as the window expands. The app uses a built-in tile when a compatible client texture is unavailable. To override the tiled background with a personal image, put `Overworld_background.webp` next to the executable. Press F11 to switch between full-screen and windowed mode on the startup screen.
