param([string]$Python="python")
$ErrorActionPreference="Stop"
Push-Location (Split-Path $PSScriptRoot)
try {
    & "$PSScriptRoot/build.ps1"
    $asset=(Resolve-Path assets).Path
    & $Python -m unittest discover -s tests
    if ($LASTEXITCODE) { throw "Tests failed" }
    $dll=(Resolve-Path native/target/release/finder_core.dll).Path
    & $Python -m PyInstaller --noconfirm --onefile --windowed --name Minecraft-Theme-Rust-Preview `
        --icon "$asset/finder.ico" --version-file "$asset/version.txt" `
        --add-binary "${dll}:native/target/release" --add-data "$asset/finder.ico:assets" `
        --add-data "$asset/Jalaali-LICENSE.txt:assets" --add-data "$asset/fonts:assets/fonts" `
        --add-data "$asset/dirt-texture.png:assets" --copy-metadata PyNBT --copy-metadata mutf8 `
        --copy-metadata filelock --copy-metadata dnspython --copy-metadata paramiko server_finder.py
    if ($LASTEXITCODE) { throw "Packaging failed" }
} finally {
    Pop-Location
}
