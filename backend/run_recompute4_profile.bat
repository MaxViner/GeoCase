@echo off
cd /d D:\teamwok\video-service\backend
.venv\Scripts\python.exe scripts\recompute_stages.py --job 7f32c8426951421a8a23ae7fa65b3036 --in job_fixed.json --stages place_profile,location_evidence,summary,map_localization --out job_fixed.json --no-network > recompute4_profile_out.txt 2>&1
echo EXIT:%ERRORLEVEL%>> recompute4_profile_out.txt
