@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo ==== Menage du serveur Discord (FlyDeals) ====
echo.
echo Ecris les mots a chercher dans les NOMS de salons, separes par des espaces.
echo Exemple : nike fnac aboutyou louis
echo (3 lettres minimum par mot. Les salons FlyDeals et les archives sont proteges.)
echo.
set /p MOTS=Mots a chercher :
if "%MOTS%"=="" (
  echo Rien saisi, j'arrete.
  pause
  exit /b 0
)

set ARGS=
for %%m in (%MOTS%) do set ARGS=!ARGS! --match %%m

echo.
echo ---- SIMULATION : rien n'est supprime, je te montre juste la liste ----
".venv\Scripts\python.exe" -m flightbot delete-channels !ARGS! --empty-categories
echo.
set /p OK=Supprimer ces salons POUR DE VRAI ? Tape OUI (sinon appuie sur Entree) :
if /i not "%OK%"=="OUI" (
  echo Annule : rien n'a ete supprime.
  pause
  exit /b 0
)

echo.
".venv\Scripts\python.exe" -m flightbot delete-channels !ARGS! --empty-categories --yes
echo.
pause
