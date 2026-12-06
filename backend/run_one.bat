@echo off
cd /d D:\teamwok\video-service\backend
.venv\Scripts\python.exe -m pytest -q tests\test_hydro_channel.py > one_out.txt 2>&1
echo EXIT:%ERRORLEVEL%>> one_out.txt
