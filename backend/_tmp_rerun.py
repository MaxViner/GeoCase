import json
import time
import uuid
from pathlib import Path

from app.core.pipeline import run_stage


JOB_ID = "3461ada6a79a4d4392ec7f2989dae817"
DATA = Path("data")
folder = DATA / JOB_ID
job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
stages = job["stages"]
options = job.get("options") or {}
run_id = uuid.uuid4().hex

STAGE_ORDER = [
    "visual_analysis",
    "place_profile",
    "location_evidence",
    "summary",
]


def progress(percent, message):
    print(f"[{percent:5.1f}%] {message}", flush=True)


results = {}
errors = {}

for stage in STAGE_ORDER:
    started = time.perf_counter()
    print(f"\n=== {stage} ===", flush=True)

    try:
        result = run_stage(
            stage,
            folder,
            run_id,
            options,
            stages,
            progress,
        )
        stages[stage] = {
            **(stages.get(stage) or {}),
            "status": "completed",
            "run_id": run_id,
            "result_run_id": run_id,
            "result": result,
            "error": None,
        }
        results[stage] = result
        print(
            f"--- {stage} ok in {time.perf_counter() - started:.1f}s",
            flush=True,
        )

    except Exception as exc:  # noqa: BLE001
        errors[stage] = f"{type(exc).__name__}: {exc}"
        print(f"--- {stage} FAILED: {errors[stage]}", flush=True)


visual = results.get("visual_analysis") or {}
place = results.get("place_profile") or {}
evidence = results.get("location_evidence") or {}
summary = results.get("summary") or {}

frames = visual.get("frames") or []
out = {
    "job_id": JOB_ID,
    "name": job.get("name"),
    "run_id": run_id,
    "errors": errors,
    "visual": {
        "frames": len(frames),
        "timestamps": [f.get("timestamp") for f in frames],
        "objects_by_frame": [
            {
                "t": f.get("timestamp"),
                "objects": [o.get("label") for o in (f.get("objects") or [])],
                "geo_clues": [c.get("label") for c in (f.get("geo_clues") or [])],
                "terrain": (f.get("frame_summary") or {}).get("dominant_terrain"),
                "summary": (f.get("frame_summary") or {}).get("summary_text"),
            }
            for f in frames
        ],
        "unique_geo_clues": [
            {
                "label": c.get("label"),
                "label_ru": c.get("label_ru"),
                "type": c.get("type"),
                "priority": c.get("match_priority"),
                "frame_count": c.get("frame_count"),
                "max_confidence": c.get("max_confidence"),
            }
            for c in (visual.get("unique_geo_clues") or [])
        ],
        "profile": {
            "season": (visual.get("profile") or {}).get("season"),
            "grass_color": (visual.get("profile") or {}).get("grass_color"),
            "tree_hints": (visual.get("profile") or {}).get("tree_hints"),
            "landscape": (visual.get("profile") or {}).get("landscape"),
        },
        "phenology": (visual.get("phenology") or {}).get("clue"),
    },
    "place": {
        "road_summary": (place.get("road") or {}).get("summary"),
    },
    "evidence": {
        "band": evidence.get("band"),
        "no_data_rationale": evidence.get("no_data_rationale"),
        "hypotheses": [
            {
                "id": h.get("id"),
                "statement": h.get("statement"),
                "bbox": h.get("bbox"),
                "band_label": h.get("band_label"),
                "confidence": h.get("confidence"),
                "support": h.get("support"),
                "next_check": h.get("next_check"),
                "hard_evidence": h.get("hard_evidence"),
            }
            for h in (evidence.get("hypotheses") or [])
        ],
    },
    "summary": {
        "overview": summary.get("overview"),
        "analytical_report": summary.get("analytical_report"),
        "location_clues": summary.get("location_clues"),
    },
}

out_path = DATA / f"_tmp_rerun_{JOB_ID}.json"
out_path.write_text(
    json.dumps(out, ensure_ascii=False, indent=2),
    encoding="utf-8",
)
print(f"\nwrote {out_path}", flush=True)
