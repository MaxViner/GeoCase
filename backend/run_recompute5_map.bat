@echo off
cd /d D:\teamwok\video-service\backend
.venv\Scripts\python.exe scripts\recompute_stages.py --job ef6a09b52e234759843fa5dbab41f8b8 --in job_fixed.json --stages map_localization --out job_fixed.json > recompute5_map_out.txt 2>&1
echo EXIT:%ERRORLEVEL%>> recompute5_map_out.txt
