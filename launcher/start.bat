@echo off
rem GeoCase - одна кнопка: backend + frontend + браузер.
rem Запускаются только те сервисы, которых ещё нет, поэтому повторное
rem нажатие безопасно и не плодит дубликаты uvicorn/vite.
chcp 65001 >nul
title GeoCase Launcher

set "BACKEND_URL=http://127.0.0.1:8000"
set "FRONTEND_URL=http://localhost:5173"
set "PYTHON=%~dp0..\backend\.venv\Scripts\python.exe"

echo ============================================
echo   GeoCase - запуск сервиса
echo ============================================
echo.

rem ───────────────────────── backend ─────────────────────────
call :port_busy 8000
if errorlevel 1 goto backend_start
echo [backend ]  уже работает на 8000 - пропускаю
goto frontend

:backend_start
if not exist "%PYTHON%" goto no_python
echo [backend ]  стартую: %BACKEND_URL%
start "GeoCase Backend" "%~dp0backend.bat"

:frontend
rem ───────────────────────── frontend ────────────────────────
call :port_busy 5173
if errorlevel 1 goto frontend_start
echo [frontend]  уже работает на 5173 - пропускаю
goto wait

:frontend_start
echo [frontend]  стартую: %FRONTEND_URL%
start "GeoCase Frontend" "%~dp0frontend.bat"

:wait
rem ───────────────────── ожидание backend ────────────────────
echo.
where curl >nul 2>nul
if errorlevel 1 goto open_nocheck
echo Жду готовности backend (до 90 секунд)...
set "TRIES=0"

:wait_loop
set /a TRIES=TRIES+1
curl -s -o nul --max-time 3 %BACKEND_URL%/health
if not errorlevel 1 goto ready
if %TRIES% LSS 90 goto wait_sleep
goto timeout

:wait_sleep
ping -n 2 127.0.0.1 >nul
goto wait_loop

:ready
echo [backend ]  готов, health OK за %TRIES% с
goto open

:open_nocheck
echo curl недоступен - открываю браузер без проверки health.
ping -n 11 127.0.0.1 >nul

:open
rem ───────────────────────── браузер ────────────────────────
echo.
echo Открываю %FRONTEND_URL%
start "" "%FRONTEND_URL%"
echo.
echo Готово. Логи - в окнах "GeoCase Backend" и "GeoCase Frontend".
echo Серверы остановятся, если закрыть эти окна.
ping -n 9 127.0.0.1 >nul
exit /b 0

:timeout
echo.
echo [backend ]  НЕ ответил на %BACKEND_URL%/health за 90 секунд.
echo             Причина - в окне "GeoCase Backend".
echo.
pause
exit /b 1

:no_python
echo.
echo [ошибка]    Нет виртуального окружения:
echo             %PYTHON%
echo             Запустите launcher\backend.bat - он подскажет команды.
echo.
pause
exit /b 1

rem ──────────────────────── подпрограммы ─────────────────────
rem :port_busy <порт> - код возврата 0, если порт кто-то слушает.
:port_busy
netstat -ano | findstr /I "LISTENING" | findstr /C:":%~1 " >nul
exit /b %ERRORLEVEL%
