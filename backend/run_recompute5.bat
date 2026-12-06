@echo off
cd /d D:\teamwok\video-service\backend
.venv\Scripts\python.exe scripts\recompute_stages.py --job ef6a09b52e234759843fa5dbab41f8b8 --stages visual_analysis,location_evidence,summary,map_localization --out job_fixed.json > recompute5_out.txt 2>&1
echo EXIT:%ERRORLEVEL%>> recompute5_out.txt
