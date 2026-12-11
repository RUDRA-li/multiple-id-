
import os
import json
import threading
import uuid
import random
from pathlib import Path
from datetime import datetime
from flask import Flask, render_template, request, jsonify
from instagrapi import Client

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-secret-key")
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

DATA_FILE = Path(os.environ.get("CONFIG_FILE", "config.json"))
state_lock = threading.RLock()
clients_lock = threading.RLock()
clients = {}  # Session credentials remain memory-only
client_operation_locks = {}
monitors = {}
groups = []

sender_thread = None
sender_stop = threading.Event()
sender_lock = threading.Lock()
sender_running = False
sender_target = ""
logs = []

# Guided account/group rotation.
# Each step prepares a batch for review; it does not send automatically.
rotation_lock = threading.RLock()
rotation = {
    "running": False,
    "queue": [],
    "index": 0,
    "current": None,
}


def log(message, level="INFO"):
    with state_lock:
        logs.append({
            "time": datetime.now().strftime("%H:%M:%S"),
            "level": level,
            "message": str(message)
        })
        del logs[:-250]


def safe_group(group):
    return {
        "id": group.get("id"),
        "account": group.get("account", ""),
        "thread_id": group.get("thread_id", ""),
        "locked_name": group.get("locked_name", ""),
        "interval": group.get("interval", 15),
        "messages": group.get("messages", []),
        "message_type": group.get("message_type", "sequential"),
        "min_delay": group.get("min_delay", 6),
        "max_delay": group.get("max_delay", 7),
        "current_name": group.get("current_name", "—"),
        "monitor_running": group.get("monitor_running", False),
        "last_checked": group.get("last_checked", "—"),
    }


def save_config():
    with state_lock:
        payload = {"groups": [safe_group(g) for g in groups]}

    try:
        DATA_FILE.write_text(
            json.dumps(payload, indent=2),
            encoding="utf-8"
        )
    except Exception as exc:
        log(f"Could not save settings: {exc}", "ERROR")


def load_config():
    global groups

    if not DATA_FILE.exists():
        return

    try:
        payload = json.loads(
            DATA_FILE.read_text(encoding="utf-8")
        )

        loaded = payload.get("groups", [])
        groups = []

        for item in loaded:
            group = safe_group(item)
            group["id"] = (
                group.get("id") or uuid.uuid4().hex[:10]
            )
            group["monitor_running"] = False
            groups.append(group)

    except Exception as exc:
        log(f"Could not load saved settings: {exc}", "ERROR")


# ---------------------------------------------------------
# GROUP NAME MONITOR
# ---------------------------------------------------------

def monitor_worker(group_id, stop_event):
    log(f"Monitor started for configuration {group_id}.")

    try:
        while not stop_event.is_set():

            with state_lock:
                group = next(
                    (g for g in groups if g["id"] == group_id),
                    None
                )
                snapshot = dict(group) if group else None

            if not snapshot:
                break

            with clients_lock:
                client = clients.get(snapshot["account"])
                operation_lock = client_operation_locks.get(
                    snapshot["account"]
                )

            if client is None or operation_lock is None:
                log(
                    f"{snapshot['account']}: disconnected; monitor paused.",
                    "WARN"
                )
                break

            try:
                with operation_lock:
                    thread_info = client.direct_thread(
                        snapshot["thread_id"]
                    )

                current = (
                    getattr(thread_info, "thread_title", None)
                    or "(no group title)"
                )

                with state_lock:
                    live = next(
                        (g for g in groups if g["id"] == group_id),
                        None
                    )

                    if live:
                        live["current_name"] = current
                        live["last_checked"] = datetime.now().strftime(
                            "%H:%M:%S"
                        )

                if current != snapshot["locked_name"]:

                    log(
                        f"{snapshot['account']} / "
                        f"{snapshot['thread_id']}: group title changed "
                        f"to '{current}'. Restoring locked name.",
                        "WARN"
                    )

                    with operation_lock:
                        client.direct_thread_update_title(
                            snapshot["thread_id"],
                            snapshot["locked_name"]
                        )

                    with state_lock:
                        live = next(
                            (g for g in groups if g["id"] == group_id),
                            None
                        )

                        if live:
                            live["current_name"] = snapshot["locked_name"]

                    log(
                        f"{snapshot['account']} / "
                        f"{snapshot['thread_id']}: group name restored "
                        f"to '{snapshot['locked_name']}'.",
                        "SUCCESS"
                    )

                else:
                    log(
                        f"{snapshot['account']} / "
                        f"{snapshot['thread_id']}: group name matches."
                    )

            except Exception as exc:
                log(
                    f"Monitor error for {snapshot['thread_id']}: {exc}",
                    "ERROR"
                )

            stop_event.wait(
                max(5, min(300, int(snapshot["interval"])))
            )

    finally:
        with state_lock:
            live = next(
                (g for g in groups if g["id"] == group_id),
                None
            )

            if live:
                live["monitor_running"] = False

            monitors.pop(group_id, None)

        log(f"Monitor stopped for configuration {group_id}.")


