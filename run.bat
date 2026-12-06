@echo off
cd /d "%~dp0"
python -m pip install telethon customtkinter Pillow PyQt5 TgCryptoX -q
python -m pip install opentele --no-deps -q
python app.py
pause
