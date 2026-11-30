r"""mmd - marker/pill detector. Runs the Roboflow model mmd_v4/2 locally and serves a web page.

Start:  .venv\Scripts\python server.py   then open http://127.0.0.1:8000
"""
import base64
import json
import os
import subprocess
import sys
from datetime import datetime, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent

# Started with the system Python (`python server.py`)? Re-run with the app's .venv Python,
# which is where the `inference` package is installed.
VENV_PY = HERE / ".venv" / "Scripts" / "python.exe"
if VENV_PY.exists() and Path(sys.prefix).resolve() != (HERE / ".venv").resolve():
    try:
        sys.exit(subprocess.call([str(VENV_PY), str(Path(__file__).resolve()), *sys.argv[1:]]))
    except KeyboardInterrupt:
        sys.exit(0)

# Keep the downloaded weights next to the app (model\mmd_v4\2\), not in C:\tmp\cache.
# Must be set before `inference` is imported.
os.environ.setdefault("MODEL_CACHE_DIR", str(HERE / "model"))

import cv2
import numpy as np
from inference import get_model
MODEL_ID = os.environ.get("MMD_MODEL_ID", "mmd_v4/2")  # workspace jonasdlcv, project mmd_v4, version 2
# 0.6: on the 19 sample photos every real pill scored >= 0.75 and every marker >= 0.90;
# the only lower box (0.51) was a false "pill" on a blue peg of the divider.
CONFIDENCE = float(os.environ.get("MMD_CONFIDENCE", "0.6"))
HOST, PORT = "127.0.0.1", int(os.environ.get("MMD_PORT", "8000"))


def load_key():
    key = os.environ.get("ROBOFLOW_API_KEY", "").strip()
    if not key:
        key_file = HERE / "roboflow_key.txt"
        if key_file.exists():
            key = key_file.read_text(encoding="utf-8-sig").strip()
    if not key:
        raise SystemExit("No Roboflow API key: set ROBOFLOW_API_KEY or put it in roboflow_key.txt next to server.py")
    return key


print(f"Loading model {MODEL_ID} (first run downloads the weights)...")
model = get_model(MODEL_ID, api_key=load_key())
print("Model ready.")


def detect(image_bytes, check_time=None, annotate=False, quiet=False):
    """Run the model on one photo. annotate=True also returns the picture with everything drawn
    on it (base64 JPEG, for the room dashboard); quiet=True skips the printout (watch_board.py
    sends a photo every 10 s and prints its own one-line summary)."""
    img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Could not read that file as an image.")
    result = model.infer(img, confidence=CONFIDENCE)[0]
    preds = [
        {"class": p.class_name, "confidence": round(float(p.confidence), 3),
         "x": p.x, "y": p.y, "width": p.width, "height": p.height}
        for p in result.predictions
    ]
    preds = drop_duplicates(preds)
    compartments, note = find_compartments(preds)
    pills_outside = count_pills(compartments, preds) if compartments else None
    days = day_schedule(compartments)
    check = check_medicine(days, check_time or datetime.now())
    if not quiet:
        if compartments:
            print_days(days, pills_outside)
        print_check(check)
    out = {"width": img.shape[1], "height": img.shape[0], "predictions": preds,
           "compartments": compartments, "compartments_note": note,
           "pills_outside": pills_outside, "days": days, "check": check}
    if annotate:
        ok, jpg = cv2.imencode(".jpg", draw_result(img, preds, compartments), [cv2.IMWRITE_JPEG_QUALITY, 88])
        out["annotated_jpg"] = base64.b64encode(jpg.tobytes()).decode() if ok else None
    return out


# ---- the result drawn on the photo (same look as the mmd page) --------------------------
RED, BLUE, GREEN, WHITE = (38, 38, 220), (235, 99, 37), (74, 163, 22), (255, 255, 255)  # BGR


def _label(img, text, x, y, bg, scale, thick, pad=4, center=False):
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)
    if center:
        x, y = int(x - tw / 2 - pad), int(y - th / 2 - pad)
    x = max(0, min(int(x), img.shape[1] - tw - 2 * pad)); y = max(0, int(y))
    cv2.rectangle(img, (x, y), (x + tw + 2 * pad, y + th + base + 2 * pad), bg, -1)
    cv2.putText(img, text, (x + pad, y + pad + th), cv2.FONT_HERSHEY_SIMPLEX, scale, WHITE, thick, cv2.LINE_AA)


