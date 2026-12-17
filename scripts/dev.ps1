param(
  [ValidateSet("up", "down", "status", "gate1", "gate2", "gate3")]
  [string]$Command = "status"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PyExe = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"
$PytestExe = Join-Path $RepoRoot "backend\.venv\Scripts\pytest.exe"
$WslDistro = "streetlight-dev"

function Assert-LastExit([string]$Step) {
  if ($LASTEXITCODE -ne 0) {
    throw "Step failed ($Step) with exit code $LASTEXITCODE"
  }
}

function Start-Infra {
  Write-Host "[Streetlight.nyc] Starting isolated PostGIS 16 + S3 Object Store in WSL2 ($WslDistro)..."
  # Keep WSL2 distro alive in a detached background windowless process so Windows 8s idle timer doesn't stop it
  $keepAlive = Get-CimInstance Win32_Process -Filter "Name = 'wsl.exe'" | Where-Object { $_.CommandLine -match "$WslDistro.*sleep infinity" }
  if (-not $keepAlive) {
    Start-Process -FilePath "wsl.exe" -ArgumentList @("-d", $WslDistro, "-u", "root", "--", "sleep", "infinity") -WindowStyle Hidden | Out-Null
    Start-Sleep -Seconds 1
  }

  $shWinPath = Join-Path $PSScriptRoot "start_wsl_infra.sh"
  $raw = [System.IO.File]::ReadAllText($shWinPath) -replace "`r`n", "`n"
  [System.IO.File]::WriteAllText($shWinPath, $raw, (New-Object System.Text.UTF8Encoding($false)))
  wsl -d $WslDistro -u root -- bash /mnt/e/Gemini/GG/streetlight-nyc/scripts/start_wsl_infra.sh
  Assert-LastExit "Start-Infra"
}

function Stop-Infra {
  Write-Host "[Streetlight.nyc] Stopping $WslDistro WSL2 instance (0 MB idle RAM)..."
  Get-CimInstance Win32_Process -Filter "Name = 'wsl.exe'" | Where-Object { $_.CommandLine -match "$WslDistro.*sleep infinity" } | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
  }
  wsl --terminate $WslDistro
}

switch ($Command) {
  "up" {
    Start-Infra
    $env:ENV = "development"
    $env:ALLOW_DEV_MAGIC_TOKEN = "true"
    $env:DATABASE_URL = "postgresql://streetlight:streetlight@127.0.0.1:5432/streetlight"
    & $PyExe -c "import sys; sys.path.insert(0, r'$RepoRoot\backend'); from app.db import run_migrations; print('Migrations:', run_migrations())"
    Assert-LastExit "run_migrations"
  }
  "down" {
    Stop-Infra
  }
  "status" {
    wsl -l -v
  }
  "gate1" {
    Start-Infra
    $env:ENV = "development"
    $env:ALLOW_DEV_MAGIC_TOKEN = "true"
    $env:DATABASE_URL = "postgresql://streetlight:streetlight@127.0.0.1:5432/streetlight"
    & $PyExe -c "import sys; sys.path.insert(0, r'$RepoRoot\backend'); from app.db import run_migrations; run_migrations()"
    Assert-LastExit "run_migrations"
    Push-Location (Join-Path $RepoRoot "backend")
    try {
      Write-Host "--- Gate 1 Run #1 (Fixture Sync) ---"
      $run1Lines = & $PyExe -m etl.sync_socrata --fixture
      Assert-LastExit "sync_socrata run #1"
      $run1 = ($run1Lines | Out-String).Trim()
      Write-Host $run1

      Write-Host "--- Gate 1 Run #2 (Idempotency Check) ---"
      $run2Lines = & $PyExe -m etl.sync_socrata --fixture
      Assert-LastExit "sync_socrata run #2"
      $run2 = ($run2Lines | Out-String).Trim()
      Write-Host $run2

      if ([string]::IsNullOrWhiteSpace($run1) -or ($run1 -ne $run2)) {
        throw "Gate 1 FAILED: Socrata ETL output mismatch or empty!"
      }

      Write-Host "--- Gate 1 ASP Run #1 (Fixture Sync) ---"
      $asp1Lines = & $PyExe -m etl.sync_asp --fixture
      Assert-LastExit "sync_asp run #1"
      $asp1 = ($asp1Lines | Out-String).Trim()
      Write-Host $asp1

      Write-Host "--- Gate 1 ASP Run #2 (Idempotency Check) ---"
      $asp2Lines = & $PyExe -m etl.sync_asp --fixture
      Assert-LastExit "sync_asp run #2"
      $asp2 = ($asp2Lines | Out-String).Trim()
      Write-Host $asp2

      if ([string]::IsNullOrWhiteSpace($asp1) -or ($asp1 -ne $asp2)) {
        throw "Gate 1 FAILED: ASP ETL output mismatch or empty!"
      }
      Write-Host "GATE 1 PASSED: Identical Transit & ASP canonical_assets counts across repeated runs."
    } finally {
      Pop-Location
    }
  }
  "gate2" {
    Start-Infra
    $env:ENV = "test"
    $env:ALLOW_DEV_MAGIC_TOKEN = "true"
    $env:DATABASE_URL = "postgresql://streetlight:streetlight@127.0.0.1:5432/streetlight"
    $env:MTA_OUTAGE_FEED_URL = "fixture"
    $env:SWEEP_NYC_FEED_URL = "fixture"
    $env:S3_ENDPOINT_URL = "http://127.0.0.1:9000"
    $env:S3_PRESIGN_PUBLIC_ENDPOINT = "http://127.0.0.1:9000"
    Push-Location (Join-Path $RepoRoot "backend")
    try {
      & $PytestExe -v
      Assert-LastExit "pytest Gate 2"
    } finally {
      Pop-Location
    }
  }
  "gate3" {
    Start-Infra
    $env:ENV = "development"
    $env:ALLOW_DEV_MAGIC_TOKEN = "true"
    $env:DATABASE_URL = "postgresql://streetlight:streetlight@127.0.0.1:5432/streetlight"
    $env:SWEEP_NYC_FEED_URL = "fixture"
    & $PyExe -c "import sys, psycopg; sys.path.insert(0, r'$RepoRoot\backend'); from app.db import run_migrations; from etl.sync_socrata import run_sync; from etl.sync_asp import run_asp_sync; run_migrations(); run_sync(r'postgresql://streetlight:streetlight@127.0.0.1:5432/streetlight', use_fixture=True); run_asp_sync(r'postgresql://streetlight:streetlight@127.0.0.1:5432/streetlight', use_fixture=True); conn = psycopg.connect(r'postgresql://streetlight:streetlight@127.0.0.1:5432/streetlight'); conn.execute('TRUNCATE asset_state_history, verification_votes, review_assignments, submissions, auth_magic_tokens, auth_webauthn_challenges, users RESTART IDENTITY CASCADE; UPDATE canonical_assets SET verified_state = jsonb_build_object(), last_verified_at = NULL;'); conn.commit(); conn.close()"
    Assert-LastExit "gate3 db fixture reset"
    Push-Location (Join-Path $RepoRoot "web")
    try {
      $env:NEXT_PUBLIC_API_BASE_URL = "http://localhost:8000/api/v1"
      npm.cmd run build
      Assert-LastExit "next build"
      npx.cmd playwright test
      Assert-LastExit "playwright Gate 3"
    } finally {
      Pop-Location
    }
  }
}