# ---------------------------------------------------------
# EXISTING SINGLE-GROUP REPEAT SENDER
# ---------------------------------------------------------

def sender_worker(
    group_snapshot,
    messages,
    mode,
    min_delay,
    max_delay
):
    global sender_running, sender_target

    sent = 0
    account = group_snapshot["account"]
    thread_id = group_snapshot["thread_id"]

    log(
        f"Repeat sender started for @{account} / "
        f"{thread_id} with {len(messages)} message(s)."
    )

    try:
        with clients_lock:
            client = clients.get(account)
            operation_lock = client_operation_locks.get(account)

        if client is None or operation_lock is None:
            log(
                "Sender stopped: assigned account is disconnected.",
                "ERROR"
            )
            return

        cycle = 0

        while not sender_stop.is_set():
            cycle += 1
            queue = list(messages)

            if mode == "random":
                random.shuffle(queue)

            log(f"@{account}: starting message cycle #{cycle}.")

            for index, message in enumerate(queue, start=1):

                if sender_stop.is_set():
                    break

                try:
                    with operation_lock:
                        client.direct_send(
                            message,
                            thread_ids=[thread_id]
                        )

                    sent += 1

                    log(
                        f"@{account}: cycle {cycle}, "
                        f"message {index}/{len(queue)} sent. "
                        f"Total: {sent}.",
                        "SUCCESS"
                    )

                except Exception as exc:
                    log(
                        f"Send failed for @{account} / "
                        f"{thread_id}: {exc}",
                        "ERROR"
                    )
                    sender_stop.set()
                    break

                delay = random.randint(min_delay, max_delay)

                log(f"Sender waiting {delay} seconds.")

                if sender_stop.wait(delay):
                    break

        log(
            f"Sender stopped for @{account}. "
            f"Total messages sent: {sent}."
        )

    finally:
        with state_lock:
            sender_running = False
            sender_target = ""


def stop_sender():
    global sender_running

    sender_stop.set()
    thread = sender_thread

    if (
        thread
        and thread.is_alive()
        and thread is not threading.current_thread()
    ):
        thread.join(timeout=3)

    with state_lock:
        sender_running = False


# ---------------------------------------------------------
# GUIDED ACCOUNT/GROUP ROTATION
# ---------------------------------------------------------

def build_rotation_step(index):
    """
    Prepare one 3–4 message batch for the current
    account/group configuration. No messages are sent here.
    """

    with rotation_lock:
        if (
            not rotation["running"]
            or index >= len(rotation["queue"])
        ):
            return None

        group_id = rotation["queue"][index]

    with state_lock:
        group = next(
            (g for g in groups if g["id"] == group_id),
            None
        )

        snapshot = dict(group) if group else None

    if not snapshot:
        return None

    messages = list(snapshot.get("messages", []))

    if snapshot.get("message_type") == "random":
        random.shuffle(messages)

    batch_size = min(
        len(messages),
        random.randint(3, 4)
    )

    batch = messages[:batch_size]

    return {
        "position": index + 1,
        "total": len(rotation["queue"]),
        "group_id": snapshot["id"],
        "account": snapshot["account"],
        "thread_id": snapshot["thread_id"],
        "locked_name": snapshot["locked_name"],
        "messages": batch,
        "message_count": len(batch),
        "requires_approval": True,
    }


def stop_rotation():
    with rotation_lock:
        rotation.update({
            "running": False,
            "queue": [],
            "index": 0,
            "current": None
        })


# ---------------------------------------------------------
# MONITOR MANAGEMENT
# ---------------------------------------------------------

