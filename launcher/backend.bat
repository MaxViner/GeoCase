@echo off
rem Backend GeoCase: FastAPI + uvicorn на 127.0.0.1:8000.
rem Вызывается из start.bat, но можно запускать и отдельно.
chcp 65001 >nul
title GeoCase Backend

set "BACKEND=%~dp0..\backend"
set "PYTHON=%BACKEND%\.venv\Scripts\python.exe"

if exist "%PYTHON%" goto run

echo [ошибка] Нет виртуального окружения:
echo          %PYTHON%
echo.
echo Соберите его так:
echo          cd /d "%BACKEND%"
echo          python -m venv .venv
echo          .venv\Scripts\pip install -r requirements.txt
echo.
pause
exit /b 1

:run
cd /d "%BACKEND%"
echo Запуск backend: python -m app.main
echo Остановка - закрыть это окно.
echo.
"%PYTHON%" -m app.main
echo.
echo Backend остановлен.
pause
