r"""Watch the pill box: every 10 s, check the newest camera snapshot with the mmd model and,
when today's medicine was missed, tell the Home EverNest room dashboard (the avatar speaks the
warning and the dashboard switches to the medicine view with this photo).

Snapshots arrive the same way as the living-room camera's: "snapshot" events from the camera
board at 192.168.1.219:7000, each {"name": ..., "timestamp": ..., "image": ...}. Only those
named "pill-box" are checked ("human-detector" ones are for the fall / pain analysis). The
newest is sent to the mmd server (server.py, which must be running), and the drawn result is
saved as C:\Users\qiaos\VLM\mmd_check.jpg for the dashboard.

Start (after server.py and the dashboard are running):
    cd C:\Users\qiaos\MMD; python watch_board.py
Test without the board (uses sample photos; --at pretends it's another time):
    python watch_board.py --test-images med-images\img1.jpg --at 2026-12-01T21:00 --count 3
"""
import argparse
import base64
import json
import os
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

# The camera board. start_all.ps1 -BoardIp sets BOARD_URL; run by hand, the default is used.
BOARD_URL = os.environ.get("BOARD_URL", "http://192.168.1.219:7000")
SNAPSHOT_EVENT = "snapshot"            # same event the living-room analysis listens to
# Payload: {"name": ..., "timestamp": ..., "image": ...}. Only the pill-box camera's snapshots
# come to mmd; "human-detector" ones go to the fall / pain analysis (human_detect_analyze.py).
PILL_BOX = "pill-box"
CHECK_EVERY_S = 10                     # check the newest snapshot this often
REMIND_EVERY_S = 30 * 60               # while still missed, remind again after 30 minutes
# "Check medicine again" on the dashboard skips the 30-minute wait: the watcher waits for the
# next pill-box snapshot (one taken after the click) and checks it at once; a missed dose is
# announced again straight away. If no new snapshot comes within RECHECK_WAIT_S (the camera
# sends one every 10 s), the dashboard is told so; an older snapshot is never used.
RECHECK_WAIT_S = 30
MMD_URL = "http://127.0.0.1:8000/detect"
DASHBOARD = os.environ.get("MMD_DASHBOARD_URL", "http://127.0.0.1:8765")
DASHBOARD_ALERT_URL = DASHBOARD + "/api/alert"
DASHBOARD_PILLBOX_URL = DASHBOARD + "/api/pillbox"    # latest check / "Check medicine again" clicks
RESULT_IMAGE = Path(r"C:\Users\qiaos\VLM\mmd_check.jpg")   # the dashboard shows this picture
DAY_SHORT = {"Monday": "Mon", "Tuesday": "Tue", "Wednesday": "Wed", "Thursday": "Thu",
             "Friday": "Fri", "Saturday": "Sat", "Sunday": "Sun"}

# Talk to the local servers directly, never through a system proxy.
_local = urllib.request.build_opener(urllib.request.ProxyHandler({}))

latest = {"image": None, "seq": 0, "received": 0.0}   # newest pill-box snapshot, and when it came
latest_lock = threading.Lock()
reminded = {"messages": None, "at": 0.0}   # last reminder sent, to repeat at most every 30 min
TEST_AT = None                         # test mode: pretend checks happen at this time


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def check_photo(image_bytes, at=None):
    """Send one photo to the mmd server; returns its JSON result (with the drawn picture)."""
    query = "annotate=1&quiet=1" + (f"&at={at}" if at else "")
    req = urllib.request.Request(f"{MMD_URL}?{query}", data=image_bytes,
                                 headers={"Content-Type": "application/octet-stream"})
    with _local.open(req, timeout=60) as r:
        return json.loads(r.read())


def save_result_image(b64):
    tmp = RESULT_IMAGE.with_suffix(".tmp")
    tmp.write_bytes(base64.b64decode(b64))
    os.replace(tmp, RESULT_IMAGE)      # swap in whole, so the dashboard never gets half a file


