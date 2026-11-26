@echo off
setlocal
cd /d "%~dp0"
set "MUSICFULL_PYTHON=.venv\Scripts\python.exe"
if exist ".venv-local\Scripts\python.exe" set "MUSICFULL_PYTHON=.venv-local\Scripts\python.exe"
"%MUSICFULL_PYTHON%" -m PyInstaller --noconfirm MusicFullBotFast.spec
if errorlevel 1 goto erro
echo Versao portatil gerada: dist\MusicFullBot-Rapido\MusicFullBot.exe
echo Copie a pasta inteira, incluindo _internal.
pause
exit /b 0
:erro
echo Falha ao gerar a versao portatil.
pause
exit /b 1
