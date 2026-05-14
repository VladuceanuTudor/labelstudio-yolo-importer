#!/usr/bin/env python3
"""
Import a YOLO dataset into Label Studio for review.

Usage:
    python3 import_to_labelstudio.py                      # uses current directory
    python3 import_to_labelstudio.py /path/to/dataset     # explicit path
    python3 import_to_labelstudio.py /path/to/dataset --project-name "My Review"

Dataset structure expected:
    dataset/
        images/          ← .jpg / .png files
        labels/          ← .txt files (YOLO format: class_id cx cy w h, normalized)
        classes.txt      ← optional: one class name per line (index = class_id)
        data.yaml        ← optional: YOLO yaml with 'names' key
        detections.json  ← optional: list of {class_id, class_name} dicts

Label Studio is started automatically at http://localhost:8080.
"""

import argparse
import glob
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

LS_URL = "http://localhost:8080"
LS_DB_PATHS = [
    "~/.local/share/label-studio/label_studio.sqlite3",
    "~/label-studio/label_studio.sqlite3",
]
LABEL_COLORS = [
    "#FF4B4B", "#00C851", "#007BFF", "#FF8800", "#AA00FF",
    "#00ACC1", "#FFD600", "#6D4C41", "#00897B", "#1565C0",
    "#F06292", "#546E7A", "#E91E63", "#4CAF50", "#FF5722",
    "#9C27B0", "#03A9F4", "#8BC34A", "#FF9800", "#795548",
]
LABELING_CONFIG = """\
<View>
  <Image name="image" value="$image" zoom="true" zoomControl="true"/>
  <RectangleLabels name="label" toName="image">
{label_tags}
  </RectangleLabels>
</View>"""


# ---------------------------------------------------------------------------
# Class name detection
# ---------------------------------------------------------------------------

def detect_classes(dataset_dir: Path) -> dict[int, str]:
    """Return {class_id: class_name} from the first source found."""

    # 1. classes.txt  (one name per line, index = class_id)
    classes_txt = dataset_dir / "classes.txt"
    if classes_txt.exists():
        names = [l.strip() for l in classes_txt.read_text().splitlines() if l.strip()]
        if names:
            print(f"  Classes from classes.txt: {names}")
            return {i: n for i, n in enumerate(names)}

    # 2. data.yaml  (YOLO training config)
    for yaml_file in dataset_dir.glob("*.yaml"):
        try:
            import yaml
            data = yaml.safe_load(yaml_file.read_text())
        except ImportError:
            # Parse manually without PyYAML
            text = yaml_file.read_text()
            m = re.search(r"names\s*:\s*\[([^\]]+)\]", text)
            if m:
                names = [n.strip().strip("'\"") for n in m.group(1).split(",")]
                print(f"  Classes from {yaml_file.name}: {names}")
                return {i: n for i, n in enumerate(names)}
            m = re.search(r"names\s*:\s*\n((?:\s+-\s+\S+\n?)+)", text)
            if m:
                names = [l.strip().lstrip("- ") for l in m.group(1).splitlines() if l.strip()]
                print(f"  Classes from {yaml_file.name}: {names}")
                return {i: n for i, n in enumerate(names)}
            continue
        else:
            if isinstance(data, dict) and "names" in data:
                raw = data["names"]
                if isinstance(raw, list):
                    print(f"  Classes from {yaml_file.name}: {raw}")
                    return {i: n for i, n in enumerate(raw)}
                if isinstance(raw, dict):
                    print(f"  Classes from {yaml_file.name}: {raw}")
                    return {int(k): v for k, v in raw.items()}

    # 3. detections.json  (list of detection dicts with class_id / class_name)
    det_json = dataset_dir / "detections.json"
    if det_json.exists():
        try:
            data = json.loads(det_json.read_text())
            names: dict[int, str] = {}
            for item in data:
                for det in item.get("detections", []):
                    names[int(det["class_id"])] = det["class_name"]
            if names:
                print(f"  Classes from detections.json: {names}")
                return names
        except Exception:
            pass

    # 4. Scan label files for unique class IDs, use numeric names
    ids: set[int] = set()
    for txt in (dataset_dir / "labels").glob("*.txt"):
        for line in txt.read_text().splitlines():
            parts = line.strip().split()
            if parts:
                ids.add(int(parts[0]))
    if ids:
        names = {i: f"class_{i}" for i in sorted(ids)}
        print(f"  No class file found — using numeric names: {list(names.values())}")
        return names

    return {}


