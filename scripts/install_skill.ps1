# Windows PowerShell installer for rea-video (hungdaimedia-gif/rea-video fork)
param(
    [switch]$WithOcr,
    [switch]$WithAsr
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot

Write-Host "[rea-video] Installing editable package from $RepoRoot ..." -ForegroundColor Cyan

$extras = @()
if ($WithOcr) { $extras += "ocr" }
if ($WithAsr) { $extras += "asr" }
$target = if ($extras.Count -gt 0) { "$RepoRoot[$($extras -join ',')]" } else { $RepoRoot }

python -m pip install --upgrade pip
python -m pip install -e $target

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Warning "ffmpeg not found on PATH. Install via: winget install Gyan.FFmpeg"
} else {
    Write-Host "[rea-video] FFmpeg detected: $(ffmpeg -version | Select-Object -First 1)" -ForegroundColor Green
}

Write-Host "[rea-video] Done! Test with: rea-video --help" -ForegroundColor Green