def stop_all_monitors():
    with state_lock:
        active = list(monitors.items())

    for _, item in active:
        item["stop"].set()

    for _, item in active:
        thread = item.get("thread")

        if (
            thread
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=2)

    with state_lock:
        for group in groups:
            group["monitor_running"] = False

        monitors.clear()


# ---------------------------------------------------------
# MAIN ROUTES
# ---------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


@app.get("/health")
def health():
    return jsonify({"ok": True})


# ---------------------------------------------------------
# INSTAGRAM LOGIN
# ---------------------------------------------------------

@app.post("/api/sessions/login")
def api_sessions_login():
    data = request.get_json(silent=True) or {}

    session_ids = data.get("session_ids", [])

    if isinstance(session_ids, str):
        session_ids = [
            x.strip()
            for x in session_ids.split(",")
            if x.strip()
        ]

    if not isinstance(session_ids, list):
        return jsonify({
            "ok": False,
            "error": "Provide comma-separated session IDs."
        }), 400

    session_ids = [
        str(x).strip()
        for x in session_ids
        if str(x).strip()
    ]

    if not session_ids:
        return jsonify({
            "ok": False,
            "error": "Enter at least one session ID."
        }), 400

    if len(session_ids) > 10:
        return jsonify({
            "ok": False,
            "error": "A maximum of 10 sessions can be connected at once."
        }), 400

    connected = []
    failed = []

    for index, session_id in enumerate(session_ids, start=1):
        try:
            client = Client()
            client.login_by_sessionid(session_id)

            username = client.username or f"Account {index}"

            with clients_lock:
                clients[username] = client
                client_operation_locks.setdefault(
                    username,
                    threading.RLock()
                )

            connected.append(username)
            log(f"Connected Instagram account @{username}.")

        except Exception as exc:
            failed.append(str(exc))
            log(
                f"A session could not be connected: {exc}",
                "ERROR"
            )

    return jsonify({
        "ok": bool(connected),
        "connected": connected,
        "failed": failed
    }), (200 if connected else 400)


@app.post("/api/sessions/logout")
def api_sessions_logout():
    stop_all_monitors()
    stop_sender()
    stop_rotation()

    with clients_lock:
        count = len(clients)
        clients.clear()
        client_operation_locks.clear()

    log(
        f"Disconnected {count} account(s). "
        "Session credentials cleared from memory."
    )

    return jsonify({"ok": True})


# ---------------------------------------------------------
# GROUP CONFIGURATION
# ---------------------------------------------------------

@app.get("/api/groups")
def api_groups_get():
    with state_lock:
        return jsonify({
            "ok": True,
            "groups": [safe_group(g) for g in groups]
        })


@app.post("/api/groups")
def api_groups_save():
    global groups

    data = request.get_json(silent=True) or {}
    incoming = data.get("groups", [])

    if not isinstance(incoming, list) or len(incoming) > 100:
        return jsonify({
            "ok": False,
            "error": "Provide up to 100 group configurations."
        }), 400

    validated = []

    with clients_lock:
        connected = set(clients)

    for item in incoming:
        if not isinstance(item, dict):
            continue

        account = str(item.get("account", "")).strip()
        thread_id = str(item.get("thread_id", "")).strip()
        locked_name = str(item.get("locked_name", "")).strip()

        if not (account and thread_id and locked_name):
            continue

        if account not in connected:
            return jsonify({
                "ok": False,
                "error": (
                    f"Connect @{account} before assigning its groups."
                )
            }), 400

        try:
            interval = int(item.get("interval", 15))
            min_delay = int(item.get("min_delay", 6))
            max_delay = int(item.get("max_delay", 7))

        except (TypeError, ValueError):
            return jsonify({
                "ok": False,
                "error": "Intervals and delay values must be whole numbers."
            }), 400

        if not 5 <= interval <= 300:
            return jsonify({
                "ok": False,
                "error": "Name-check interval must be 5–300 seconds."
            }), 400

        if not 1 <= min_delay <= max_delay <= 3600:
            return jsonify({
                "ok": False,
                "error": (
                    "Preparation delays must be 1–3600 seconds, "
                    "minimum first."
                )
            }), 400

        messages = item.get("messages", [])

        if isinstance(messages, str):
            messages = [
                x.strip()
                for x in messages.replace("\n", ",").split(",")
                if x.strip()
            ]

        messages = (
            [str(x).strip() for x in messages if str(x).strip()]
            if isinstance(messages, list)
            else []
        )

        mode = item.get("message_type", "sequential")

        if mode not in ("sequential", "random"):
            mode = "sequential"

        old = next(
            (g for g in groups if g.get("id") == item.get("id")),
            None
        )

        validated.append({
            "id": (
                (old or {}).get("id")
                or str(item.get("id") or uuid.uuid4().hex[:10])
            ),
            "account": account,
            "thread_id": thread_id,
            "locked_name": locked_name,
            "interval": interval,
            "messages": messages,
            "message_type": mode,
            "min_delay": min_delay,
            "max_delay": max_delay,
            "current_name": (old or {}).get("current_name", "—"),
            "monitor_running": (old or {}).get(
                "monitor_running", False
            ),
            "last_checked": (old or {}).get("last_checked", "—")
        })

    stop_all_monitors()

    with state_lock:
        groups = validated

    save_config()

    log(
        f"Saved {len(validated)} session/group configuration(s)."
    )

    return jsonify({
        "ok": True,
        "groups": [safe_group(g) for g in groups]
    })


