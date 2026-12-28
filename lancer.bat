@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Scraper d'offres d'emploi

set "PY="
where py >nul 2>nul && py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PY=python"
if not defined PY (
    echo.
    echo  Python 3.11 ou plus recent est necessaire.
    echo  1. Telechargez-le sur https://www.python.org/downloads/
    echo  2. Pendant l'installation, cochez "Add python.exe to PATH".
    echo  3. Relancez ce fichier.
    echo.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Premiere utilisation : installation, une minute environ...
    %PY% -m venv .venv || goto echec
)
fc /b requirements.txt ".venv\installe.txt" >nul 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --quiet -r requirements.txt || goto echec
    copy /y requirements.txt ".venv\installe.txt" >nul
)

".venv\Scripts\python.exe" -m app %*
set "CODE=%errorlevel%"
rem Sans option (double-clic), garder la fenetre ouverte pour lire le message.
if not "%CODE%"=="0" if "%~1"=="" pause
exit /b %CODE%

:echec
echo.
echo  L'installation a echoue. Verifiez la connexion internet, puis relancez ce fichier.
echo.
pause
exit /b 1
