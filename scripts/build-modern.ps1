param(
    [string]$Python = "python",
    [switch]$ReplaceableQt
)
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
try {
    $icon = (Resolve-Path -LiteralPath 'assets/finder.ico').Path
    $jalaaliLicense = (Resolve-Path -LiteralPath 'assets/Jalaali-LICENSE.txt').Path
    $qtLicenses = (Resolve-Path -LiteralPath 'assets/licenses/qt').Path
    $name = 'Minecraft-Server-Finder-Modern'
    $mode = '--onefile'
    if ($ReplaceableQt) { $mode = '--onedir' }
    $arguments = @(
        '-m', 'PyInstaller', '--clean', '--noconfirm', $mode, '--windowed',
        '--name', $name, '--icon', $icon, '--add-data', "${icon}:assets",
        '--add-data', "${jalaaliLicense}:assets",
        '--add-data', "${qtLicenses}:licenses/qt",
        '--distpath', 'dist/modern', '--workpath', 'build/modern',
        '--specpath', 'build/modern'
    )
    foreach ($package in 'PySide6-Essentials', 'shiboken6', 'PyNBT', 'mutf8', 'filelock', 'dnspython', 'paramiko', 'jalaali') {
        $arguments += @('--copy-metadata', $package)
    }
    & $Python @arguments modern_finder.py
    if ($LASTEXITCODE -ne 0) { throw 'Modern Windows build failed.' }
} finally {
    Pop-Location
}
