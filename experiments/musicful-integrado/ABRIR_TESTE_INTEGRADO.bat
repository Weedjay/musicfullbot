@echo off
setlocal
cd /d "%~dp0"
set "MUSICFULL_TRIAL_PY=%~dp0..\..\.venv-local\Scripts\pythonw.exe"
if not exist "%MUSICFULL_TRIAL_PY%" (
  echo Python do projeto nao foi encontrado. Abra este teste com o Python do MusicFull.
  pause
  exit /b 1
)
start "MusicFull Bot - Teste integrado" /D "%~dp0" "%MUSICFULL_TRIAL_PY%" "%~dp0abrir_teste.py"
endlocal