def medicine_alert(result):
    """The alert for the dashboard: the warning(s) to speak, plus what the medicine view shows."""
    check = result["check"]
    missed = check.get("missed") or []          # e.g. ["morning", "evening"]
    total = sum(c["pills"] for c in result["compartments"])
    per_box = " · ".join(f"{'/'.join(DAY_SHORT[d] for d in c['days'])} {c['pills']}"
                         for c in result["compartments"])
    today = next(d for d in result["days"] if d["day"] == check["weekday"])
    n = today["pills"]
    return {
        "message": " ".join(check["messages"]),
        "kind": "medicine",
        "detail": {
            "title": f"Missed taking {' and '.join(missed)} medicine!!",
            "lines": [
                f"Today is {check['weekday']}: compartment {today['compartment']} ({today['name']}) "
                f"still has {n} pill{'' if n == 1 else 's'}",
                f"Pill box: {total} pills in total ({per_box})",
            ],
        },
    }


def send_to_dashboard(alert):
    req = urllib.request.Request(DASHBOARD_ALERT_URL, data=json.dumps(alert).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with _local.open(req, timeout=3) as r:
            r.read()
        return True
    except OSError as e:
        log(f"  (couldn't reach the dashboard: {e})")
        return False


def report(status, summary, recheck=False):
    """Tell the dashboard how the latest check went (shown after "Check medicine again").
    Returns when "Check medicine again" was last clicked (0 if unknown)."""
    req = urllib.request.Request(DASHBOARD_PILLBOX_URL, headers={"Content-Type": "application/json"},
                                 data=json.dumps({"status": status, "summary": summary, "recheck": recheck}).encode())
    try:
        with _local.open(req, timeout=3) as r:
            return float(json.loads(r.read()).get("recheck_at") or 0)
    except (OSError, ValueError):
        return 0.0


def recheck_requested_at():
    """When "Check medicine again" was last clicked on the dashboard (0 if never / not reachable)."""
    try:
        with _local.open(DASHBOARD_PILLBOX_URL, timeout=2) as r:
            return float(json.loads(r.read()).get("recheck_at") or 0)
    except (OSError, ValueError):
        return 0.0


def process(image_bytes, at=None, recheck=False):
    """Check one pill-box snapshot. recheck=True ("Check medicine again"): announce a missed dose
    even within 30 minutes of the last reminder."""
    try:
        result = check_photo(image_bytes, at)
    except OSError as e:
        log(f"mmd server not reachable ({e}); is server.py running?")
        report("error", "The pill-box check isn't working: the mmd server (server.py) is not running.", recheck)
        return
    if "error" in result:
        log(f"mmd couldn't read the snapshot: {result['error']}")
        report("error", "The pill-box photo couldn't be read.", recheck)
        return
    markers = sum(p["class"] == "marker" for p in result["predictions"])
    pills = sum(p["class"] == "pill" for p in result["predictions"])
    # No pill box in view (no markers or pills), or not all 12 markers seen: skip this one
    # and wait for the next snapshot.
    if not result["compartments"]:
        log(f"skipped: {markers} markers, {pills} pills (pill box not fully in view)")
        report("skipped", f"The pill box isn't fully in view ({markers} of 12 markers seen).", recheck)
        return
    if result.get("annotated_jpg"):
        save_result_image(result["annotated_jpg"])
    check = result["check"]
    log(f"{check['summary']} {markers} markers, {pills} pills -> {check['status']}"
        + ("  (Check medicine again)" if recheck else ""))
    if check["status"] != "missed":
        reminded.update(messages=None, at=0.0)       # taken (or not due yet): start fresh
        report("ok", f"No missed medicine. {check['summary']}", recheck)
        return
    now = time.monotonic()
    if not recheck and check["messages"] == reminded["messages"] and now - reminded["at"] < REMIND_EVERY_S:
        left = REMIND_EVERY_S - (now - reminded["at"])
        log(f"  still missed; already reminded, next reminder in {left / 60:.0f} min")
        report("missed", f"Still missed; next reminder in {left / 60:.0f} min. {check['summary']}", recheck)
        return
    alert = medicine_alert(result)
    log(f"  ALERT: {alert['message']}")
    if send_to_dashboard(alert):
        reminded.update(messages=check["messages"], at=now)
    report("missed", f"Still missed; reminded again. {check['summary']}", recheck)


def on_snapshot(data):
    """A snapshot from the board: keep it as the newest if it's from the pill-box camera."""
    if not isinstance(data, dict) or data.get("name") != PILL_BOX:
        return                         # another device's (e.g. "human-detector", for Qwen)
    image = data.get("image")
    if isinstance(image, (bytes, bytearray)):
        keep_snapshot(bytes(image))


def keep_snapshot(image):
    with latest_lock:
        latest["image"], latest["seq"], latest["received"] = image, latest["seq"] + 1, time.time()


def worker(stop=None):
    """Every CHECK_EVERY_S, check the newest snapshot (if a new one came in). Once a second, also
    look for a "Check medicine again" click: then wait for the next snapshot and check it at once."""
    seen, last_check = 0, 0.0
    handled = recheck_requested_at()       # clicks from before this start don't count
    pending = None                         # time of a click not yet acted on
    while not (stop and stop.is_set()):
        clicked = recheck_requested_at()
        if clicked > handled:
            handled, pending = clicked, clicked
            log("'Check medicine again' clicked on the dashboard: checking the next pill-box snapshot")
        with latest_lock:
            image, seq, received = latest["image"], latest["seq"], latest["received"]
        if pending and image is not None and received >= pending:   # the first snapshot after the click
            seen, last_check, pending = seq, time.monotonic(), None
            process(image, TEST_AT, recheck=True)
        elif pending and time.time() - pending > RECHECK_WAIT_S:
            pending = None
            log(f"'Check medicine again': no new pill-box snapshot in {RECHECK_WAIT_S} s")
            report("error", f"No new photo from the pill-box camera in {RECHECK_WAIT_S} s. Is it switched on?", True)
        elif pending:
            pass                       # waiting for the next snapshot; no routine check meanwhile
        elif image is not None and seq != seen and time.monotonic() - last_check >= CHECK_EVERY_S:
            seen, last_check = seq, time.monotonic()
            process(image, TEST_AT)
        time.sleep(1)


def watch_board():
    import socketio                    # same library the living-room analysis uses
    sio = socketio.Client()

    @sio.event
    def connect():
        log(f"Connected to {BOARD_URL}, waiting for '{SNAPSHOT_EVENT}' events named '{PILL_BOX}' "
            f"(checked every {CHECK_EVERY_S} s)...")

    @sio.event
    def disconnect():
        log("Disconnected from the board.")

    sio.on(SNAPSHOT_EVENT, on_snapshot)
    threading.Thread(target=worker, daemon=True).start()
    sio.connect(BOARD_URL)
    sio.wait()


def watch_test_images(paths, at, count):
    """Stand-in for the board: feed sample photos in as snapshots every CHECK_EVERY_S, checked by
    the same worker (so "Check medicine again" on the dashboard works in test mode too)."""
    global TEST_AT
    TEST_AT = at
    log(f"Test mode: {len(paths)} photo(s), one every {CHECK_EVERY_S} s"
        + (f", pretending it's {at}" if at else ""))
    stop = threading.Event()
    threading.Thread(target=worker, args=(stop,), daemon=True).start()
    for i in range(count):
        path = paths[i % len(paths)]
        log(f"test snapshot: {path}")
        keep_snapshot(Path(path).read_bytes())
        time.sleep(CHECK_EVERY_S)
    stop.set()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--test-images", nargs="+", metavar="JPG", help="use these photos instead of the board")
    ap.add_argument("--at", help="pretend the check happens at this time, e.g. 2026-12-01T21:00 (test mode)")
    ap.add_argument("--count", type=int, default=10**9, help="stop after this many test photos")
    a = ap.parse_args()
    try:
        if a.test_images:
            watch_test_images(a.test_images, a.at, a.count)
        else:
            watch_board()
    except KeyboardInterrupt:
        pass