# ---------------------------------------------------------
# EXISTING SENDER START / STOP
# ---------------------------------------------------------

@app.post("/api/send/start")
def api_send_start():
    global sender_thread, sender_running, sender_target

    data = request.get_json(silent=True) or {}
    group_id = str(data.get("group_id", "")).strip()

    with state_lock:
        group = next(
            (g for g in groups if g["id"] == group_id),
            None
        )
        snapshot = dict(group) if group else None

    if not snapshot:
        return jsonify({
            "ok": False,
            "error": "Select and save one group first."
        }), 400

    messages = snapshot.get("messages", [])

    if not messages:
        return jsonify({
            "ok": False,
            "error": "Save messages in the selected group's planner first."
        }), 400

    with clients_lock:
        connected = snapshot["account"] in clients

    if not connected:
        return jsonify({
            "ok": False,
            "error": "Connect the account assigned to this group first."
        }), 400

    with sender_lock:
        if sender_thread and sender_thread.is_alive():
            return jsonify({
                "ok": False,
                "error": (
                    "A sender is already running. "
                    "Stop it before starting another."
                )
            }), 409

        sender_stop.clear()

        with state_lock:
            sender_running = True
            sender_target = group_id

        sender_thread = threading.Thread(
            target=sender_worker,
            args=(
                snapshot,
                list(messages),
                snapshot.get("message_type", "sequential"),
                int(snapshot.get("min_delay", 6)),
                int(snapshot.get("max_delay", 7))
            ),
            daemon=True
        )

        sender_thread.start()

    log(
        f"Repeat sender activated for one selected group: "
        f"{snapshot['thread_id']}."
    )

    return jsonify({
        "ok": True,
        "count": len(messages)
    })


@app.post("/api/send/stop")
def api_send_stop():
    stop_sender()
    log("Sender stop requested.")
    return jsonify({"ok": True})


# ---------------------------------------------------------
# NEW ROTATION ROUTES
# ---------------------------------------------------------

@app.post("/api/rotation/start")
def api_rotation_start():
    """
    Build the ordered account/group rotation.
    This route prepares the first batch; it does not send messages.
    """

    with state_lock:
        configured = [dict(g) for g in groups]

    if not configured:
        return jsonify({
            "ok": False,
            "error": (
                "Add and save at least one session/group "
                "configuration first."
            )
        }), 400

    with clients_lock:
        connected = set(clients)

    missing = sorted({
        g["account"]
        for g in configured
        if g["account"] not in connected
    })

    if missing:
        return jsonify({
            "ok": False,
            "error": "Reconnect these accounts: " + ", ".join(missing)
        }), 400

    empty = [
        g["thread_id"]
        for g in configured
        if not g.get("messages")
    ]

    if empty:
        return jsonify({
            "ok": False,
            "error": (
                "Add messages to every group before starting rotation."
            )
        }), 400

    with rotation_lock:
        if rotation["running"]:
            return jsonify({
                "ok": False,
                "error": "Rotation is already running."
            }), 409

        rotation.update({
            "running": True,
            "queue": [g["id"] for g in configured],
            "index": 0,
            "current": None,
        })

    step = build_rotation_step(0)

    with rotation_lock:
        rotation["current"] = step

    log(
        f"Guided rotation started for {len(configured)} "
        "account/group configuration(s). "
        "No messages sent automatically."
    )

    return jsonify({
        "ok": True,
        "step": step
    })


