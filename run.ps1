# Локальный запуск в Windows (из этой папки).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$py = Join-Path $PSScriptRoot "venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "Создаю venv и устанавливаю зависимости..."
    python -m venv venv
    if ($LASTEXITCODE -ne 0) { throw "python -m venv failed" }
    & "$PSScriptRoot\venv\Scripts\pip.exe" install --no-cache-dir -r "$PSScriptRoot\requirements.txt"
}

if (-not (Test-Path "$PSScriptRoot\.env")) {
    Write-Host "ОШИБКА: нет файла .env — скопируйте .env.example в .env и заполните ключи."
    exit 1
}

$env:PYTHONUTF8 = "1"
& $py "$PSScriptRoot\news_bot.py"
