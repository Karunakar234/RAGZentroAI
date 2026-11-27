# Windows setup: run from the tutorials/ folder in PowerShell:  .\setup.ps1
# If scripts are blocked, run once:  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

$ErrorActionPreference = "Stop"
$model = if ($env:OLLAMA_MODEL) { $env:OLLAMA_MODEL } else { "qwen3:8b" }
$embed = if ($env:OLLAMA_EMBED_MODEL) { $env:OLLAMA_EMBED_MODEL } else { "nomic-embed-text" }

if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Write-Host "Ollama not found. Install it from https://ollama.com/download and re-run." -ForegroundColor Red
    exit 1
}

Write-Host "Pulling $model and $embed ..." -ForegroundColor Cyan
ollama pull $model
ollama pull $embed

Write-Host "Creating virtual environment in .venv ..." -ForegroundColor Cyan
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements-all.txt pytest

Write-Host ""
Write-Host "Done! Activate the environment with:  .\.venv\Scripts\Activate.ps1" -ForegroundColor Green
Write-Host "Then try:  python foundations\01_hello_ollama\main.py"
