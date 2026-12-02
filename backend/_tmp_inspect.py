import json
from pathlib import Path

DATA = Path("data")
out = {}

for job_path in sorted(DATA.glob("*/job.json")):
    job = json.loads(job_path.read_text(encoding="utf-8"))
    stages = job.get("stages") or {}

    def res(name):
        return (stages.get(name) or {}).get("result") or {}

    scenes = res("scenes")
    visual = res("visual_analysis")
    place = res("place_profile")
    evidence = res("location_evidence")
    summary = res("summary")

    frames = visual.get("frames") or []
    unique_objects = visual.get("unique_objects") or []
    scenes_list = scenes.get("scenes") or scenes.get("segments") or []

    out[job["id"]] = {
        "name": job.get("name"),
        "status": job.get("status"),
        "scenes_stage_status": (stages.get("scenes") or {}).get("status"),
        "scenes_count": len(scenes_list),
        "visual_stage_status": (stages.get("visual_analysis") or {}).get("status"),
        "frames_count": len(frames),
        "unique_objects": [
            {
                "label_ru": o.get("label_ru"),
                "frame_count": o.get("frame_count"),
                "max_area": o.get("max_area_percent"),
            }
            for o in unique_objects
        ],
        "geo_clue_labels": sorted({
            c.get("label")
            for f in frames
            for c in (f.get("geo_clues") or [])
        }),
        "place_status": (stages.get("place_profile") or {}).get("status"),
        "road_summary": (place.get("road") or {}).get("summary"),
        "evidence_status": (stages.get("location_evidence") or {}).get("status"),
        "hypotheses_count": len(evidence.get("hypotheses") or []),
        "hypothesis_statements": [
            h.get("statement") for h in (evidence.get("hypotheses") or [])
        ],
        "band": evidence.get("band"),
        "summary_status": (stages.get("summary") or {}).get("status"),
        "summary_overview": summary.get("overview"),
        "summary_has_report": bool(summary.get("analytical_report")),
        "summary_clue_labels": [
            c.get("label") for c in (summary.get("location_clues") or [])
        ],
    }

(DATA / "_tmp_inspect.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=2),
    encoding="utf-8",
)
print("ok")