def draw_result(img, preds, compartments):
    """Red marker boxes, blue pill boxes, green compartment outlines tagged like
    "#1 Mon/Sun: 2 pills", and a "12 markers  12 pills" summary at the top."""
    out = img.copy()
    s = out.shape[1] / 1280                      # sizes are tuned for 1280-wide photos
    lw = max(1, round(2 * s))
    for c in compartments:
        v = np.array(c["vertices"], np.int32)
        shade = out.copy(); cv2.fillPoly(shade, [v], GREEN)
        out = cv2.addWeighted(shade, 0.12, out, 0.88, 0)
        cv2.polylines(out, [v], True, GREEN, lw + 1, cv2.LINE_AA)
    for p in preds:
        color = RED if p["class"] == "marker" else BLUE
        x1, y1 = int(p["x"] - p["width"] / 2), int(p["y"] - p["height"] / 2)
        cv2.rectangle(out, (x1, y1), (int(x1 + p["width"]), int(y1 + p["height"])), color, lw)
        _label(out, f"{p['class']} {round(p['confidence'] * 100)}%", x1, y1 - 18 * s, color, 0.42 * s, 1, 2)
    for c in compartments:                       # tags last, so boxes never cover them
        cx, cy = np.mean(c["vertices"], axis=0)
        days = "/".join(d[:3] for d in c.get("days", []))
        n = c.get("pills", 0)
        _label(out, f"#{c['id']} {days}: {n} pill{'' if n == 1 else 's'}", cx, cy, GREEN, 0.62 * s, 2, 6, True)
    counts = {k: sum(p["class"] == k for p in preds) for k in ("marker", "pill")}
    _label(out, f"{counts['marker']} markers", 10 * s, 10 * s, RED, 0.8 * s, 2, 8)
    (mw, _), _ = cv2.getTextSize(f"{counts['marker']} markers", cv2.FONT_HERSHEY_SIMPLEX, 0.8 * s, 2)
    _label(out, f"{counts['pill']} pills", 10 * s + mw + 34 * s, 10 * s, BLUE, 0.8 * s, 2, 8)
    return out


# ---- missed-medicine check -------------------------------------------------------------
PATIENT = "Mister William Smith"
MORNING_DEADLINE = time(10, 0)   # from 10:00 on, 2 pills left = morning dose missed
EVENING_DEADLINE = time(20, 0)   # from 20:00 on, any pill left = evening dose missed
MORNING_MSG = (f"{PATIENT}, you missed taking the morning medicine. Please take it right away. "
               "Will check the medicine box in one hour again. Thanks!")
EVENING_MSG = (f"{PATIENT}, you missed taking the evening medicine. Please take it right away. "
               "Will check the medicine box in one hour again. Thanks!")
# Both doses missed (20:00 or later, 2 pills left): one warning, so it isn't heard twice.
BOTH_MSG = (f"{PATIENT}, you missed taking the morning and evening medicine. Please take them right away. "
            "Will check the medicine box in one hour again. Thanks!")


def check_medicine(days, now):
    """Look at today's compartment and decide which reminder (if any) to give.

    - at or after 10:00 and still 2 pills in today's compartment -> morning reminder
    - at or after 20:00 and still any pill in today's compartment -> evening reminder
    (After 20:00 with 2 pills left, both doses were missed: one reminder that names both.)
    "missed" lists which doses were missed, e.g. ["morning", "evening"].
    """
    weekday = now.strftime("%A")  # "Monday" .. "Sunday"
    result = {"time": now.strftime("%Y-%m-%d %H:%M"), "weekday": weekday,
              "compartment": DAY_COMPARTMENT[weekday], "pills_left": None, "messages": [], "missed": []}
    today = next((d for d in days if d["day"] == weekday), None)
    if today is None:
        result["status"] = "unknown"
        result["summary"] = "Could not check: the compartments were not found in this photo."
        return result
    pills = today["pills"]
    result["pills_left"] = pills
    if now.time() >= MORNING_DEADLINE and pills >= 2:
        result["missed"].append("morning")
    if now.time() >= EVENING_DEADLINE and pills >= 1:
        result["missed"].append("evening")
    message = {("morning",): MORNING_MSG, ("evening",): EVENING_MSG,
               ("morning", "evening"): BOTH_MSG}.get(tuple(result["missed"]))
    result["messages"] = [message] if message else []
    result["status"] = "missed" if result["messages"] else "ok"
    result["summary"] = (f"{weekday} {now:%H:%M}: compartment {today['compartment']} "
                         f"({today['name']}) has {pills} pill{'' if pills == 1 else 's'} left.")
    return result


def print_check(check):
    lines = [f"Medicine check - {check['summary']}"]
    lines += [f"  >>> {m}" for m in check["messages"]]
    if check["status"] == "ok":
        lines.append("  No missed medicine.")
    print("\n".join(lines), flush=True)


# Which compartment holds which day's pills. Compartment 1 is shared by Monday and Sunday.
DAY_COMPARTMENT = {"Monday": 1, "Tuesday": 2, "Wednesday": 3, "Thursday": 4,
                   "Friday": 5, "Saturday": 6, "Sunday": 1}


def day_schedule(compartments):
    """One entry per day, Monday..Sunday, with that day's compartment, pill count and 4 corners."""
    by_id = {c["id"]: c for c in compartments}
    for c in compartments:
        c["days"] = [d for d, cid in DAY_COMPARTMENT.items() if cid == c["id"]]
    return [{"day": day, "compartment": cid, "name": by_id[cid]["name"],
             "pills": by_id[cid]["pills"], "vertices": by_id[cid]["vertices"]}
            for day, cid in DAY_COMPARTMENT.items() if cid in by_id]


