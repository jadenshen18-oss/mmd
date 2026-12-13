# mmd – Medicine Monitor Device

Marker & pill detector. A small local web app: upload a photo, and it draws a box around each object found by your
Roboflow model **jonasdlcv / mmd_v4, version 2** (RF-DETR small):
**red** boxes = `marker`, **blue** boxes = `pill`, each with a label and confidence,
plus a count of each class. The model runs on this PC (Roboflow `inference` package).

It also uses the **12 markers** to outline the **6 compartments** of the medicine container
(3 down × 2 across), prints each compartment's 4 corners, and **counts the pills in each
compartment**. Each compartment holds one day's pills (Monday to Sunday). It then checks
**today's compartment** and shows a reminder if the morning or evening medicine was missed.

## Pill-box watcher for the room dashboard

`watch_board.py` connects mmd to the Home EverNest room dashboard
(`C:\Users\qiaos\claude\education_agent\room_dashboard`):

1. It listens to the **mmd pill-box board** (port 7000, at the IP given to `start_all.ps1` as `-mmd`) for `snapshot` events, the same
   way the living-room camera analysis does. Each one is `{"name": ..., "timestamp": ...,
   "image": ...}`:
   - `"name": "pill-box"` (the pill-box camera) comes to mmd.
   - `"name": "human-detector"` goes only to the Qwen fall/pain analysis
     (`human_detect_analyze.py`). The watcher ignores it, and any other name.
2. Every **10 s** it sends the newest snapshot to the mmd server (`server.py`, which must be
   running) for detection and the missed-medicine check.
3. **No pill box in view** (no markers or pills, or fewer than 12 markers): the snapshot is
   skipped and it waits for the next one.
4. Otherwise it saves the drawn result as `C:\Users\qiaos\VLM\mmd_check.jpg`: red and blue
   boxes, each compartment tagged with its days and pill count (e.g. `#1 Mon/Sun: 2 pills`),
   and the totals (`12 markers  12 pills`).
5. **Missed dose today:** it sends the warning to the dashboard. The avatar speaks it, and
   the dashboard switches to its medicine view, with that photo and two lines: today's
   compartment and pills left, and the total pills per compartment.
6. While the dose is still missed, the reminder repeats **every 30 minutes**, not every
   10 s. Once the pills are taken, it starts fresh.
7. **Check medicine again:** the dashboard's home page has a **💊 Check medicine again**
   button (under Clear / Record). It skips the 30-minute wait. The watcher waits for the next
   pill-box snapshot taken after the click (within about 10 s), checks it at once, and the
   page shows the result under the button:
   - `Still missed (checked …): reminder repeated.` The medicine view opens and the avatar
     says the warning again.
   - `✓ Medicine taken: no missed dose (checked …).`
   - Or what went wrong, e.g. the pill box isn't fully in view, or no new pill-box photo came
     in within 30 s. An older photo is never used.
8. After every check, the watcher reports the result to the dashboard (`POST /api/pillbox`).
   The button's request reaches the watcher through the dashboard (`/api/pillbox/recheck`).

Start order: the dashboard, then `server.py`, then the watcher. `start_all.ps1` in the
dashboard project does all of this. By hand:

```powershell
cd C:\Users\qiaos\MMD; python server.py
```

and, in a second window:

```powershell
cd C:\Users\qiaos\MMD; python watch_board.py
```

To **test without the board**, the watcher can feed photos itself. `--at` pretends it's
another time, and `--count` stops after that many photos:

```powershell
cd C:\Users\qiaos\MMD; python watch_board.py --test-images med-images\img1.jpg --at 2026-12-01T21:00 --count 2
```

