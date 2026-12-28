# Reset PostgreSQL 18 passwords (postgres, and jarvis if it exists).
# Temporarily allows passwordless login for 'postgres' from 127.0.0.1, then restores pg_hba.conf.
$ErrorActionPreference = 'Stop'

$id = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host 'Requesting administrator rights...'
    Start-Process -FilePath (Get-Process -Id $PID).Path -Verb RunAs -ArgumentList "-NoProfile -NoExit -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    return
}

$bin  = 'C:\Program Files\PostgreSQL\18\bin'
$data = 'C:\Program Files\PostgreSQL\18\data'
$hba  = Join-Path $data 'pg_hba.conf'
$bak  = "$hba.bak_reset"

if (Test-Path $bak) { throw "Backup already exists: $bak  (restore or delete it first)" }
Copy-Item $hba $bak
try {
    $lines = @('host all postgres 127.0.0.1/32 trust') + (Get-Content $bak)
    [IO.File]::WriteAllLines($hba, $lines)
    & "$bin\pg_ctl.exe" reload -D $data
    if ($LASTEXITCODE -ne 0) { throw 'reload failed' }
    Start-Sleep -Seconds 2

    Write-Host "`nNew password for 'postgres' (typing is hidden):"
    & "$bin\psql.exe" -U postgres -h 127.0.0.1 -d postgres -w -c '\password postgres'

    $hasJarvis = & "$bin\psql.exe" -U postgres -h 127.0.0.1 -d postgres -w -tAc "SELECT 1 FROM pg_roles WHERE rolname='jarvis'"
    if ($hasJarvis -eq '1') {
        Write-Host "`nNew password for 'jarvis':"
        & "$bin\psql.exe" -U postgres -h 127.0.0.1 -d postgres -w -c '\password jarvis'
    }
}
finally {
    Copy-Item $bak $hba -Force
    Remove-Item $bak
    & "$bin\pg_ctl.exe" reload -D $data
    Write-Host 'pg_hba.conf restored.'
}
