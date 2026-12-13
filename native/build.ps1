$ErrorActionPreference = "Stop"
Push-Location (Split-Path $PSScriptRoot)
$oldFlags = $env:RUSTFLAGS
try {
    $env:RUSTFLAGS='-C linker=rust-lld -C link-arg=/NOENTRY -C link-arg=/NODEFAULTLIB'
    cargo build --release --manifest-path native/Cargo.toml --offline --locked
    if ($LASTEXITCODE) { throw "Rust core build failed" }
} finally {
    $env:RUSTFLAGS = $oldFlags
    Pop-Location
}