To send to a dashboard on another port, set `MMD_DASHBOARD_URL`, e.g.
`$env:MMD_DASHBOARD_URL = "http://127.0.0.1:8766"`. The watcher runs with your normal
Python (it uses `python-socketio`, already installed for the dashboard's camera scripts).

## Missed-medicine check

Every time a photo is checked, the app looks at the compartment for today's weekday (by
this PC's clock) and counts the pills still in it:

| Check time | Pills left in today's compartment | Message |
|---|---|---|
| 10:00 – 19:59 | 2 | Mister William Smith, you missed taking the **morning** medicine. Please take it right away. Will check the medicine box in one hour again. Thanks! |
| 20:00 or later | 1 | Mister William Smith, you missed taking the **evening** medicine. Please take it right away. Will check the medicine box in one hour again. Thanks! |
| 20:00 or later | 2 | Mister William Smith, you missed taking the **morning and evening** medicine. Please take them right away. Will check the medicine box in one hour again. Thanks! |
| anything else | | ✓ No missed medicine. |

There is only ever one message. When both doses were missed (20:00 or later, 2 pills left),
that one message names both, so the avatar doesn't say two nearly identical warnings.
The JSON's `check.missed` lists which doses were missed, e.g. `["morning", "evening"]`.
On Sunday the check uses compartment 1, the same as Monday.

The messages appear in a red box on the page, under `>>>` in the server's PowerShell window,
and in the JSON as `check` (`status` is `missed`, `ok` or `unknown`, plus `messages`,
`weekday`, `compartment` and `pills_left`). If the compartments can't be found in the photo,
the status is `unknown` and no reminder is given.

**To test another day or time:** fill in **Check time** on the page (e.g. Tuesday 21:00)
and the same photo is checked again for that time. Click **Use current time** to go back.
The JSON API takes the same as `POST /detect?at=2026-12-01T21:00`.

The name, the three messages and the 10:00 / 20:00 times are set near the top of the
"missed-medicine check" section in `server.py` (`PATIENT`, `MORNING_DEADLINE`,
`EVENING_DEADLINE`, `MORNING_MSG`, `EVENING_MSG`, `BOTH_MSG`).

The upload page only checks when a photo is uploaded. Automatic checks of the pill-box
camera are done by `watch_board.py` (see above).

## The 6 compartments

The 12 markers form a 4 (down) × 3 (across) grid. The app sorts them into 4 rows of 3
(top to bottom, then left to right), and each compartment is the area between 4 neighbouring
markers:

```
 marker ── marker ── marker
   │   1     │   2     │      1 top left      = Monday and Sunday   2 top right    = Tuesday
 marker ── marker ── marker
   │   3     │   4     │      3 middle left   = Wednesday           4 middle right = Thursday
 marker ── marker ── marker
   │   5     │   6     │      5 bottom left   = Friday              6 bottom right = Saturday
 marker ── marker ── marker
```

The day for each compartment is set in `DAY_COMPARTMENT` near the top of `server.py`.
Compartment 1 is shared by Monday and Sunday.

Each compartment has 4 vertices: the marker centres in image pixels `(x, y)`, with (0, 0)
at the top-left of the photo. They're listed in the order **top-left, top-right,
bottom-right, bottom-left**. Neighbouring compartments share corners.

### Pills per compartment

A pill counts in the compartment that contains the **centre** of its box, so a pill that
sticks out over a divider still counts once. Pills whose centre is outside all 6
compartments are reported separately as "outside".

Two safeguards keep the counts right:

- **Duplicate boxes are dropped.** The model sometimes puts two boxes on one pill. When two
  boxes of the same class overlap by more than half, only the more confident one is kept.
- **Minimum confidence is 0.6.** On the 19 sample photos every real pill scored 0.75 or more
  and every marker 0.90 or more. The only lower box (0.51) was a blue divider peg mistaken
  for a pill. You can change this with `MMD_CONFIDENCE`.

With these, all 19 photos in `med-images` give 2 pills in each compartment.

### Where the results appear

- **On the page:** a table above the image with one row per day, Monday to Sunday (day,
  compartment, pill count, 4 corners). On the photo:
  - each compartment is outlined in dashed green with a tag such as `#1 Mon/Sun · 2 pills`;
  - each corner is a yellow dot labelled with its `(x, y)` coordinates, so you can check
    by eye that every corner sits on a marker.
- **In the PowerShell window** running the server, e.g.:
  ```
  Compartment per day (vertices: top-left, top-right, bottom-right, bottom-left):
    Monday     compartment 1 (top left)     pills: 2   (378, 83)  (561, 86)  (558, 271)  (375, 266)
    Tuesday    compartment 2 (top right)    pills: 2   (561, 86)  (746, 90)  (743, 273)  (558, 271)
    ...
    Sunday     compartment 1 (top left)     pills: 2   (378, 83)  (561, 86)  (558, 271)  (375, 266)
  ```
- **In the JSON** from `POST /detect`:
  - `days: [{"day": "Monday", "compartment": 1, "name": "top left", "pills": 2, "vertices": [[x, y], ...]}, ...]`
  - `compartments` (each with its `days`, `pills` and `vertices`)
  - `pills_outside`
  - a `compartment` id (or `null`) on every pill.

If fewer than 12 markers are found, no compartments are drawn and the page says how many
were found. If more than 12 are found, the 12 most confident are used. This works for a
container that is upright or only slightly tilted in the photo, not one rotated sideways.

## Start it and test it

1. Start the server in PowerShell:

   ```powershell
   cd C:\Users\qiaos\MMD; python server.py
   ```

   `server.py` automatically re-runs itself with the app's own Python in `.venv`, which is
   where the `inference` package is installed. `.\.venv\Scripts\python server.py` also works.
   If you see `No module named 'inference'`, the `.venv` folder is missing. Set it up as
   described in "Setting up after cloning" below.

2. Wait about 20 seconds for the model to load, until it prints
   `mmd running at http://127.0.0.1:8000`.
3. Open **<http://127.0.0.1:8000>** in any browser.
4. Click the box (or drag a photo onto it) and pick an image, e.g.
   `C:\Users\qiaos\MMD\med-images\img1.jpg`. Within about a second you get **red** boxes for
   markers, **blue** boxes for pills, and a count of each.
5. When you're done, press **Ctrl+C** in the PowerShell window to stop the server.

> **Don't open `index.html` directly** (double-clicking it in File Explorer gives a
> `file:///` address). The page loads, but uploading fails, because the page can only reach
> the detector when the server sends it. Always use <http://127.0.0.1:8000>, and keep the
> PowerShell window open while you use the app, since closing it stops the server.