def print_days(days, pills_outside):
    lines = ["Compartment per day (vertices: top-left, top-right, bottom-right, bottom-left):"]
    for d in days:
        lines.append(f"  {d['day']:<10} compartment {d['compartment']} {'(' + d['name'] + ')':<14} "
                     f"pills: {d['pills']:<3} "
                     + "  ".join(f"({x}, {y})" for x, y in d["vertices"]))
    if pills_outside:
        lines.append(f"  Pills outside all compartments: {pills_outside}")
    print("\n".join(lines), flush=True)


DUPLICATE_IOU = 0.5  # same-class boxes overlapping more than this are one object


def iou(a, b):
    """Overlap of two centre-based boxes: intersection area / union area (0..1)."""
    ax1, ay1, ax2, ay2 = a["x"] - a["width"] / 2, a["y"] - a["height"] / 2, a["x"] + a["width"] / 2, a["y"] + a["height"] / 2
    bx1, by1, bx2, by2 = b["x"] - b["width"] / 2, b["y"] - b["height"] / 2, b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    inter = max(0, min(ax2, bx2) - max(ax1, bx1)) * max(0, min(ay2, by2) - max(ay1, by1))
    union = a["width"] * a["height"] + b["width"] * b["height"] - inter
    return inter / union if union > 0 else 0


def drop_duplicates(preds):
    """The RF-DETR model sometimes puts two boxes on one object (e.g. a pill at 93% and 57%).
    Keep only the most confident box among same-class boxes that overlap a lot."""
    kept = []
    for p in sorted(preds, key=lambda p: -p["confidence"]):
        if all(k["class"] != p["class"] or iou(k, p) <= DUPLICATE_IOU for k in kept):
            kept.append(p)
    return kept


ROWS, COLS = 4, 3  # the 12 markers sit on a 4 (down) x 3 (across) grid
ROW_NAMES, COL_NAMES = ["top", "middle", "bottom"], ["left", "right"]


def find_compartments(preds):
    """Use the 12 marker centres to outline the 3 (down) x 2 (across) compartments.

    Markers are sorted top-to-bottom into 4 rows of 3, then each row left-to-right.
    Compartment (r, c) is the area between markers [r][c], [r][c+1], [r+1][c+1], [r+1][c].
    Returns (list of compartments, note). Vertices are in image pixels, in the order
    top-left, top-right, bottom-right, bottom-left.
    """
    markers = [p for p in preds if p["class"] == "marker"]
    if len(markers) < ROWS * COLS:
        return [], f"Found {len(markers)} markers; need {ROWS * COLS} to outline the compartments."
    note = ""
    if len(markers) > ROWS * COLS:
        note = f"Found {len(markers)} markers; used the {ROWS * COLS} most confident."
        markers = sorted(markers, key=lambda m: -m["confidence"])[:ROWS * COLS]
    pts = sorted(((round(m["x"]), round(m["y"])) for m in markers), key=lambda p: p[1])
    grid = [sorted(pts[r * COLS:(r + 1) * COLS]) for r in range(ROWS)]
    compartments = []
    for r in range(ROWS - 1):
        for c in range(COLS - 1):
            tl, tr = grid[r][c], grid[r][c + 1]
            br, bl = grid[r + 1][c + 1], grid[r + 1][c]
            compartments.append({
                "id": len(compartments) + 1,
                "name": f"{ROW_NAMES[r]} {COL_NAMES[c]}",
                "vertices": [list(tl), list(tr), list(br), list(bl)],
            })
    return compartments, note


def count_pills(compartments, preds):
    """Put each pill in the compartment that contains its centre.

    Sets c["pills"] (count) on every compartment, adds p["compartment"] (id, or None) to
    every pill, and returns the number of pills outside all compartments.
    """
    polys = [(c, np.array(c["vertices"], np.float32)) for c in compartments]
    for c in compartments:
        c["pills"] = 0
    outside = 0
    for p in preds:
        if p["class"] != "pill":
            continue
        p["compartment"] = None
        for c, poly in polys:
            if cv2.pointPolygonTest(poly, (float(p["x"]), float(p["y"])), False) >= 0:
                c["pills"] += 1
                p["compartment"] = c["id"]
                break
        if p["compartment"] is None:
            outside += 1
    return outside




class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        else:
            self._send(404, b"Not found", "text/plain")

    def do_POST(self):
        url = urlparse(self.path)
        if url.path != "/detect":
            return self._send(404, b"Not found", "text/plain")
        try:
            data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            # optional ?at=2026-11-30T21:00 to test the medicine check at another time
            q = parse_qs(url.query)
            at = q.get("at", [""])[0]
            check_time = datetime.fromisoformat(at) if at else None
            out = detect(data, check_time, annotate=q.get("annotate") == ["1"], quiet=q.get("quiet") == ["1"])
            self._send(200, json.dumps(out).encode(), "application/json")
        except Exception as e:  # report to the page instead of crashing the server
            self._send(400, json.dumps({"error": str(e)}).encode(), "application/json")


if __name__ == "__main__":
    print(f"mmd running at http://{HOST}:{PORT}  (Ctrl+C to stop)")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
