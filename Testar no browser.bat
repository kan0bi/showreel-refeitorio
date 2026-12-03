@echo off
title SHOWREEL REFEITORIO - modo de teste
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo A preparar o ambiente pela primeira vez. Pode demorar 1 a 2 minutos...
  python -m venv .venv || (echo Instale o Python 3.12 de https://www.python.org e tente de novo. & pause & exit /b 1)
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || (pause & exit /b 1)
)
".venv\Scripts\python.exe" main.py --demo
pause