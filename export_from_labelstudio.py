#!/usr/bin/env python3
"""
Export Label Studio annotations back to YOLO .txt files.

Reads submitted annotations from Label Studio (project 5) and overwrites
the .txt files in the labels/ directory with the verified bounding boxes.

Usage:
    python3 export_from_labelstudio.py
    python3 export_from_labelstudio.py --dry-run   # preview without writing
"""

import argparse
import glob
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

DB_PATHS = [
    "~/.local/share/label-studio/label_studio.sqlite3",
    "~/label-studio/label_studio.sqlite3",
]
PROJECT_ID = 5


def find_db():
    for pattern in DB_PATHS:
        matches = glob.glob(os.path.expanduser(pattern))
        if matches:
            return matches[0]
    return None


def detect_classes(dataset_dir: Path) -> dict[str, int]:
    """Return {class_name: class_id} from the dataset directory."""
    classes_txt = dataset_dir / "classes.txt"
    if classes_txt.exists():
        names = [l.strip() for l in classes_txt.read_text().splitlines() if l.strip()]
        if names:
            return {n: i for i, n in enumerate(names)}

    for yaml_file in dataset_dir.glob("*.yaml"):
        try:
            import yaml
            data = yaml.safe_load(yaml_file.read_text())
        except ImportError:
            text = yaml_file.read_text()
            m = re.search(r"names\s*:\s*\[([^\]]+)\]", text)
            if m:
                names = [n.strip().strip("'\"") for n in m.group(1).split(",")]
                return {n: i for i, n in enumerate(names)}
            m = re.search(r"names\s*:\s*\n((?:\s+-\s+\S+\n?)+)", text)
            if m:
                names = [l.strip().lstrip("- ") for l in m.group(1).splitlines() if l.strip()]
                return {n: i for i, n in enumerate(names)}
            continue
        else:
            if isinstance(data, dict) and "names" in data:
                raw = data["names"]
                if isinstance(raw, list):
                    return {n: i for i, n in enumerate(raw)}
                if isinstance(raw, dict):
                    return {v: int(k) for k, v in raw.items()}

    det_json = dataset_dir / "detections.json"
    if det_json.exists():
        try:
            data = json.loads(det_json.read_text())
            names: dict[str, int] = {}
            for item in data:
                for det in item.get("detections", []):
                    names[det["class_name"]] = int(det["class_id"])
            if names:
                return names
        except Exception:
            pass

    return {}


def ls_result_to_yolo(result: list, class_map: dict[str, int]) -> list[str]:
    """Convert Label Studio result list to YOLO lines."""
    lines = []
    for item in result:
        if item.get("type") != "rectanglelabels":
            continue
        v = item["value"]
        labels = v.get("rectanglelabels", [])
        if not labels:
            continue
        class_name = labels[0]
        if class_name not in class_map:
            print(f"  WARNING: unknown class '{class_name}' — skipped")
            continue
        class_id = class_map[class_name]

        x = v["x"] / 100
        y = v["y"] / 100
        w = v["width"] / 100
        h = v["height"] / 100

        cx = x + w / 2
        cy = y + h / 2

        # Clamp to [0, 1]
        cx = max(0.0, min(1.0, cx))
        cy = max(0.0, min(1.0, cy))
        w  = max(0.0, min(1.0, w))
        h  = max(0.0, min(1.0, h))

        lines.append(f"{class_id} {cx:.6f} {cy:.6f} {w:.6f} {h:.6f}")
    return lines


def image_path_to_stem(image_url: str) -> str:
    """Extract filename stem from Label Studio image URL."""
    # /data/local-files/?d=/full/path/to/image.jpg
    m = re.search(r"\?d=(.+)$", image_url)
    path = m.group(1) if m else image_url
    return Path(path).stem


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true",
                        help="Print what would be written without touching files")
    args = parser.parse_args()

    dataset_dir = Path(__file__).parent.resolve()
    labels_dir = dataset_dir / "labels"

    db_path = find_db()
    if not db_path:
        print("ERROR: Label Studio database not found.")
        sys.exit(1)

    print(f"Dataset : {dataset_dir}")
    print(f"Labels  : {labels_dir}")
    print(f"Database: {db_path}")
    print()

    class_map = detect_classes(dataset_dir)
    if not class_map:
        print("WARNING: no class file found — class names won't map to IDs correctly.")
    else:
        print(f"Classes : {class_map}")
    print()

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    cur.execute(
        """SELECT tc.result, t.data
           FROM task_completion tc
           JOIN task t ON tc.task_id = t.id
           WHERE tc.project_id = ? AND tc.was_cancelled = 0""",
        (PROJECT_ID,),
    )
    rows = cur.fetchall()
    conn.close()

    if not rows:
        print("No submitted annotations found for this project.")
        print("Make sure you've clicked Submit on the tasks you want to export.")
        sys.exit(0)

    print(f"Found {len(rows)} submitted annotations.")
    if args.dry_run:
        print("DRY RUN — no files will be written.\n")

    written = 0
    skipped = 0
    empty = 0

    for result_json, data_json in rows:
        result = json.loads(result_json) if isinstance(result_json, str) else (result_json or [])
        data   = json.loads(data_json)   if isinstance(data_json, str)   else data_json

        stem = image_path_to_stem(data.get("image", ""))
        if not stem:
            skipped += 1
            continue

        lines = ls_result_to_yolo(result, class_map)
        label_file = labels_dir / f"{stem}.txt"

        if args.dry_run:
            print(f"  {label_file.name}: {len(lines)} boxes")
            continue

        label_file.write_text("\n".join(lines) + ("\n" if lines else ""))
        written += 1
        if not lines:
            empty += 1

    if not args.dry_run:
        print(f"\nExported : {written} files")
        if empty:
            print(f"Empty    : {empty} files (tasks with no boxes — normal if you deleted all boxes)")
        if skipped:
            print(f"Skipped  : {skipped} files (could not determine filename)")
        print(f"\nLabel files updated in: {labels_dir}")


if __name__ == "__main__":
    main()
