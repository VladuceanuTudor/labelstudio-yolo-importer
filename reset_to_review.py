#!/usr/bin/env python3
"""
Reset Label Studio project annotations to predictions so you can re-review.

Converts all existing annotations to predictions (pre-annotations/suggestions),
deletes the annotations, and resets tasks to unlabeled — so you see Submit
instead of Update and can verify each image fresh.
"""

import glob
import json
import os
import sqlite3
import sys

DB_PATHS = [
    "~/.local/share/label-studio/label_studio.sqlite3",
    "~/label-studio/label_studio.sqlite3",
]
PROJECT_ID = 5  # change if your project ID is different


def find_db():
    for pattern in DB_PATHS:
        matches = glob.glob(os.path.expanduser(pattern))
        if matches:
            return matches[0]
    return None


def main():
    db_path = find_db()
    if not db_path:
        print("ERROR: Label Studio database not found.")
        sys.exit(1)

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    # Count what we're about to reset
    cur.execute(
        "SELECT COUNT(*) FROM task_completion WHERE project_id=?", (PROJECT_ID,)
    )
    total = cur.fetchone()[0]
    cur.execute(
        "SELECT COUNT(*) FROM task WHERE project_id=? AND is_labeled=1", (PROJECT_ID,)
    )
    labeled = cur.fetchone()[0]

    print(f"Project {PROJECT_ID}: {total} annotations, {labeled} labeled tasks")
    print()

    if total == 0:
        print("No annotations to reset.")
        conn.close()
        return

    confirm = input(
        f"This will convert {total} annotations → predictions and reset {labeled} tasks "
        f"to 'unlabeled'.\nYou'll be able to review each task and click Submit.\n\nContinue? [y/N] "
    )
    if confirm.strip().lower() != "y":
        print("Aborted.")
        conn.close()
        return

    print("\nStep 1: Reading annotations...")
    cur.execute(
        "SELECT id, task_id, result FROM task_completion WHERE project_id=?",
        (PROJECT_ID,),
    )
    rows = cur.fetchall()

    print(f"Step 2: Converting {len(rows)} annotations → predictions...")
    inserted = 0
    for completion_id, task_id, result_json in rows:
        # Parse result — could be JSON string or already a dict
        if isinstance(result_json, str):
            try:
                result = json.loads(result_json)
            except json.JSONDecodeError:
                result = []
        else:
            result = result_json or []

        # Insert as prediction
        cur.execute(
            """INSERT INTO prediction (result, score, model_version, task_id, project_id,
               cluster, mislabeling, neighbors, created_at, updated_at)
               VALUES (?, 0.0, 'yolo-import', ?, ?, '{}', 0.0, '{}',
               datetime('now'), datetime('now'))""",
            (json.dumps(result), task_id, PROJECT_ID),
        )
        inserted += 1
        if inserted % 100 == 0:
            print(f"  {inserted}/{len(rows)}", end="\r", flush=True)

    print(f"  {inserted}/{len(rows)} predictions created")

    print("Step 3: Deleting old annotations...")
    cur.execute(
        "DELETE FROM task_completion WHERE project_id=?", (PROJECT_ID,)
    )
    deleted = cur.rowcount
    print(f"  {deleted} annotations deleted")

    print("Step 4: Resetting tasks to unlabeled...")
    cur.execute(
        """UPDATE task SET is_labeled=0, total_annotations=0, cancelled_annotations=0,
           total_predictions=(SELECT COUNT(*) FROM prediction WHERE task_id=task.id)
           WHERE project_id=?""",
        (PROJECT_ID,),
    )
    updated = cur.rowcount
    print(f"  {updated} tasks reset")

    conn.commit()
    conn.close()

    print()
    print("Done! Refresh Label Studio in your browser.")
    print("Each task now shows Submit instead of Update.")
    print("The YOLO bounding boxes are loaded as pre-annotations (suggestions).")


if __name__ == "__main__":
    main()
