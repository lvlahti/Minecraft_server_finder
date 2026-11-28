# Minecraft Server Finder

Find Minecraft servers in an inclusive IPv4 range from a single Windows 98-style desktop window. The results show each server’s address, edition, version, player count, status response time, and message of the day.

## Download and run

Download `Minecraft-Server-Finder.exe` and open it on Windows 10 or 11 x64. The portable build includes Python and the dependencies. [GitHub Releases](https://github.com/lvlahti/Minecraft_server_finder/releases)

1. Enter the first and last IPs of a network you manage or have permission to check. Use the same address in both fields to check one host. The app starts with `127.0.0.1` in both fields.
2. Select Java Edition, Bedrock Edition, or both. Change the ports if the servers use custom ports. The defaults are `25565` for Java and `19132` for Bedrock.
3. Choose **Start**. Results appear as each IP finishes. **Pause** lets current checks finish and holds the remaining IPs until you resume. **Stop** cancels the remaining checks and keeps the results already shown.
4. Select a row to read its full message or double-click it to copy its address. Click a column heading to sort. **Export CSV** saves the current results.

The app checks up to 1,024 IPv4 addresses per scan. **Parallel IPs** sets how many addresses can be checked at once. **Timeout (ms)** applies to each status request. The ping column measures the time to receive the status response, including connection setup where applicable.

Java checks use the server-list status protocol over TCP. Bedrock checks use NetherNet server information over HTTP or HTTPS and RakNet status pings over UDP. HTTPS requires a trusted certificate valid for the scanned IP. A server must answer a status request to appear in the results. [Java status protocol reference](https://github.com/PrismarineJS/node-minecraft-protocol/blob/master/docs/API.md#mcpingoptions-callback) · [Mojang NetherNet guide](https://mojang.github.io/bedrock-protocol-docs/guides/nether-net-onboarding-guide/) · [RakNet status reference implementation](https://github.com/PrismarineJS/bedrock-protocol/blob/master/src/rak.js)

The **History** tab stores the last 20 scan ranges, settings, and summaries on this computer. Select a scan and choose **Use settings** to load its configuration. CSV is the way to save the full server list. The history database is at `%LOCALAPPDATA%\Minecraft Server Finder\history.sqlite3`.

## Run and test from source

Install 64-bit Python 3.13 for Windows with the Tcl/Tk option enabled. In PowerShell, open the repository directory and run:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe server_finder.py
```

Run the test suite from the same directory. The protocol tests use local TCP and UDP fixtures.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Build the Windows executable

From the repository directory, using the environment created above:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm --onefile --windowed `
  --name Minecraft-Server-Finder --icon assets/finder.ico --version-file assets/version.txt `
  --add-data "assets/finder.ico:assets" server_finder.py
```

Open `dist\Minecraft-Server-Finder.exe` to run the portable build.
