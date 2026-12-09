$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$dir = Join-Path $root '.audit-tools'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$env:RUSTUP_HOME = Join-Path $dir 'rustup'
$env:CARGO_HOME = Join-Path $dir 'cargo'
$exe = Join-Path $dir 'rustup-init.exe'
$uri = 'https://static.rust-lang.org/rustup/dist/x86_64-pc-windows-gnu/rustup-init.exe'
if (!(Test-Path -LiteralPath (Join-Path $env:CARGO_HOME 'bin/cargo.exe'))) {
    curl.exe -fLsS --ssl-revoke-best-effort --retry 2 $uri -o $exe
    if ($LASTEXITCODE) { throw 'Rust installer download failed' }
    $hashLine = curl.exe -fLsS --ssl-revoke-best-effort --retry 2 "$uri.sha256"
    if ($LASTEXITCODE) { throw 'Rust checksum download failed' }
    $expected = ($hashLine -split '\s+')[0]
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash -ne $expected) { throw 'Invalid installer checksum' }
    & $exe -y --no-modify-path --profile minimal --default-host x86_64-pc-windows-gnu --default-toolchain 1.90.0
    if ($LASTEXITCODE) { throw 'Rust toolchain setup failed' }
}
if (!(Test-Path -LiteralPath (Join-Path $dir 'w64devkit/bin/as.exe'))) {
    $archive = Join-Path $dir 'w64devkit-x64-2.12.0.7z.exe'
    $url = 'https://github.com/skeeto/w64devkit/releases/download/v2.12.0/w64devkit-x64-2.12.0.7z.exe'
    curl.exe -fLsS --ssl-revoke-best-effort --retry 2 $url -o $archive
    if ($LASTEXITCODE) { throw 'MinGW download failed' }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash -ne '1d4842404cc394b15e49978707e8995c8ba29da366bcd2c34561381ddd556d5e') { throw 'Invalid MinGW checksum' }
    $p = Start-Process -FilePath $archive -WorkingDirectory $dir -ArgumentList '-y','-o.' -WindowStyle Hidden -PassThru -Wait
    if ($p.ExitCode -or !(Test-Path -LiteralPath (Join-Path $dir 'w64devkit/bin/as.exe'))) { throw 'MinGW extraction failed' }
}
& (Join-Path $env:CARGO_HOME 'bin/cargo.exe') --version
exit $LASTEXITCODE
