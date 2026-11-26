@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv-local\Scripts\python.exe" py -3.12 -m venv .venv-local
if errorlevel 1 goto erro
".venv-local\Scripts\python.exe" -m pip install -r requirements-lock.txt
if errorlevel 1 goto erro
echo Instalacao concluida. O navegador Brave deve estar instalado.
pause
exit /b 0
:erro
echo Falha. Use Python 3.12 com o Python Launcher e um ambiente criado neste computador.
pause
exit /b 1
