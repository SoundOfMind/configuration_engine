$ErrorActionPreference = "Stop"

Write-Host ""
Write-Host "Configuration Engine Installer" -ForegroundColor Cyan
Write-Host "================================" -ForegroundColor Cyan
Write-Host ""

# Check Git
$gitCommand = Get-Command git -ErrorAction SilentlyContinue

if ($null -eq $gitCommand) {
    Write-Host "Git was not found." -ForegroundColor Yellow
    Write-Host "Install Git for Windows and run this installer again." -ForegroundColor Yellow
    Write-Host ""
    Read-Host "Press Enter to close"
    exit 1
}

Write-Host "Git:    $($gitCommand.Source)" -ForegroundColor Green

# Find a working Python installation.
# Try python first, then the Windows Python Launcher (py).
$pythonExecutable = $null
$pythonVersionOutput = $null
$pythonMajor = 0
$pythonMinor = 0

foreach ($commandName in @("python", "py")) {
    $candidate = Get-Command $commandName -ErrorAction SilentlyContinue

    if ($null -eq $candidate) {
        continue
    }

    # Windows PowerShell 5.1 can treat native stderr as a terminating
    # error when ErrorActionPreference is Stop. Temporarily allow it.
    $previousErrorActionPreference = $ErrorActionPreference

    try {
        $ErrorActionPreference = "Continue"
        $versionOutput = & $candidate.Source --version 2>&1
        $exitCode = $LASTEXITCODE
    }
    catch {
        $exitCode = 1
        $versionOutput = $_.Exception.Message
    }
    finally {
        $ErrorActionPreference = $previousErrorActionPreference
    }

    $versionText = ($versionOutput | Out-String).Trim()

    if (
        ($exitCode -eq 0) -and
        ($versionText -match "^Python\s+(\d+)\.(\d+)")
    ) {
        $candidateMajor = [int]$Matches[1]
        $candidateMinor = [int]$Matches[2]

        if (
            ($candidateMajor -gt 3) -or
            (($candidateMajor -eq 3) -and ($candidateMinor -ge 14))
        ) {
            $pythonExecutable = $candidate.Source
            $pythonVersionOutput = $versionText
            $pythonMajor = $candidateMajor
            $pythonMinor = $candidateMinor
            break
        }
    }
}

if ($null -eq $pythonExecutable) {
    Write-Host "Python 3.14 or newer was not found." -ForegroundColor Yellow
    Write-Host "Install Python and run this installer again." -ForegroundColor Yellow
    Write-Host ""
    Read-Host "Press Enter to close"
    exit 1
}

Write-Host "Python: $pythonVersionOutput" -ForegroundColor Green

if (($pythonMajor -lt 3) -or (($pythonMajor -eq 3) -and ($pythonMinor -lt 14))) {
    Write-Host "Configuration Engine requires Python 3.14 or newer." -ForegroundColor Yellow
    Write-Host "Installed version: $pythonVersionOutput" -ForegroundColor Yellow
    Write-Host ""
    Read-Host "Press Enter to close"
    exit 1
}

Write-Host ""
Write-Host "Prerequisite check passed." -ForegroundColor Green
Write-Host ""

$installParent = (Get-Location).Path

Write-Host ""
Write-Host "Installation parent:"
Write-Host "  $installParent"
Write-Host ""

if (-not (Test-Path -LiteralPath $installParent)) {
    Write-Host "Directory does not exist. Creating it..."
    New-Item -ItemType Directory -Path $installParent -Force | Out-Null
}

if (-not (Test-Path -LiteralPath $installParent -PathType Container)) {
    throw "The installation path is not a directory: $installParent"
}

$repositoryPath = Join-Path $installParent "configuration_engine"

if (Test-Path -LiteralPath $repositoryPath) {
    throw "The target directory already exists: $repositoryPath"
}

Write-Host "Target repository:"
Write-Host "  $repositoryPath"
Write-Host ""
Write-Host "Installation location is ready."

Write-Host ""
Write-Host "Cloning Configuration Engine..."
git clone https://github.com/SoundOfMind/configuration_engine.git $repositoryPath

if ($LASTEXITCODE -ne 0) {
    throw "Failed to clone the Configuration Engine repository."
}

Set-Location $repositoryPath

Write-Host ""
Write-Host "Creating Python virtual environment..."
& $pythonExecutable -m venv .venv

if ($LASTEXITCODE -ne 0) {
    throw "Failed to create the Python virtual environment."
}

Write-Host "Virtual environment created."

Write-Host ""
Write-Host "Installing Configuration Engine..."
& ".\.venv\Scripts\python.exe" -m pip install -e "."

if ($LASTEXITCODE -ne 0) {
    throw "Failed to install Configuration Engine."
}

Write-Host ""
Write-Host "Configuration Engine installed successfully." -ForegroundColor Green
Write-Host ""

& ".\install_ce.ps1"

if ($LASTEXITCODE -ne 0) {
    throw "Failed to create the Configuration Engine Desktop shortcut."
}
