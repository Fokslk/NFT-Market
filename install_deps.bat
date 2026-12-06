@echo off
cd /d "%~dp0"
echo Installing dependencies for tdata (Python 3.14 compatible)...
python -m pip install --upgrade pip
python -m pip install telethon customtkinter Pillow PyQt5 TgCryptoX
python -m pip install opentele --no-deps
python -c "from opentele.td import TDesktop; print('OK: opentele ready')"
if errorlevel 1 (
    echo.
    echo Install failed. Use Python 3.11-3.12 or install Visual C++ Build Tools.
    pause
    exit /b 1
)
echo Done.
pause
