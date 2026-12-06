@echo off
cd /d D:\teamwok\video-service\backend
.venv\Scripts\python.exe scripts\eval_visual_golden.py --job ef6a09b52e234759843fa5dbab41f8b8_fixed --golden tests\golden\5mp4_golden.json --write > golden_out.txt 2>&1
echo EXIT:%ERRORLEVEL%>> golden_out.txt
