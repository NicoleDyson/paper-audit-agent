$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$cargo = 'cargo'
$drive = $null
$portable = Join-Path $root '.audit-tools/cargo/bin/cargo.exe'
if (Test-Path -LiteralPath $portable) {
    # The GNU binutils bundled with this target mishandle non-ASCII paths.
    if ($root -match '[^\x00-\x7F]') {
        $drive = @('R:','S:','T:','U:','V:') | Where-Object { !(Test-Path ($_ + '\')) } | Select-Object -First 1
        if (!$drive) { throw 'No temporary drive letter available for MinGW' }
        subst.exe $drive $root
        if ($LASTEXITCODE) { throw 'Temporary build path setup failed' }
        $root = $drive + '\'
    }
    $env:CARGO_HOME = Join-Path $root '.audit-tools/cargo'
    $env:RUSTUP_HOME = Join-Path $root '.audit-tools/rustup'
    $cargo = Join-Path $env:CARGO_HOME 'bin/cargo.exe'
    $toolchain = Join-Path $env:RUSTUP_HOME 'toolchains/1.90.0-x86_64-pc-windows-gnu'
    $bin = Join-Path $toolchain 'lib/rustlib/x86_64-pc-windows-gnu/bin'
    $env:Path = "$(Join-Path $env:CARGO_HOME 'bin');$(Join-Path $root '.audit-tools/w64devkit/bin');$bin;$(Join-Path $bin 'self-contained');$env:Path"
    $env:CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER = Join-Path $bin 'self-contained/x86_64-w64-mingw32-gcc.exe'
    $env:CARGO_TARGET_DIR = Join-Path $env:TEMP 'paper-audit-aris-v0428-build'
    $env:RUSTFLAGS = "--sysroot=$toolchain -Clink-self-contained=yes"
}
Push-Location $root
try {
    & $cargo build --locked -p paper-audit-harness
    $result = $LASTEXITCODE
    if ($result -eq 0 -and $env:CARGO_TARGET_DIR) {
        $dest = Join-Path $root 'target/debug'
        New-Item -ItemType Directory -Force -Path $dest | Out-Null
        Copy-Item -LiteralPath (Join-Path $env:CARGO_TARGET_DIR 'debug/paper-audit-harness.exe') -Destination $dest -Force
    }
} finally {
    Pop-Location
    if ($drive) { subst.exe $drive /D | Out-Null }
}
exit $result