# ---------------------------------------------------------------------------
# Token / auth helpers
# ---------------------------------------------------------------------------

def _find_db() -> str | None:
    for pattern in LS_DB_PATHS:
        matches = glob.glob(os.path.expanduser(pattern))
        if matches:
            return matches[0]
    return None


def _enable_legacy_tokens(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute(
        "UPDATE jwt_auth_jwtsettings SET legacy_api_tokens_enabled=1 WHERE organization_id=1"
    )
    conn.commit()
    conn.close()


def _read_token_from_db(db_path: str) -> str | None:
    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("SELECT key FROM authtoken_token LIMIT 1")
        row = cur.fetchone()
        conn.close()
        return row[0] if row else None
    except Exception:
        return None


def _validate_and_fix(token: str, db_path: str | None) -> bool:
    """Return True if token works, auto-enabling legacy auth if needed."""
    code = _check_token(token)
    if code == 200:
        return True
    if code == 401 and db_path:
        _enable_legacy_tokens(db_path)
        return _check_token(token) == 200
    return False


def get_token() -> str:
    db_path = _find_db()

    # Try to read token from DB (may be empty on a fresh install before signup)
    token = _read_token_from_db(db_path) if db_path else None

    if token is None:
        # Fresh install: user needs to create an account first
        print(f"\nNo account found in Label Studio.")
        print(f"  1. Open {LS_URL} in your browser")
        print(f"  2. Create an account (email + password — stored locally only)")
        print(f"  3. Come back here and press Enter")
        input("Press Enter once you've created your account... ")
        # Poll DB for up to 30 s in case it takes a moment to write
        for _ in range(30):
            token = _read_token_from_db(db_path) if db_path else None
            if token:
                break
            time.sleep(1)

    if token and _validate_and_fix(token, db_path):
        return token

    # Last resort: ask user to paste token manually
    print(f"\nCould not auto-detect a working token.")
    print(f"  Go to {LS_URL} → Account & Settings → Access Token → copy it here.")
    token = input("API Token: ").strip()
    if db_path:
        _enable_legacy_tokens(db_path)
    return token


def _check_token(token: str) -> int:
    try:
        req = urllib.request.Request(
            f"{LS_URL}/api/projects",
            headers={"Authorization": f"Token {token}"},
        )
        urllib.request.urlopen(req)
        return 200
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return 0


def api(token: str, method: str, path: str, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"{LS_URL}{path}", data=data,
        headers={"Authorization": f"Token {token}", "Content-Type": "application/json"},
        method=method,
    )
    resp = urllib.request.urlopen(req)
    return json.loads(resp.read())


# ---------------------------------------------------------------------------
# Label Studio process management
# ---------------------------------------------------------------------------

def is_ls_running() -> bool:
    try:
        urllib.request.urlopen(LS_URL, timeout=2)
        return True
    except Exception:
        return False


def _local_files_work(token: str) -> bool:
    """Check if local file serving is enabled on the running instance."""
    try:
        req = urllib.request.Request(
            f"{LS_URL}/data/local-files/?d=/etc/hostname",
            headers={"Authorization": f"Token {token}"},
        )
        urllib.request.urlopen(req)
        return True
    except urllib.error.HTTPError as e:
        # 404 = file not found but serving is on; 403 = serving disabled
        return e.code != 403
    except Exception:
        return False


def _kill_ls() -> None:
    subprocess.run(["pkill", "-f", "label-studio"], capture_output=True)
    for _ in range(10):
        if not is_ls_running():
            return
        time.sleep(1)


def start_ls(token: str | None = None) -> subprocess.Popen | None:
    if is_ls_running():
        if token and _local_files_work(token):
            print("Label Studio already running with local file serving enabled.")
            return None
        print("Label Studio running but local file serving is OFF — restarting...")
        _kill_ls()

    env = os.environ.copy()
    env["LABEL_STUDIO_LOCAL_FILES_SERVING_ENABLED"] = "true"
    env["LABEL_STUDIO_LOCAL_FILES_DOCUMENT_ROOT"] = "/"
    print("Starting Label Studio...", end="", flush=True)
    proc = subprocess.Popen(
        ["label-studio", "start", "--port", "8080", "--no-browser"],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(90):
        if is_ls_running():
            print(" ready!")
            return proc
        print(".", end="", flush=True)
        time.sleep(1)
    print(" timed out!")
    sys.exit(1)


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------

def yolo_to_ls_task(image_path: Path, label_path: Path, class_names: dict) -> dict:
    from PIL import Image as PILImage
    with PILImage.open(image_path) as img:
        width, height = img.size

    results = []
    if label_path.exists():
        for line in label_path.read_text().splitlines():
            parts = line.strip().split()
            if len(parts) != 5:
                continue
            cid, cx, cy, w, h = int(parts[0]), *map(float, parts[1:])
            results.append({
                "id": str(uuid.uuid4())[:8],
                "type": "rectanglelabels",
                "from_name": "label",
                "to_name": "image",
                "original_width": width,
                "original_height": height,
                "image_rotation": 0,
                "value": {
                    "rotation": 0,
                    "x": round((cx - w / 2) * 100, 4),
                    "y": round((cy - h / 2) * 100, 4),
                    "width": round(w * 100, 4),
                    "height": round(h * 100, 4),
                    "rectanglelabels": [class_names.get(cid, str(cid))],
                },
            })

    return {
        "data": {"image": f"/data/local-files/?d={image_path}"},
        "predictions": [{"result": results, "score": 0.0, "model_version": "yolo"}] if results else [],
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Import YOLO dataset into Label Studio.")
    parser.add_argument("dataset", nargs="?", default=".", help="Path to dataset directory")
    parser.add_argument("--project-name", default=None, help="Label Studio project name")
    args = parser.parse_args()

    dataset_dir = Path(args.dataset).resolve()
    images_dir = dataset_dir / "images"
    labels_dir = dataset_dir / "labels"

    if not images_dir.exists():
        print(f"Error: {images_dir} not found.")
        sys.exit(1)

    try:
        from PIL import Image  # noqa
    except ImportError:
        print("Installing Pillow...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "Pillow", "-q"])

    project_name = args.project_name or dataset_dir.name

    print(f"Dataset : {dataset_dir}")
    print(f"Project : {project_name}")
    print("Detecting classes...")
    class_names = detect_classes(dataset_dir)
    if not class_names:
        print("  Warning: no classes found, labels will use numeric IDs.")

    token = get_token()
    ls_proc = start_ls(token)

    label_tags = "\n".join(
        f'    <Label value="{name}" background="{LABEL_COLORS[i % len(LABEL_COLORS)]}"/>'
        for i, name in enumerate(class_names.values())
    )
    config = LABELING_CONFIG.format(label_tags=label_tags)

    project = api(token, "POST", "/api/projects", {
        "title": project_name,
        "label_config": config,
    })
    pid = project["id"]
    print(f"Project created: id={pid}")

    # Register the images directory as a local storage source so Label Studio
    # is allowed to serve those files (required since LS 1.23).
    api(token, "POST", "/api/storages/localfiles/", {
        "title": "Local Images",
        "path": str(images_dir),
        "project": pid,
        "use_blob_urls": True,
        "recursive_scan": False,
    })
    print("Local storage registered.")

    image_files = sorted(images_dir.glob("*.jpg")) + sorted(images_dir.glob("*.png"))
    print(f"Building {len(image_files)} tasks...")
    tasks = [yolo_to_ls_task(img, labels_dir / (img.stem + ".txt"), class_names)
             for img in image_files]

    print("Importing...")
    batch_size = 50
    for i in range(0, len(tasks), batch_size):
        api(token, "POST", f"/api/projects/{pid}/import", tasks[i:i + batch_size])
        print(f"  {min(i + batch_size, len(tasks))}/{len(tasks)}", end="\r", flush=True)

    print(f"\nDone!  {LS_URL}/projects/{pid}/")

    if ls_proc:
        print("Press Ctrl+C to stop Label Studio.")
        try:
            ls_proc.wait()
        except KeyboardInterrupt:
            ls_proc.terminate()
            print("\nLabel Studio stopped.")


if __name__ == "__main__":
    main()
