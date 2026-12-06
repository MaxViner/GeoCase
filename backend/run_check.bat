@echo off
cd /d D:\teamwok\video-service\backend
.venv\Scripts\python.exe -m py_compile app\services\geoInspectorService\hydro.py app\services\audioService\speech_claims.py app\services\visualAnalysisService\weakClues\hydro.py app\services\visualAnalysisService\weakClues\service.py app\services\visualAnalysisService\weakClues\site_clues.py app\services\mapLocalizationService\engine.py app\services\mapLocalizationService\inputs.py app\services\mapLocalizationService\stage.py app\core\engine\engine.py app\core\engine\conclusions\conclusions.py > check_out.txt 2>&1
echo EXIT:%ERRORLEVEL%>> check_out.txt
