@echo off
rem Frontend GeoCase: vite dev-сервер на 5173 с прокси /api на backend.
rem Вызывается из start.bat, но можно запускать и отдельно.
chcp 65001 >nul
title GeoCase Frontend

set "FRONTEND=%~dp0..\frontend"

cd /d "%FRONTEND%"

if exist "%FRONTEND%\node_modules" goto dev
echo Нет node_modules - ставлю зависимости...
call npm install

:dev
echo Запуск frontend: npm run dev
echo Адрес: http://localhost:5173
echo Остановка - закрыть это окно.
echo.
call npm run dev
echo.
echo Frontend остановлен.
pause
