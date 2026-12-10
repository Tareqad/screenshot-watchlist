# Builds the Windows folder build, a zip and a SHA-256 checksum.
# Run from this folder:  .\build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$version = (Select-String -Path watchlist_local.py -Pattern '^__version__ = "(.+)"').Matches[0].Groups[1].Value
Write-Host "Building version $version"

if (Test-Path build) { Remove-Item build -Recurse -Force }
if (Test-Path dist)  { Remove-Item dist  -Recurse -Force }

python -m PyInstaller --noconfirm --clean --onedir --name watchlist watchlist_local.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

# Ship the license, readme and the key template next to the program (never real keys)
Copy-Item LICENSE, README.md, keys.example.json dist\watchlist\

$zip = "dist\watchlist-$version-windows.zip"
Compress-Archive -Path dist\watchlist\* -DestinationPath $zip -Force
$hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
"$hash  watchlist-$version-windows.zip" | Set-Content "$zip.sha256" -Encoding ascii
Write-Host "Done: $zip"
Write-Host "SHA-256: $hash"
