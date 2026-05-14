# yolo-to-label-studio

A single-file Python script that imports a YOLO-format dataset into [Label Studio](https://labelstud.io/) for review and manual correction. Annotations are pre-populated so you can jump straight to verifying and editing, rather than labelling from scratch.

## Features

- Starts Label Studio automatically (if not already running); restarts it if local file serving is off
- Guides you through account creation on a fresh install — no manual setup needed
- Detects class names from `classes.txt`, `data.yaml`, or `detections.json` automatically
- Converts YOLO bounding boxes to Label Studio format and imports them as pre-annotations
- Registers the images directory as a local storage source (required since Label Studio 1.23)
- Handles Label Studio ≥ 1.23, which disables legacy token auth by default, by re-enabling it automatically
- Imports in batches so large datasets don't time out
- Zero dependencies beyond `Pillow` (auto-installed if missing) and Label Studio itself

## Requirements

- Python 3.10+
- [Label Studio](https://labelstud.io/guide/install) installed and accessible as `label-studio` on your PATH

```bash
pip install label-studio
```

## Dataset structure

```
dataset/
├── images/               # .jpg or .png files
├── labels/               # .txt files — one per image, YOLO format
│                         #   <class_id> <cx> <cy> <w> <h>  (all normalized 0–1)
│
├── classes.txt           # optional — one class name per line (line index = class_id)
├── data.yaml             # optional — standard YOLO training config with a `names` key
└── detections.json       # optional — list of objects with `class_id` and `class_name` fields
```

Class names are resolved in the order above. If none of those files exist, class IDs are used as-is (`class_0`, `class_1`, …).

## Usage

```bash
# dataset is the current directory
python3 import_to_labelstudio.py

# explicit path
python3 import_to_labelstudio.py /path/to/dataset

# custom project name in Label Studio
python3 import_to_labelstudio.py /path/to/dataset --project-name "Traffic Review"
```

After the script finishes it prints the project URL, e.g.:

```
Done!  http://localhost:8080/projects/3/
```

Open that URL, click on a task, and all bounding boxes are already drawn. Edit, add, or delete boxes as needed, then hit **Submit** to move to the next image.

## First-time / fresh install

On a machine where Label Studio has never been used before, the script will start Label Studio and then pause with a prompt:

```
No account found in Label Studio.
  1. Open http://localhost:8080 in your browser
  2. Create an account (email + password — stored locally only)
  3. Come back here and press Enter
Press Enter once you've created your account...
```

After you create the account the script continues automatically — no further manual steps are needed.

## Behaviour summary

| Situation | What the script does |
|-----------|----------------------|
| Fresh install, no account | Starts LS, prompts you to create an account, then continues |
| Existing install, legacy tokens disabled (LS ≥ 1.23) | Auto-enables legacy token auth in the local SQLite DB |
| LS already running with local file serving on | Leaves it untouched |
| LS already running **without** local file serving | Stops it and restarts with the correct environment variables |
| Token not found in DB (edge case) | Asks you to paste it from Account & Settings → Access Token |

## How it works

1. **Starts Label Studio** on port 8080 with `LABEL_STUDIO_LOCAL_FILES_SERVING_ENABLED=true` and `LABEL_STUDIO_LOCAL_FILES_DOCUMENT_ROOT=/` so images are served directly from disk without uploading. If an instance is already running without these variables, it is restarted.
2. **Reads the API token** from Label Studio's local SQLite database. On a fresh install it waits for you to create an account first. On Label Studio ≥ 1.23, where legacy token auth is disabled by default, it re-enables it automatically.
3. **Detects class names** from whichever metadata file is present in the dataset directory.
4. **Creates a Label Studio project** with a `RectangleLabels` labeling config that includes one colored label per class.
5. **Registers the images directory** as a `LocalFilesImportStorage` for the project. Without this step Label Studio 1.23+ refuses to serve local files even when serving is globally enabled.
6. **Converts each YOLO annotation** file — translating normalized center-based coordinates `(cx, cy, w, h)` into Label Studio's top-left percentage format `(x%, y%, w%, h%)`.
7. **Imports tasks** in batches of 50 via the Label Studio REST API.

## Exporting back to YOLO

After reviewing and submitting annotations in Label Studio, run the export script to write the verified bounding boxes back to the `labels/` directory:

```bash
# Preview what would be written without changing any files
python3 export_from_labelstudio.py --dry-run

# Export all submitted annotations
python3 export_from_labelstudio.py
```

Only tasks on which you clicked **Submit** are exported. Empty tasks (all boxes deleted) produce an empty `.txt` file, which is valid in YOLO format.

## Re-reviewing an existing project

If you imported a dataset but want to review every task from scratch (e.g. annotations were imported as already-completed instead of as pre-annotations), use the reset script:

```bash
python3 reset_to_review.py
```

This converts all existing annotations to pre-annotations (so the bounding boxes are still visible as suggestions), resets every task to unlabeled, and makes the **Submit** button available again on all tasks. Refresh Label Studio in the browser after running it.

## Full workflow

```
import_to_labelstudio.py      # import YOLO dataset → Label Studio project
        ↓
   Label Studio UI             # review each image, adjust boxes, click Submit
        ↓
export_from_labelstudio.py    # write verified annotations back to labels/
```

## Notes

- The import script modifies Label Studio's local SQLite database only to enable legacy token authentication. It does not change any project data or user settings.
- Images are served from their original location on disk. Moving or renaming the dataset folder after import will break the image paths inside Label Studio.
- Label Studio is kept running after import. Press `Ctrl+C` in the terminal to stop it (only if the script started it; an already-running instance is left untouched).
