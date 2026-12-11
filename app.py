
import os
import json
import threading
import uuid
import random
from pathlib import Path
from datetime import datetime
from flask import Flask, render_template, request, jsonify
from instagrapi import Client

APP_NAME = "Dracula Bot"

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get(
    "SECRET_KEY", "change-this-secret-key"
)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

DATA_FILE = Path(os.environ.get("CONFIG_FILE", "config.json"))

state_lock = threading.RLock()
clients_lock = threading.RLock()

# Session credentials remain memory-only.
clients = {}
client_operation_locks = {}
account_order = []

# Independent group monitors.
monitors = {}
groups = []

# Existing single-group sender.
sender_thread = None
sender_stop = threading.Event()
sender_lock = threading.Lock()
sender_running = False
sender_target = ""

# Account/group rotation controller.
rotation_thread = None
rotation_stop = threading.Event()
rotation_lock = threading.RLock()
rotation_approval = threading.Event()

rotation_running = False
rotation_waiting = False
rotation_active = {}
rotation_index = 0
rotation_cycle = 0
rotation_items = []
rotation_batch = []
rotation_switch_delay = 5
rotation_progress = "Idle"

logs = []


# -------------------------------------
# LOGGING
# -------------------------------------

def log(message, level="INFO"):
    with state_lock:
        logs.append({
            "time": datetime.now().strftime("%H:%M:%S"),
            "level": level,
            "message": str(message)
        })
        del logs[:-250]


# -------------------------------------
# GROUP CONFIGURATION
# -------------------------------------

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
        "last_checked": group.get("last_checked", "—")
    }


def save_config():
    with state_lock:
        payload = {
            "groups": [safe_group(g) for g in groups]
        }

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

        groups = []

        for item in payload.get("groups", []):
            group = safe_group(item)
            group["id"] = (
                group.get("id") or uuid.uuid4().hex[:10]
            )
            group["monitor_running"] = False
            groups.append(group)

    except Exception as exc:
        log(f"Could not load saved settings: {exc}", "ERROR")


# -------------------------------------
# ACCOUNT HELPERS
# -------------------------------------

def get_client(account):
    with clients_lock:
        return (
            clients.get(account),
            client_operation_locks.get(account)
        )


def get_rotation_items():
    """
    Build the order:
    Thread 1 / Account 1
    Thread 1 / Account 2
    Thread 2 / Account 1
    Thread 2 / Account 2

    A separate saved configuration is required for
    each account/thread combination.
    """

    with state_lock:
        configured = [dict(g) for g in groups]

    with clients_lock:
        ordered_accounts = [
            account for account in account_order
            if account in clients
        ]

        for account in clients:
            if account not in ordered_accounts:
                ordered_accounts.append(account)

    thread_ids = []

    for group in configured:
        thread_id = group.get("thread_id", "")

        if thread_id and thread_id not in thread_ids:
            thread_ids.append(thread_id)

    items = []

    for thread_id in thread_ids:
        for account in ordered_accounts:
            match = next(
                (
                    g for g in configured
                    if g["thread_id"] == thread_id
                    and g["account"] == account
                ),
                None
            )

            if match:
                items.append(match)

    return items


