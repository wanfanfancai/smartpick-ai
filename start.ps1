param([switch]$DemoAuth)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (!(Test-Path '.venv/Scripts/python.exe')) {
    python -m venv .venv
    if ($LASTEXITCODE) { throw 'Virtual environment creation failed.' }
}
$stamp = '.venv/requirements.sha256'
$hash = (Get-FileHash -LiteralPath backend/requirements.txt).Hash
if (!(Test-Path $stamp) -or (Get-Content $stamp) -ne $hash) {
    & .venv/Scripts/python.exe -m pip install -r backend/requirements.txt
    if ($LASTEXITCODE) { throw 'Dependency installation failed.' }
    Set-Content -LiteralPath $stamp -Value $hash
}
$latest = Get-ChildItem -Path frontend/src,frontend/index.html,frontend/package-lock.json,frontend/vite.config.js,frontend/tsconfig.json,frontend/package.json -File -Recurse | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (!(Test-Path 'frontend/dist/index.html') -or (Get-Item 'frontend/dist/index.html').LastWriteTime -lt $latest.LastWriteTime) {
    npm.cmd --prefix frontend ci
    if ($LASTEXITCODE) { throw 'npm ci failed.' }
    npm.cmd --prefix frontend run build
    if ($LASTEXITCODE) { throw 'Production build failed.' }
}
if ($DemoAuth) { $env:SMARTPICK_DEMO_AUTH = "1" }
& .venv/Scripts/python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765 --no-access-log

