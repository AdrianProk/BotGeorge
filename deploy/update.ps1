# Get the newest George code from GitHub, rebuild the Docker image and restart him.
# Schedule it with Windows Task Scheduler, e.g. daily:
#   powershell.exe -ExecutionPolicy Bypass -File C:\path\to\BotGeorge\deploy\update.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
git pull --ff-only
if ($LASTEXITCODE -ne 0) { throw "git pull failed" }
docker compose up -d --build
docker image prune -f
