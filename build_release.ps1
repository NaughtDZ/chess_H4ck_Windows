<#
.SYNOPSIS
    Build the Windows release archives for the Chess Assistant fork.

.DESCRIPTION
    Produces two GitHub Release assets:
      * ChessAssistant.zip        - onedir build (exe + runtime libraries + Stockfish)
      * ChessAssistant_Single.zip - onefile build (single exe with embedded runtime + Stockfish)

    Requirements:
      * Windows 10/11 x64
      * Python 3.8+ (this repo's .venv is used when present)
      * pip install -r requirements-build.txt

.PARAMETER Version
    Release version used for the output directory, default 2.0.0.

.EXAMPLE
    .\build_release.ps1
    .\build_release.ps1 -Version 2.0.1
#>
[CmdletBinding()]
param(
    [string]$Version = "2.12.0"
)

$ErrorActionPreference = "Stop"
$projectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $projectDir

function Resolve-Python {
    $venvPython = Join-Path $projectDir ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython) { return $venvPython }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    throw "Python not found. Create .venv or install Python 3.8+ and retry."
}

function New-ZipArchive {
    param(
        [Parameter(Mandatory = $true)][string]$ZipPath,
        [Parameter(Mandatory = $true)][string]$SourceDir,
        [Parameter(Mandatory = $true)][string[]]$Entries
    )

    if (Test-Path -LiteralPath $ZipPath) {
        Remove-Item -LiteralPath $ZipPath -Force
    }

    # Windows 10/11 ships bsdtar, which can write ZIP directly and is much
    # faster than Compress-Archive on a ~200 MB build.
    $tar = Join-Path $env:SystemRoot "System32\tar.exe"
    if (Test-Path -LiteralPath $tar) {
        & $tar -a -c -f $ZipPath -C $SourceDir @Entries
        if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $ZipPath)) {
            return
        }
        if (Test-Path -LiteralPath $ZipPath) {
            Remove-Item -LiteralPath $ZipPath -Force
        }
    }

    $paths = $Entries | ForEach-Object { Join-Path $SourceDir $_ }
    Compress-Archive -Path $paths -DestinationPath $ZipPath -CompressionLevel Optimal -Force
}

$python = Resolve-Python
Write-Host "Using Python: $python"
& $python -m PyInstaller --version | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller is not installed. Run: $python -m pip install -r requirements-build.txt"
}

$stockfishExe = Join-Path $projectDir "stockfish-windows-x86-64-avx2.exe"
if (-not (Test-Path -LiteralPath $stockfishExe)) {
    $stockfishZip = Join-Path $projectDir "stockfish-windows-x86-64-avx2.zip"
    if (-not (Test-Path -LiteralPath $stockfishZip)) {
        throw "Stockfish binary not found. Extract stockfish-windows-x86-64-avx2.zip into the project root first."
    }
    Write-Host "Extracting $stockfishZip ..."
    Expand-Archive -LiteralPath $stockfishZip -DestinationPath $projectDir -Force
}

# PyInstaller options shared by both builds. Resources and the engine are
# added as data files so config.get_resource_path finds them through
# sys._MEIPASS in both onedir and onefile builds.
$common = @(
    "--noconfirm",
    "--clean",
    "--windowed",
    "--icon", "logo.ico",
    "--add-data", "logo.png;.",
    "--add-data", "logo.ico;.",
    "--add-data", "stockfish-windows-x86-64-avx2.exe;."
)
$distDir = Join-Path $projectDir "dist"
$buildDir = Join-Path $projectDir "build"

Write-Host "`n=== Building onedir package (ChessAssistant) ==="
if (Test-Path -LiteralPath (Join-Path $distDir "ChessAssistant")) {
    Remove-Item -LiteralPath (Join-Path $distDir "ChessAssistant") -Recurse -Force
}
& $python -m PyInstaller @common `
    --name "ChessAssistant" `
    --distpath $distDir `
    --workpath (Join-Path $buildDir "ChessAssistant") `
    (Join-Path $projectDir "main.py")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller onedir build failed." }

Write-Host "`n=== Building onefile package (ChessAssistant_Single) ==="
$singleExe = Join-Path $distDir "ChessAssistant_Single.exe"
if (Test-Path -LiteralPath $singleExe) {
    Remove-Item -LiteralPath $singleExe -Force
}
& $python -m PyInstaller @common `
    --onefile `
    --name "ChessAssistant_Single" `
    --distpath $distDir `
    --workpath (Join-Path $buildDir "ChessAssistant_Single") `
    (Join-Path $projectDir "main.py")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller onefile build failed." }

$oneDirExe = Join-Path $distDir "ChessAssistant\ChessAssistant.exe"
if (-not (Test-Path -LiteralPath $oneDirExe)) { throw "Onedir exe not produced: $oneDirExe" }
if (-not (Test-Path -LiteralPath $singleExe)) { throw "Onefile exe not produced: $singleExe" }

# ---------------------------------------------------------------------------
# Package release archives
# ---------------------------------------------------------------------------
$releaseRoot = Join-Path $projectDir "release"
$releaseDir = Join-Path $releaseRoot $Version
if (Test-Path -LiteralPath $releaseDir) {
    Remove-Item -LiteralPath $releaseDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null

Copy-Item -LiteralPath (Join-Path $projectDir "README.md") `
    -Destination (Join-Path $distDir "ChessAssistant\README.md") -Force

$oneDirZip = Join-Path $releaseDir "ChessAssistant.zip"
Write-Host "`n=== Creating release\ChessAssistant.zip ==="
New-ZipArchive -ZipPath $oneDirZip -SourceDir $distDir -Entries @("ChessAssistant")

$stageDir = Join-Path $buildDir "single_stage"
if (Test-Path -LiteralPath $stageDir) {
    Remove-Item -LiteralPath $stageDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $stageDir | Out-Null
Copy-Item -LiteralPath $singleExe -Destination (Join-Path $stageDir "ChessAssistant_Single.exe") -Force
Copy-Item -LiteralPath (Join-Path $projectDir "README.md") -Destination (Join-Path $stageDir "README.md") -Force

$singleZip = Join-Path $releaseDir "ChessAssistant_Single.zip"
Write-Host "=== Creating release\ChessAssistant_Single.zip ==="
New-ZipArchive -ZipPath $singleZip -SourceDir $stageDir -Entries @("ChessAssistant_Single.exe", "README.md")

# SHA-256 summary next to the assets
$hashLines = Get-ChildItem -LiteralPath $releaseDir -File |
    Where-Object { $_.Name -ne "SHA256SUMS.txt" } |
    Sort-Object Name |
    ForEach-Object {
        $hash = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        "{0}  {1}" -f $hash, $_.Name
    }
$hashFile = Join-Path $releaseDir "SHA256SUMS.txt"
$hashLines | Set-Content -LiteralPath $hashFile -Encoding ASCII

Write-Host "`n=== Release artifacts ==="
Get-ChildItem -LiteralPath $releaseDir -File |
    ForEach-Object { "{0,12:N0}  {1}" -f $_.Length, $_.FullName }
Write-Host "`nSHA-256:"
$hashLines | ForEach-Object { Write-Host $_ }
Write-Host "`nDone. Upload the files in $releaseDir to GitHub Releases."
