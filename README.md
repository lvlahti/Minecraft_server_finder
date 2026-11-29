# Minecraft Server Finder

Find Minecraft servers in an inclusive IPv4 range from a single Windows 98-style desktop window. The results show each server’s address, edition, version, player count, status response time, and message of the day.

## Download and run

Download `Minecraft-Server-Finder.exe` and open it on Windows 10 or 11 x64. The portable build includes Python and the dependencies. [GitHub Releases](https://github.com/lvlahti/Minecraft_server_finder/releases)

1. Enter the first and last IPs of a network you manage or have permission to check. You can also enter an IPv4 CIDR such as `192.168.0.0/22` in **Start IP or CIDR**. The end field is disabled in CIDR mode and the full block is checked. Use the same IP twice to check one host.
2. Select Java Edition, Bedrock Edition, or both. Change the ports if the servers use custom ports. The defaults are `25565` for Java and `19132` for Bedrock.
3. Choose **Start**. **Live** displays new results as they arrive. **Pause** lets current checks finish and holds the remaining IPs until you resume. **Stop** cancels the remaining checks and keeps all results collected so far.
4. Use **Prev** and **Next** to browse results. Clicking a column sorts the results collected at that moment. Choose **Live** to return to new results. Select a row to read its message or double-click it to copy its address. **Export CSV** saves every result collected when you confirm the export.

There is no fixed address cap inside a single private, loopback, or link-local network. Public IPv4 ranges accept up to 1,024 addresses per scan. **Parallel IPs** accepts 1–128 and controls how many addresses are checked at once. **Timeout (ms)** accepts 1–120,000 per status attempt. A scan can run until it completes or you stop it. The ping column measures the time to receive the status response, including connection setup where applicable.

The scanner takes addresses as workers become available. All found servers are kept in a temporary database on disk for the current scan. The window reads them one page at a time, and CSV export runs in the background. Large result sets use space on the drive containing the Windows temporary folder.

**RAM** shows the current Windows working set for the application. **Traffic** shows the total bytes sent and received by the scan sockets, including HTTP data and TLS records where used. TCP/IP headers and network retransmissions are outside this counter. The scan log reports sent and received totals separately when the scan ends.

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