@app.get("/api/rotation/current")
def api_rotation_current():
    with rotation_lock:
        step = (
            dict(rotation["current"])
            if rotation.get("current")
            else None
        )
        running = rotation["running"]

    return jsonify({
        "ok": True,
        "running": running,
        "step": step
    })


@app.post("/api/rotation/next")
def api_rotation_next():
    """
    Move to the next configured account/group only after
    the current batch has been reviewed/handled.
    """

    data = request.get_json(silent=True) or {}
    completed_group_id = str(
        data.get("completed_group_id", "")
    ).strip()

    with rotation_lock:
        if not rotation["running"]:
            return jsonify({
                "ok": False,
                "error": "No rotation is running."
            }), 409

        current = rotation.get("current") or {}

        if (
            not completed_group_id
            or completed_group_id != current.get("group_id")
        ):
            return jsonify({
                "ok": False,
                "error": (
                    "Confirm the current account/group "
                    "before advancing."
                )
            }), 400

        next_index = rotation["index"] + 1

        if next_index >= len(rotation["queue"]):
            rotation.update({
                "running": False,
                "current": None,
                "index": 0,
                "queue": []
            })

            log("Guided rotation completed.", "SUCCESS")

            return jsonify({
                "ok": True,
                "completed": True,
                "step": None
            })

        rotation["index"] = next_index

    step = build_rotation_step(next_index)

    with rotation_lock:
        rotation["current"] = step

    log(
        f"Rotation advanced to @{step['account']} / "
        f"{step['thread_id']}. "
        "Review the prepared batch before proceeding."
    )

    return jsonify({
        "ok": True,
        "completed": False,
        "step": step
    })


@app.post("/api/rotation/stop")
def api_rotation_stop():
    stop_rotation()
    log("Guided rotation stopped by user.")
    return jsonify({"ok": True})


# ---------------------------------------------------------
# GROUP MONITOR START / STOP
# ---------------------------------------------------------

@app.post("/api/monitor/start")
def api_monitor_start():
    with state_lock:
        configured = list(groups)

    if not configured:
        return jsonify({
            "ok": False,
            "error": (
                "Add and save at least one session/group "
                "configuration first."
            )
        }), 400

    with clients_lock:
        connected = set(clients)

    missing = sorted({
        g["account"]
        for g in configured
        if g["account"] not in connected
    })

    if missing:
        return jsonify({
            "ok": False,
            "error": "Reconnect these accounts: " + ", ".join(missing)
        }), 400

    started = 0

    with state_lock:
        for group in configured:
            gid = group["id"]

            if gid in monitors:
                continue

            stop_event = threading.Event()

            thread = threading.Thread(
                target=monitor_worker,
                args=(gid, stop_event),
                daemon=True
            )

            monitors[gid] = {
                "thread": thread,
                "stop": stop_event
            }

            group["monitor_running"] = True
            thread.start()
            started += 1

    log(f"Started {started} independent group monitor(s).")

    return jsonify({
        "ok": True,
        "started": started
    })


@app.post("/api/monitor/stop")
def api_monitor_stop():
    stop_all_monitors()
    log("All group monitors stopped.")
    return jsonify({"ok": True})


# ---------------------------------------------------------
# LIVE DASHBOARD STATE
# ---------------------------------------------------------

@app.get("/api/state")
def api_state():
    with clients_lock:
        accounts = sorted(clients.keys())

    with state_lock:
        group_data = [safe_group(g) for g in groups]
        log_data = list(logs)

    with rotation_lock:
        rotation_data = {
            "running": rotation["running"],
            "position": (
                rotation["index"] + 1
                if rotation["running"]
                else 0
            ),
            "total": len(rotation["queue"]),
            "current": (
                dict(rotation["current"])
                if rotation.get("current")
                else None
            ),
        }

    return jsonify({
        "ok": True,
        "accounts": accounts,
        "groups": group_data,
        "monitor_running": bool(monitors),
        "sender_running": sender_running,
        "sender_target": sender_target,
        "rotation": rotation_data,
        "logs": log_data
    })


@app.post("/api/logs/clear")
def api_clear_logs():
    with state_lock:
        logs.clear()

    return jsonify({"ok": True})


load_config()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000)),
        debug=False
    )
