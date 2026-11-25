@echo off
title Runeforge
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python no encontrado. Instalalo con:  winget install -e --id Python.Python.3.12
  pause
  exit /b 1
)
python main.py
if errorlevel 1 pause