# -------------------------------------
# GROUP NAME MONITOR
# -------------------------------------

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

            client, operation_lock = get_client(
                snapshot["account"]
            )

            if client is None or operation_lock is None:
                log(
                    f"{snapshot['account']}: disconnected; "
                    "monitor paused.",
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
                        live["last_checked"] = (
                            datetime.now().strftime("%H:%M:%S")
                        )

                if current != snapshot["locked_name"]:

                    log(
                        f"{snapshot['account']} / "
                        f"{snapshot['thread_id']}: title changed. "
                        "Restoring configured name.",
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
                            live["current_name"] = (
                                snapshot["locked_name"]
                            )

                    log(
                        f"Group name restored: "
                        f"{snapshot['locked_name']}.",
                        "SUCCESS"
                    )

                else:
                    log(
                        f"{snapshot['account']} / "
                        f"{snapshot['thread_id']}: name matches."
                    )

            except Exception as exc:
                log(
                    f"Monitor error for "
                    f"{snapshot['thread_id']}: {exc}",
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


# -------------------------------------
# EXISTING SINGLE-GROUP REPEAT SENDER
# -------------------------------------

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
        f"Repeat sender started for "
        f"@{account} / {thread_id}."
    )

    try:
        client, operation_lock = get_client(account)

        if client is None or operation_lock is None:
            log("Sender stopped: account disconnected.", "ERROR")
            return

        cycle = 0

        while not sender_stop.is_set():

            cycle += 1
            queue = list(messages)

            if mode == "random":
                random.shuffle(queue)

            log(f"@{account}: starting cycle #{cycle}.")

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
                        f"@{account}: message "
                        f"{index}/{len(queue)} sent. "
                        f"Total: {sent}.",
                        "SUCCESS"
                    )

                except Exception as exc:
                    log(f"Send failed: {exc}", "ERROR")
                    sender_stop.set()
                    break

                delay = random.randint(min_delay, max_delay)

                log(f"Sender waiting {delay} seconds.")

                if sender_stop.wait(delay):
                    break

        log(
            f"Sender stopped for @{account}. "
            f"Total sent: {sent}."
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


# -------------------------------------
# AUTOMATIC ACCOUNT/GROUP ROTATION
# -------------------------------------

def rotation_worker():
    global rotation_running
    global rotation_waiting
    global rotation_active
    global rotation_index
    global rotation_cycle
    global rotation_batch
    global rotation_progress

    log("Account/group rotation started.", "SUCCESS")

    try:
        while not rotation_stop.is_set():

            with rotation_lock:
                items = list(rotation_items)

            if not items:
                log("Rotation has no configured combinations.", "WARN")
                break

            if rotation_index >= len(items):
                rotation_index = 0
                rotation_cycle += 1

                log(
                    f"Starting rotation cycle #{rotation_cycle}.",
                    "SUCCESS"
                )

            item = items[rotation_index]

            account = item["account"]
            thread_id = item["thread_id"]

            client, operation_lock = get_client(account)

            if client is None or operation_lock is None:
                log(
                    f"Rotation paused: @{account} is disconnected.",
                    "ERROR"
                )
                break

            messages = list(item.get("messages", []))

            # Prepare up to five messages for user approval.
            batch = messages[:5]

            if item.get("message_type") == "random":
                random.shuffle(batch)

            with rotation_lock:
                rotation_active = {
                    "group_id": item["id"],
                    "account": account,
                    "thread_id": thread_id,
                    "locked_name": item["locked_name"],
                    "cycle": rotation_cycle,
                    "position": rotation_index + 1,
                    "total": len(items)
                }

                rotation_batch = batch
                rotation_waiting = True
                rotation_progress = "Waiting for batch approval"

            log(
                f"Selected @{account} / {thread_id}. "
                f"Prepared {len(batch)} message(s)."
            )

            # Check the current group title.
            try:
                with operation_lock:
                    thread_info = client.direct_thread(thread_id)

                current_name = (
                    getattr(thread_info, "thread_title", None)
                    or "(no group title)"
                )

                with state_lock:
                    live = next(
                        (g for g in groups if g["id"] == item["id"]),
                        None
                    )

                    if live:
                        live["current_name"] = current_name
                        live["last_checked"] = (
                            datetime.now().strftime("%H:%M:%S")
                        )

                if current_name != item["locked_name"]:
                    log(
                        f"Name mismatch detected for {thread_id}. "
                        "The independent monitor can restore it.",
                        "WARN"
                    )

            except Exception as exc:
                log(
                    f"Rotation title check failed: {exc}",
                    "ERROR"
                )

            if not batch:
                log(
                    f"No messages configured for @{account} / "
                    f"{thread_id}. Skipping approval.",
                    "WARN"
                )
                rotation_approval.set()

            # Wait for user approval before advancing.
            while not rotation_stop.is_set():

                if rotation_approval.wait(timeout=0.5):
                    rotation_approval.clear()
                    break

            if rotation_stop.is_set():
                break

            with rotation_lock:
                rotation_waiting = False
                rotation_progress = "Moving to next account/group"

            rotation_index += 1

            log(
                f"Approved batch preparation for "
                f"@{account} / {thread_id}. "
                "Moving to the next combination."
            )

            if rotation_stop.wait(rotation_switch_delay):
                break

    except Exception as exc:
        log(f"Rotation controller error: {exc}", "ERROR")

    finally:
        with rotation_lock:
            rotation_running = False
            rotation_waiting = False
            rotation_active = {}
            rotation_batch = []
            rotation_progress = "Stopped"

        rotation_approval.clear()

        log("Account/group rotation stopped.")


def stop_rotation():
    global rotation_running

    rotation_stop.set()
    rotation_approval.set()

    thread = rotation_thread

    if (
        thread
        and thread.is_alive()
        and thread is not threading.current_thread()
    ):
        thread.join(timeout=3)

    with rotation_lock:
        rotation_running = False
        rotation_waiting = False
        rotation_active = {}
        rotation_batch = []
        rotation_progress = "Stopped"


# -------------------------------------
# STOP ALL MONITORS
# -------------------------------------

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


# -------------------------------------
# HOME AND HEALTH
# -------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


@app.get("/health")
def health():
    return jsonify({"ok": True})


# -------------------------------------
# MULTIPLE SESSION LOGIN
# -------------------------------------

@app.post("/api/sessions/login")
def api_sessions_login():
    global account_order

    data = request.get_json(silent=True) or {}
    session_ids = data.get("session_ids", [])

    if isinstance(session_ids, str):
        session_ids = [
            x.strip() for x in session_ids.split(",") if x.strip()
        ]

    if not isinstance(session_ids, list):
        return jsonify({
            "ok": False,
            "error": "Provide comma-separated session IDs."
        }), 400

    session_ids = [
        str(x).strip() for x in session_ids if str(x).strip()
    ]

    if not session_ids:
        return jsonify({
            "ok": False,
            "error": "Enter at least one session ID."
        }), 400

    if len(session_ids) > 10:
        return jsonify({
            "ok": False,
            "error": "A maximum of 10 sessions can be connected."
        }), 400

    connected = []
    failed = []

    for index, session_id in enumerate(session_ids, start=1):
        try:
            client = Client()
            client.login_by_sessionid(session_id)

            username = client.username or f"Account {index}"

            with clients_lock:
                if username not in clients:
                    account_order.append(username)

                clients[username] = client
                client_operation_locks.setdefault(
                    username, threading.RLock()
                )

            connected.append(username)

            log(f"Connected Instagram account @{username}.")

        except Exception as exc:
            failed.append(str(exc))
            log(f"A session could not be connected: {exc}", "ERROR")

    return jsonify({
        "ok": bool(connected),
        "connected": connected,
        "failed": failed
    }), (200 if connected else 400)


@app.post("/api/sessions/logout")
def api_sessions_logout():
    global account_order

    stop_rotation()
    stop_all_monitors()
    stop_sender()

    with clients_lock:
        count = len(clients)
        clients.clear()
        client_operation_locks.clear()
        account_order.clear()

    log(
        f"Disconnected {count} account(s). "
        "Session credentials cleared from memory."
    )

    return jsonify({"ok": True})


# -------------------------------------
# GROUP CONFIGURATIONS
# -------------------------------------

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
                    f"Connect @{account} before assigning groups."
                )
            }), 400

        try:
            interval = int(item.get("interval", 15))
            min_delay = int(item.get("min_delay", 6))
            max_delay = int(item.get("max_delay", 7))
        except (TypeError, ValueError):
            return jsonify({
                "ok": False,
                "error": "Intervals and delays must be whole numbers."
            }), 400

        if not 5 <= interval <= 300:
            return jsonify({
                "ok": False,
                "error": "Name-check interval must be 5–300 seconds."
            }), 400

        if not 1 <= min_delay <= max_delay <= 3600:
            return jsonify({
                "ok": False,
                "error": "Delays must be 1–3600 seconds."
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

    stop_rotation()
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


# -------------------------------------
# EXISTING SINGLE-GROUP SENDER ROUTES
# -------------------------------------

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
            "error": "Save messages in the selected group first."
        }), 400

    with clients_lock:
        connected = snapshot["account"] in clients

    if not connected:
        return jsonify({
            "ok": False,
            "error": "Connect the assigned account first."
        }), 400

    with sender_lock:
        if sender_thread and sender_thread.is_alive():
            return jsonify({
                "ok": False,
                "error": "A sender is already running."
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

    return jsonify({"ok": True, "count": len(messages)})


@app.post("/api/send/stop")
def api_send_stop():
    stop_sender()
    log("Sender stop requested.")
    return jsonify({"ok": True})


# -------------------------------------
# ROTATION START / STOP / APPROVAL
# -------------------------------------

@app.post("/api/rotation/start")
def api_rotation_start():
    global rotation_thread
    global rotation_running
    global rotation_index
    global rotation_cycle
    global rotation_items
    global rotation_switch_delay
    global rotation_progress

    data = request.get_json(silent=True) or {}

    try:
        switch_delay = int(data.get("switch_delay", 5))
    except (TypeError, ValueError):
        return jsonify({
            "ok": False,
            "error": "Switch delay must be a whole number."
        }), 400

    if not 1 <= switch_delay <= 3600:
        return jsonify({
            "ok": False,
            "error": "Switch delay must be 1–3600 seconds."
        }), 400

    items = get_rotation_items()

    if not items:
        return jsonify({
            "ok": False,
            "error": (
                "Save group configurations for each account/thread "
                "combination first."
            )
        }), 400

    with rotation_lock:
        if rotation_thread and rotation_thread.is_alive():
            return jsonify({
                "ok": False,
                "error": "Rotation is already running."
            }), 409

        rotation_items = items
        rotation_index = 0
        rotation_cycle = 1
        rotation_switch_delay = switch_delay
        rotation_running = True
        rotation_waiting = False
        rotation_progress = "Starting"

        rotation_stop.clear()
        rotation_approval.clear()

        rotation_thread = threading.Thread(
            target=rotation_worker,
            daemon=True
        )
        rotation_thread.start()

    log(
        f"Rotation started with {len(items)} account/thread "
        "combination(s)."
    )

    return jsonify({
        "ok": True,
        "combinations": len(items)
    })


@app.post("/api/rotation/approve")
def api_rotation_approve():
    with rotation_lock:
        if not rotation_running:
            return jsonify({
                "ok": False,
                "error": "Rotation is not running."
            }), 400

        if not rotation_waiting:
            return jsonify({
                "ok": False,
                "error": "There is no batch waiting for approval."
            }), 400

        account = rotation_active.get("account", "")
        thread_id = rotation_active.get("thread_id", "")

    log(
        f"Batch preparation approved for @{account} / {thread_id}."
    )

    rotation_approval.set()

    return jsonify({"ok": True})


@app.post("/api/rotation/stop")
def api_rotation_stop():
    stop_rotation()
    log("Rotation stop requested.")
    return jsonify({"ok": True})


# -------------------------------------
# START ALL GROUP MONITORS
# -------------------------------------

@app.post("/api/monitor/start")
def api_monitor_start():
    with state_lock:
        configured = list(groups)

    if not configured:
        return jsonify({
            "ok": False,
            "error": "Add and save at least one group first."
        }), 400

    with clients_lock:
        connected = set(clients)

    missing = sorted({
        g["account"] for g in configured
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

    return jsonify({"ok": True, "started": started})


@app.post("/api/monitor/stop")
def api_monitor_stop():
    stop_all_monitors()
    log("All group monitors stopped.")
    return jsonify({"ok": True})


# -------------------------------------
# LIVE STATE
# -------------------------------------

@app.get("/api/state")
def api_state():
    with clients_lock:
        accounts = list(account_order)

    with state_lock:
        group_data = [safe_group(g) for g in groups]
        log_data = list(logs)

    with rotation_lock:
        rotation_data = {
            "running": rotation_running,
            "waiting": rotation_waiting,
            "active": dict(rotation_active),
            "batch": list(rotation_batch),
            "cycle": rotation_cycle,
            "index": rotation_index,
            "total": len(rotation_items),
            "progress": rotation_progress,
            "switch_delay": rotation_switch_delay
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


# -------------------------------------
# CLEAR LOGS
# -------------------------------------

@app.post("/api/logs/clear")
def api_clear_logs():
    with state_lock:
        logs.clear()

    return jsonify({"ok": True})


# -------------------------------------
# LOAD CONFIGURATION AND RUN
# -------------------------------------

load_config()

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000)),
        debug=False
    )
