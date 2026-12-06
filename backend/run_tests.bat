@echo off
cd /d D:\teamwok\video-service\backend
.venv\Scripts\python.exe -m pytest -q > pytest_out.txt 2>&1
echo EXIT:%ERRORLEVEL%>> pytest_out.txt
