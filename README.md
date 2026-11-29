# Minecraft Server Finder

Find Minecraft servers in an inclusive IPv4 range from a single Windows 98-style desktop window. The results show each server’s address, edition, version, player count, status response time, and message of the day.

## Download and run

Download `Minecraft-Server-Finder.exe` and open it on Windows 10 or 11 x64. The portable build includes Python and the dependencies. [GitHub Releases](https://github.com/lvlahti/Minecraft_server_finder/releases)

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

## Add results to Minecraft

Hold **Ctrl** or **Shift** to select servers on the current results page, then choose **Add to Minecraft**.

- **Java Edition** saves the selected servers to the installation's multiplayer list and opens the chosen launcher. Close Java Edition before importing. Select Minecraft Launcher, TLauncher, or browse to a launcher executable or Windows shortcut. The default game folder is `%APPDATA%\.minecraft`. If your launcher or profile uses a custom game folder, select it in the dialog. Launch that Java installation and open **Multiplayer** to see the saved entries. The previous list is backed up to `servers.dat.finder-backup` when it changes. [TLauncher game folder settings](https://tlauncher.org/en/settings.html)
- **Bedrock Edition** opens Minecraft for Windows with the official Add External Server link. Complete each request in the game before opening the next server from the dialog. [Microsoft Bedrock deep links](https://learn.microsoft.com/en-us/minecraft/creator/reference/content/deep-links?view=minecraft-bedrock-stable#addexternalserver)

## Optional Microsoft sign-in

In a configured build, **Account Manager → Sign in with Microsoft** opens the system browser and restores a saved session on the next launch. The desktop app keeps the MSAL token cache encrypted with Windows DPAPI for the current Windows user. **Sign out** removes the saved session. Scanning and adding servers to Minecraft are available without an account in Finder.

### Configure sign-in for a build

1. Register your own application in Microsoft Entra. Choose personal Microsoft accounts and add the **Mobile and desktop applications** platform with `http://localhost` as the redirect URI. Use a public client registration. [Microsoft desktop app registration](https://learn.microsoft.com/en-us/entra/identity-platform/scenario-desktop-app-registration)
2. Submit the app for Minecraft Java Game Service API review. Use your own **Application (client) ID** and wait for Mojang to approve it. [Mojang review process](https://help.minecraft.net/hc/es-mx/articles/16254801392141-New-Java-Edition-Game-Service-API-Review-or-Application-Process) · [Application form](https://aka.ms/mce-reviewappid)
3. Replace the placeholder in `assets/microsoft-client-id.txt` with the approved Application (client) ID and build the executable. The installer-free build includes that public ID. The username, UUID, active skin, and Java entitlement are retrieved after successful sign-in.

The public v1.3.0 build awaits a Mojang-approved app ID. Account Manager displays this status and disables the sign-in button for fresh installations. A previously configured approved ID on that Windows user profile can still be used. Live Microsoft and Minecraft sign-in remains unverified.

## Check Whitelist

After the scan finishes, select one Java result and choose **Check Whitelist**. A valid signed-in account with a Java profile and entitlement is required. Enter the management port and secret for that same server, confirm you have permission, and press **Check Whitelist** in the dialog. **Cancel Check** closes the in-progress connection and restores the previous result.

The Java dedicated server needs the official Server Management Protocol introduced in Java 1.21.9. Configure its management listener and secret in `server.properties`. The app uses the selected server IP, a management port supplied by the operator and verified TLS. A connection without TLS is available for loopback testing. The server secret is used for one connection. The app sends only the management read requests for the allowlist setting and account membership or current presence. [Mojang Server Management Protocol](https://www.minecraft.net/en-us/article/minecraft-java-edition-1-21-9#server-management-protocol)

| Whitelist | Meaning |
|---|---|
| Not Checked | The selected server has no recorded check in this scan. |
| Checking | A confirmed management request is in progress. |
| Enabled | The management API reports an enabled allowlist. The details include UUID membership when the API provides it. |
| Disabled | The management API explicitly reports a disabled allowlist. |
| Access Granted | The API reports the signed-in UUID as currently connected while the allowlist setting is unavailable. |
| Unknown | The management API did not establish the allowlist setting or account presence. |
| Error | The check could not complete. The reason is shown in the server details. |

The check evaluates management data. Actual admission can also depend on bans, permissions, capacity and server plugins. The **Whitelist** column is also included in CSV exports.

The **History** tab stores the last 20 scan ranges, settings, and summaries on this computer. Select a scan and choose **Use settings** to load its configuration. CSV is the way to save the full server list. The history database is at `%LOCALAPPDATA%\Minecraft Server Finder\history.sqlite3`.

## Run and test from source

Install 64-bit Python 3.13 for Windows with the Tcl/Tk option enabled. In PowerShell, open the repository directory and run:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe server_finder.py
```

Run the test suite from the same directory. The tests use local protocol and account-service fixtures. Windows also tests the real DPAPI encryption and decryption of a synthetic cache.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Build the Windows executable

From the repository directory, using the environment created above:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm --onefile --windowed `
  --name Minecraft-Server-Finder --icon assets/finder.ico --version-file assets/version.txt `
  --add-data "assets/finder.ico:assets" --add-data "assets/microsoft-client-id.txt:assets" `
  --copy-metadata PyNBT --copy-metadata mutf8 server_finder.py
```

Open `dist\Minecraft-Server-Finder.exe` to run the portable build.