The model weights are kept in `C:\Users\qiaos\MMD\model\mmd_v4\2\` (about 110 MB), so the
app works fully **offline** (tested with all internet traffic blocked). `C:\tmp\cache` is
not used and can be deleted. If the `model` folder is missing, the next start downloads the
weights into it again (needs internet once). Switching to a new model version
(`MMD_MODEL_ID`) also needs internet once. To keep the model somewhere else, set the
environment variable `MODEL_CACHE_DIR` to that folder.

## Roboflow API key

The key is read from, in order:

1. the environment variable `ROBOFLOW_API_KEY`, or
2. the file `C:\Users\qiaos\MMD\roboflow_key.txt` (just the key on one line).

`roboflow_key.txt` is listed in `.gitignore` — never commit or share it.

## Settings (optional environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `MMD_MODEL_ID` | `mmd_v4/2` | model version to use, e.g. `mmd_v4/3` after you train a new one |
| `MMD_CONFIDENCE` | `0.6` | minimum confidence for a box to be shown (real pills score 0.75+ and markers 0.90+ on the sample photos) |
| `MMD_PORT` | `8000` | port on 127.0.0.1 |

## Setting up after cloning (new PC)

The model weights, the Python venv, the API key and the test photos are **not** in the
repository (`model/`, `.venv/`, `roboflow_key.txt` and `med-images/` are in `.gitignore`).
For testing, put a few photos of the pill box in a `med-images` folder. To set up the rest:

1. Create the venv and install Roboflow's `inference` package:

   ```powershell
   cd C:\Users\qiaos\MMD; python -m venv .venv; .\.venv\Scripts\python -m pip install inference
   ```

2. Put your Roboflow API key in `roboflow_key.txt` (see above). You'll find it in Roboflow under
   **Settings → API Keys**, and you need access to workspace `jonasdlcv`.

3. Get the model: start the app once while online. It downloads `mmd_v4/2` from Roboflow
   (project <https://app.roboflow.com/jonasdlcv/mmd_v4/models>, version 2, RF-DETR small)
   into `model\mmd_v4\2\` (about 110 MB). After that it runs offline.

   ```powershell
   cd C:\Users\qiaos\MMD; .\.venv\Scripts\python server.py
   ```

   You can also copy an existing `model\` folder from another PC instead of downloading.

## Files

- `server.py` – loads the model, works out the 6 compartments from the markers and serves the page; `POST /detect` takes image bytes and returns boxes and compartments as JSON.
- `index.html` – the upload page; draws the boxes and compartments and shows the coordinate table.
- `watch_board.py` – the pill-box watcher for the room dashboard (see above).
