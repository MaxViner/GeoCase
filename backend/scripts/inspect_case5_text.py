from __future__ import annotations

import json
from pathlib import Path

JOB = Path("data/ef6a09b52e234759843fa5dbab41f8b8/job.json")
job = json.loads(JOB.read_text(encoding="utf-8"))
stages = job.get("stages") or {}
for name in ("visual_analysis", "place_profile", "location_evidence", "summary", "location_prompt"):
    stage = stages.get(name) or {}
    print("=" * 30, name, stage.get("status"))
    print("error:", stage.get("error"))
    result = stage.get("result") or {}
    text = json.dumps(result, ensure_ascii=False)
    for needle in ("ширин", "30", "40", "река", "речк", "river", "water", "троп"):
        index = text.lower().find(needle.lower())
        if index >= 0:
            print(f"  [{needle}]", text[max(0, index - 180): index + 240].replace("\n", " "))
    for obs in stage.get("observations") or []:
        print("  obs:", json.dumps(obs, ensure_ascii=False)[:500])
print("=" * 30, "frames artifacts")
visual = (stages.get("visual_analysis") or {}).get("result") or {}
for frame in visual.get("frames") or []:
    print(frame.get("timestamp"), frame.get("artifact"))
