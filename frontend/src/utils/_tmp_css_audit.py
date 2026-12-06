"""Проверяет, какие CSS-классы из JSX не имеют определений в CSS."""
import pathlib
import re

SRC = pathlib.Path("src")


def walk(ext):
    out = []
    for p in SRC.rglob(ext):
        if "node_modules" in p.parts or "dist" in p.parts:
            continue
        out.append(p)
    return out


CSS_FILES = walk("*.css")
JSX_FILES = walk("*.jsx")

css_text = "\n".join(
    p.read_text(encoding="utf-8", errors="ignore") for p in CSS_FILES
)

defined = set(re.findall(r"\.([A-Za-z][\w-]*)", css_text))

TARGETS = [
    "profile-grid", "insight-block", "clue-card", "clue-cards",
    "analysis-tabs", "analysis-tab", "analysis-tab-body",
    "trajectory-preview", "bev-image", "analysis-panel",
    "map-search-panel", "footer-nav", "leaflet-container",
    "leaflet-control-layers", "leaflet-popup-content",
]

print("=== статус классов ===")
for name in TARGETS:
    print(("MISSING " if name not in defined else "ok      ") + name)

print()
print("=== кто использует ===")
for name in TARGETS:
    users = []
    for p in JSX_FILES:
        text = p.read_text(encoding="utf-8", errors="ignore")
        if re.search(r'["`\s]' + re.escape(name) + r'["`\s]', text):
            users.append(p.as_posix())
    if users:
        print(f"{name}: {', '.join(users[:5])}")

print()
print("=== CSS-файлы src ===")
for p in sorted(CSS_FILES):
    print(" ", p.as_posix())
