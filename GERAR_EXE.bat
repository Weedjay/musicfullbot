@echo off
cd /d "%~dp0"
set "MUSICFULL_PYTHON=.venv\Scripts\python.exe"
if exist ".venv-local\Scripts\python.exe" set "MUSICFULL_PYTHON=.venv-local\Scripts\python.exe"
"%MUSICFULL_PYTHON%" -m PyInstaller --noconfirm MusicFullBot.spec
if errorlevel 1 goto erro
echo Executavel unico gerado: dist\MusicFullBot.exe.
pause
exit /b 0
:erro
echo Falha ao gerar EXE.
pause
exit /b 1
