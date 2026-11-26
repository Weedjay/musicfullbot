@echo off
cd /d "%~dp0"
if exist ".venv-local\Scripts\python.exe" (
  ".venv-local\Scripts\python.exe" main.py
  if errorlevel 1 pause
  exit /b
)
if not exist ".venv\Scripts\python.exe" (
  echo Execute INSTALAR_DEPENDENCIAS.bat primeiro.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" main.py
if errorlevel 1 pause
