$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$DevHive = Join-Path $Root "DevHiveMain"
$Python = Join-Path $DevHive "backend\.venv\Scripts\python.exe"

if (-not (Test-Path $Python)) {
  throw "Virtualenv Python not found at $Python"
}

$env:PYTHONPATH = "$DevHive;$DevHive\shared;$DevHive\backend"
$procs = @()

$services = @(
  @{ Name = "identity";        App = "services.identity.app:app";        Port = 8001 },
  @{ Name = "indexer";         App = "services.indexer.app:app";         Port = 8002 },
  @{ Name = "timeline";        App = "services.timeline.app:app";        Port = 8003 },
  @{ Name = "ai_orchestrator"; App = "services.ai_orchestrator.app:app"; Port = 8004 },
  @{ Name = "gateway";         App = "services.gateway.app:app";         Port = 8000 }
)

Write-Host "Starting DevHive Microservice Mesh (:8000 Gateway + :8001-:8004 Services)..."
try {
  foreach ($svc in $services) {
    $args = @("-m", "uvicorn", $svc.App, "--host", "127.0.0.1", "--port", "$($svc.Port)")
    $p = Start-Process -FilePath $Python -ArgumentList $args -WorkingDirectory $DevHive -PassThru -NoNewWindow
    $procs += $p
    Write-Host "  Started $($svc.Name) on http://127.0.0.1:$($svc.Port) (PID $($p.Id))"
  }

  Push-Location (Join-Path $DevHive "frontend")
  npm run dev -- --port 3000
}
finally {
  Write-Host "Stopping DevHive Microservices..."
  foreach ($p in $procs) {
    if ($p -and -not $p.HasExited) {
      Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
    }
  }
}
