from __future__ import annotations

import json
from pathlib import Path

JOB = Path("data/ef6a09b52e234759843fa5dbab41f8b8/job.json")
job = json.loads(JOB.read_text(encoding="utf-8"))
print(job.get("name"), job.get("status"), job.get("id"))
stages = job.get("stages") or {}
print("stages:", {k: (v or {}).get("status") for k, v in stages.items()})
visual = (stages.get("visual_analysis") or {}).get("result") or {}
print("frames", len(visual.get("frames") or []))
print("landmarks", json.dumps(visual.get("landmarks"), ensure_ascii=False)[:1500])
print("speech_claims", json.dumps(visual.get("speech_claims"), ensure_ascii=False)[:800])
print("phenology", json.dumps(visual.get("phenology"), ensure_ascii=False)[:800])
print("clues")
for c in visual.get("unique_geo_clues") or []:
    print(
        c.get("label"),
        c.get("type"),
        "bbox",
        c.get("best_bbox"),
        "poly",
        bool(c.get("best_polygon")),
        "conf",
        c.get("max_confidence"),
        "t",
        c.get("best_timestamp"),
        "frames",
        c.get("frame_count"),
    )
print("water frames")
for f in visual.get("frames") or []:
    labels = [o.get("label") for o in f.get("objects") or []]
    if any(lbl in ("water", "river", "lake", "sea") for lbl in labels):
        print(f.get("timestamp"), labels, f.get("metrics"), f.get("artifact"))
print("speech")
speech = (stages.get("speech") or {}).get("result") or {}
for s in speech.get("segments") or []:
    print(s.get("start"), s.get("text"))
print("hypotheses")
loc = (stages.get("location_evidence") or {}).get("result") or {}
dossier = loc.get("dossier") or {}
for h in dossier.get("hypotheses") or []:
    print(h.get("confidence"), h.get("label"), h.get("title"), h.get("support"))
print("map_area")
print(json.dumps((stages.get("map_area") or {}).get("result") or {}, ensure_ascii=False)[:2500])
