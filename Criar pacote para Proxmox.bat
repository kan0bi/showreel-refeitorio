@echo off
title SHOWREEL REFEITORIO - criar pacote para o Proxmox
cd /d "%~dp0"
if not exist dist mkdir dist
tar -czf "dist\showreel-refeitorio.tar.gz" --exclude .venv --exclude data --exclude data-demo --exclude shots --exclude dist --exclude .env --exclude __pycache__ --exclude "*.bat" --exclude "*.pyc" .
if errorlevel 1 (echo. & echo Erro ao criar o pacote. & pause & exit /b 1)
copy /y "instalar-proxmox.sh" "dist\instalar-proxmox.sh" >nul
echo.
echo ============================================================
echo  Pacote criado na pasta dist:
echo     showreel-refeitorio.tar.gz   e   instalar-proxmox.sh
echo ============================================================
echo  Para instalar SEM GitHub:
echo  1. Copie os dois ficheiros para /root/ do Proxmox (WinSCP), ou no PowerShell:
echo       scp dist\* root@IP-DO-PROXMOX:/root/
echo  2. No Proxmox (no - Shell), escreva:
echo       cd /root ^&^& bash instalar-proxmox.sh
echo.
echo  Com GitHub: publique o conteudo desta pasta num repositorio publico
echo  e use o comando de uma linha indicado no README (seccao 3.0).
echo ============================================================
echo.
explorer dist
pause