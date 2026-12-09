# Start VeriShield for a demo. Double-click or run:  powershell -ExecutionPolicy Bypass -File run_demo.ps1
Set-Location $PSScriptRoot
$env:Path = 'C:\ghcup\bin;C:\cabal\bin;' + [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')

Write-Host "1/3 Checking local LLM (Ollama)..."
try { ollama list | Out-Null } catch { Write-Host "Start the Ollama app first." -ForegroundColor Yellow }

Write-Host "2/3 Building monitors + Shield (Ogma -> Copilot -> C)..."
.\.venv\Scripts\python.exe -m shield.build targets/liquid_mixer | Out-Null

Write-Host "3/3 Starting dashboard at http://localhost:8501 ..."
Start-Process "http://localhost:8501"
.\.venv\Scripts\streamlit.exe run dashboard/app.py --server.headless true --server.port 8501
