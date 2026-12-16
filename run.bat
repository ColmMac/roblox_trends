@echo off
setlocal
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 (
    echo uv is not installed. Install it from https://docs.astral.sh/uv/getting-started/installation/
    exit /b 1
)
uv run python run.py %*
exit /b %errorlevel%
