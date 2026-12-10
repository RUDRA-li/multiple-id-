
import os
import json
import time
import random
import threading
import logging

from pathlib import Path
from datetime import datetime

from flask import Flask, render_template, request, jsonify


# ==================================================
# APPLICATION
# ==================================================

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

DATA_FILE = Path(os.environ.get("CONFIG_FILE", "config.json"))

state_lock = threading.RLock()
client_lock = threading.RLock()
worker_lock = threading.Lock()
sender_lock = threading.Lock()

client = None

monitor_thread = None
sender_thread = None

monitor_stop = threading.Event()
sender_stop = threading.Event()

state = {
    "thread_id": "",
    "locked_name": "GROUP LOCKED",

    "min_interval": 10,
    "max_interval": 20,

    "current_name": "—",

    "monitor_running": False,
    "sender_running": False,

    "account": "Not connected",

    "planner": {
        "messages": [],
        "message_type": "sequential",
        "min_delay": 6,
        "max_delay": 7
    },

    "logs": []
}

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("group-locker")


# ==================================================
# LOGGING
# ==================================================

def add_log(message, level="INFO"):
    entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "level": level,
        "message": str(message)[:300]
    }

    with state_lock:
        state["logs"].append(entry)
        state["logs"] = state["logs"][-150:]

    log_function = getattr(
        logger,
        level.lower(),
        logger.info
    )

    log_function(entry["message"])


def safe_error(exc, secret=None):
    message = f"{type(exc).__name__}: {exc}"

    if secret:
        message = message.replace(secret, "[REDACTED]")

    return message[:250]


# ==================================================
# CONFIGURATION STORAGE
# ==================================================

def save_config():
    with state_lock:
        config = {
            "thread_id": state["thread_id"],
            "locked_name": state["locked_name"],
            "min_interval": state["min_interval"],
            "max_interval": state["max_interval"],
            "planner": state["planner"]
        }

    DATA_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temp_file = DATA_FILE.with_suffix(".tmp")

    temp_file.write_text(
        json.dumps(config, indent=2),
        encoding="utf-8"
    )

    temp_file.replace(DATA_FILE)


def load_config():
    if not DATA_FILE.exists():
        return

    try:
        config = json.loads(
            DATA_FILE.read_text(encoding="utf-8")
        )

        planner = config.get("planner", {})

        with state_lock:

            state["thread_id"] = str(
                config.get("thread_id", "")
            ).strip()

            state["locked_name"] = str(
                config.get("locked_name", "GROUP LOCKED")
            )[:80]

            # Support older configuration files.
            old_interval = config.get("interval", 15)

            state["min_interval"] = max(
                1,
                min(
                    300,
                    int(config.get("min_interval", old_interval))
                )
            )

            state["max_interval"] = max(
                state["min_interval"],
                min(
                    300,
                    int(config.get("max_interval", old_interval))
                )
            )

            messages = planner.get("messages", [])

            state["planner"] = {
                "messages": [
                    str(item).strip()[:2000]
                    for item in messages[:100]
                    if str(item).strip()
                ],
                "message_type": planner.get(
                    "message_type",
                    "sequential"
                ),
                "min_delay": max(
                    1,
                    min(3600, int(planner.get("min_delay", 6)))
                ),
                "max_delay": max(
                    1,
                    min(3600, int(planner.get("max_delay", 7)))
                )
            }

            if state["planner"]["min_delay"] > state["planner"]["max_delay"]:
                state["planner"]["max_delay"] = state["planner"]["min_delay"]

        add_log("Configuration loaded.", "SUCCESS")

    except Exception as exc:
        add_log(
            f"Configuration loading failed: {safe_error(exc)}",
            "WARN"
        )


def update_config(body):
    with state_lock:
        old_thread = state["thread_id"]
        old_name = state["locked_name"]
        old_min = state["min_interval"]
        old_max = state["max_interval"]

    thread_id = str(
        body.get("thread_id", old_thread)
    ).strip()

    locked_name = str(
        body.get("locked_name", old_name)
    ).strip()

    min_interval = int(
        body.get("min_interval", old_min)
    )

    max_interval = int(
        body.get("max_interval", old_max)
    )

    if thread_id and not thread_id.isdigit():
        raise ValueError(
            "Group Thread ID must contain digits only."
        )

    if len(thread_id) > 40:
        raise ValueError("Thread ID is too long.")

    if not locked_name:
        raise ValueError("Enter a locked group name.")

    if len(locked_name) > 80:
        raise ValueError(
            "Group name must be 80 characters or fewer."
        )

    if not 1 <= min_interval <= 300:
        raise ValueError(
            "Minimum name interval must be between 1 and 300."
        )

    if not 1 <= max_interval <= 300:
        raise ValueError(
            "Maximum name interval must be between 1 and 300."
        )

    if min_interval > max_interval:
        raise ValueError(
            "Minimum interval cannot exceed maximum interval."
        )

    with state_lock:
        state["thread_id"] = thread_id
        state["locked_name"] = locked_name
        state["min_interval"] = min_interval
        state["max_interval"] = max_interval

    save_config()


# ==================================================
# INSTAGRAM LOGIN
# ==================================================

@app.post("/api/login")
def api_login():
    global client

    body = request.get_json(silent=True) or {}

    sessionid = str(
        body.get("sessionid", "")
    ).strip()

    if not sessionid:
        return jsonify(
            ok=False,
            error="Please enter your Instagram session ID."
        ), 400

    if len(sessionid) > 8192:
        return jsonify(
            ok=False,
            error="Invalid session ID length."
        ), 400

    add_log("Attempting Instagram authentication...")

    candidate = None

    try:
        from instagrapi import Client

        candidate = Client()

        authenticated = candidate.login_by_sessionid(
            sessionid
        )

        if not authenticated:
            raise RuntimeError(
                "Instagram rejected this session."
            )

        username = getattr(
            candidate,
            "username",
            None
        )

        if not username:
            raise RuntimeError(
                "Instagram username was not returned."
            )

        monitor_stop.set()
        sender_stop.set()

        with client_lock:
            old_client = client
            client = candidate

        if old_client:
            try:
                old_client.logout()
            except Exception:
                pass

        with state_lock:
            state["account"] = username
            state["current_name"] = "—"

        monitor_stop.clear()
        sender_stop.clear()

        add_log(
            f"Instagram connected as @{username}.",
            "SUCCESS"
        )

        return jsonify(
            ok=True,
            account=username
        )

    except Exception as exc:
        error = safe_error(exc, sessionid)

        if "467" in error:
            error = (
                "Instagram rejected the session (HTTP 467). "
                "Complete any security verification through Instagram."
            )

        add_log(error, "ERROR")

        return jsonify(
            ok=False,
            error=error
        ), 400

    finally:
        sessionid = None


# ==================================================
# LOGOUT
# ==================================================

@app.post("/api/logout")
def api_logout():
    global client

    monitor_stop.set()
    sender_stop.set()

    with client_lock:
        old_client = client
        client = None

    with state_lock:
        state["account"] = "Not connected"
        state["monitor_running"] = False
        state["sender_running"] = False
        state["current_name"] = "—"

    if old_client:
        try:
            old_client.logout()
        except Exception:
            pass

    add_log("Instagram disconnected.", "SUCCESS")

    return jsonify(ok=True)


# ==================================================
# GROUP CONFIGURATION API
# ==================================================

@app.get("/api/config")
def api_get_config():
    with state_lock:
        return jsonify(
            ok=True,
            thread_id=state["thread_id"],
            locked_name=state["locked_name"],
            min_interval=state["min_interval"],
            max_interval=state["max_interval"],
            planner=dict(state["planner"])
        )


@app.post("/api/config")
def api_config():
    body = request.get_json(silent=True) or {}

    try:
        update_config(body)

        add_log(
            "Group configuration saved.",
            "SUCCESS"
        )

        with state_lock:
            return jsonify(
                ok=True,
                thread_id=state["thread_id"],
                locked_name=state["locked_name"],
                min_interval=state["min_interval"],
                max_interval=state["max_interval"]
            )

    except (ValueError, TypeError) as exc:
        return jsonify(
            ok=False,
            error=str(exc)
        ), 400

    except OSError as exc:
        add_log(safe_error(exc), "ERROR")

        return jsonify(
            ok=False,
            error="Could not save configuration."
        ), 500


# ==================================================
# MESSAGE PLANNER
# ==================================================

@app.post("/api/planner")
def api_planner():
    body = request.get_json(silent=True) or {}

    messages = body.get("messages", [])

    message_type = str(
        body.get("message_type", "sequential")
    )

    try:
        min_delay = int(body.get("min_delay", 6))
        max_delay = int(body.get("max_delay", 7))

        if not isinstance(messages, list):
            raise ValueError(
                "Messages must be a list."
            )

        if not messages:
            raise ValueError(
                "Enter at least one message."
            )

        if len(messages) > 100:
            raise ValueError(
                "Maximum 100 messages allowed in planner."
            )

        cleaned = []

        for message in messages:
            message = str(message).strip()

            if message:
                if len(message) > 2000:
                    raise ValueError(
                        "Each message must be 2000 characters or fewer."
                    )

                cleaned.append(message)

        if not cleaned:
            raise ValueError(
                "Enter at least one valid message."
            )

        if message_type not in ("random", "sequential"):
            raise ValueError("Invalid message type.")

        if not 1 <= min_delay <= 3600:
            raise ValueError(
                "Minimum delay must be between 1 and 3600 seconds."
            )

        if not 1 <= max_delay <= 3600:
            raise ValueError(
                "Maximum delay must be between 1 and 3600 seconds."
            )

        if min_delay > max_delay:
            raise ValueError(
                "Minimum delay cannot exceed maximum delay."
            )

        with state_lock:
            state["planner"] = {
                "messages": cleaned,
                "message_type": message_type,
                "min_delay": min_delay,
                "max_delay": max_delay
            }

        save_config()

        add_log(
            f"{len(cleaned)} planner message(s) saved.",
            "SUCCESS"
        )

        return jsonify(
            ok=True,
            count=len(cleaned)
        )

    except (ValueError, TypeError) as exc:
        return jsonify(
            ok=False,
            error=str(exc)
        ), 400

    except OSError:
        return jsonify(
            ok=False,
            error="Could not save planner settings."
        ), 500


# ==================================================
# GROUP NAME MONITOR
# ==================================================

def monitor_worker():
    global monitor_thread

    add_log(
        "Group Locker monitor started.",
        "SUCCESS"
    )

    try:
        while not monitor_stop.is_set():

            with state_lock:
                thread_id = state["thread_id"]
                target_name = state["locked_name"]

                min_interval = state["min_interval"]
                max_interval = state["max_interval"]

            with client_lock:
                active_client = client

            if active_client is None:
                add_log(
                    "Instagram disconnected. Monitor stopped.",
                    "WARN"
                )
                break

            if not thread_id.isdigit():
                add_log(
                    "Invalid Group Thread ID.",
                    "ERROR"
                )
                break

            try:
                thread = active_client.direct_thread(
                    int(thread_id),
                    amount=1
                )

                current_name = (
                    getattr(thread, "thread_title", "") or ""
                )

                with state_lock:
                    state["current_name"] = (
                        current_name or "(untitled)"
                    )

                if current_name == target_name:
                    add_log(
                        f"Group name is correct: {current_name}"
                    )

                else:
                    add_log(
                        "Group name differs. Restoring configured name.",
                        "WARN"
                    )

                    active_client.direct_thread_update_title(
                        int(thread_id),
                        target_name
                    )

                    if monitor_stop.wait(1):
                        break

                    updated = active_client.direct_thread(
                        int(thread_id),
                        amount=1
                    )

                    updated_name = (
                        getattr(updated, "thread_title", "") or ""
                    )

                    with state_lock:
                        state["current_name"] = (
                            updated_name or "(untitled)"
                        )

                    if updated_name == target_name:
                        add_log(
                            f"Group name restored: {target_name}",
                            "SUCCESS"
                        )
                    else:
                        add_log(
                            "Instagram did not confirm the group name change.",
                            "WARN"
                        )

            except Exception as exc:
                error = safe_error(exc)

                add_log(
                    f"Group monitoring error: {error}",
                    "ERROR"
                )

                low = error.lower()

                if any(word in low for word in (
                    "467",
                    "challenge",
                    "checkpoint",
                    "login_required",
                    "429",
                    "rate limit",
                    "feedback_required"
                )):
                    add_log(
                        "Monitor stopped because Instagram rejected or limited requests.",
                        "WARN"
                    )
                    break

            delay = random.randint(
                min_interval,
                max_interval
            )

            add_log(
                f"Next group-name check in {delay} seconds."
            )

            if monitor_stop.wait(delay):
                break

    finally:
        with state_lock:
            state["monitor_running"] = False

        add_log(
            "Group Locker monitor stopped.",
            "WARN"
        )


# ==================================================
# START MONITOR
# ==================================================

@app.post("/api/start")
def api_start():
    global monitor_thread

    body = request.get_json(silent=True) or {}

    if body:
        try:
            update_config(body)
        except (ValueError, TypeError, OSError) as exc:
            return jsonify(
                ok=False,
                error=str(exc)
            ), 400

    with client_lock:
        connected = client is not None

    if not connected:
        return jsonify(
            ok=False,
            error="Connect Instagram before starting."
        ), 400

    with state_lock:
        if not state["thread_id"].isdigit():
            return jsonify(
                ok=False,
                error="Enter a valid Group Thread ID."
            ), 400

        if not state["locked_name"]:
            return jsonify(
                ok=False,
                error="Enter a locked group name."
            ), 400

        if state["monitor_running"]:
            return jsonify(
                ok=True,
                message="Monitor is already running."
            )

    with worker_lock:

        if monitor_thread and monitor_thread.is_alive():
            return jsonify(
                ok=False,
                error="Previous monitor is still stopping. Try again shortly."
            ), 409

        monitor_stop.clear()

        with state_lock:
            state["monitor_running"] = True

        monitor_thread = threading.Thread(
            target=monitor_worker,
            daemon=True,
            name="GroupLockerMonitor"
        )

        monitor_thread.start()

    add_log("Group Locker started.", "SUCCESS")

    return jsonify(
        ok=True,
        message="Group Locker started."
    )


# ==================================================
# STOP MONITOR
# ==================================================

@app.post("/api/stop")
def api_stop():
    monitor_stop.set()

    add_log(
        "Monitor stop requested.",
        "WARN"
    )

    return jsonify(
        ok=True,
        message="Stop requested."
    )


# ==================================================
# CONFIRMED MESSAGE BATCH
# ==================================================

def sender_worker(messages):
    global sender_thread

    try:
        with state_lock:
            thread_id = state["thread_id"]
            planner = dict(state["planner"])

        with client_lock:
            active_client = client

        if active_client is None:
            add_log(
                "Instagram is disconnected. Batch cancelled.",
                "ERROR"
            )
            return

        if not thread_id.isdigit():
            add_log(
                "Invalid group Thread ID. Batch cancelled.",
                "ERROR"
            )
            return

        # The frontend confirms each batch.
        # Server-side limit is also enforced.
        messages = messages[:5]

        if planner["message_type"] == "random":
            random.shuffle(messages)

        total = len(messages)

        add_log(
            f"Confirmed batch started: {total} message(s).",
            "SUCCESS"
        )

        for index, message in enumerate(messages):

            if sender_stop.is_set():
                add_log(
                    "Batch stopped by user.",
                    "WARN"
                )
                break

            with client_lock:
                active_client = client

            if active_client is None:
                add_log(
                    "Instagram disconnected. Batch stopped.",
                    "ERROR"
                )
                break

            try:
                active_client.direct_send(
                    message,
                    thread_ids=[int(thread_id)]
                )

                add_log(
                    f"Message {index + 1}/{total} sent.",
                    "SUCCESS"
                )

            except Exception as exc:
                error = safe_error(exc)

                add_log(
                    f"Message {index + 1} failed: {error}",
                    "ERROR"
                )

                low = error.lower()

                if any(word in low for word in (
                    "467",
                    "challenge",
                    "checkpoint",
                    "login_required",
                    "429",
                    "rate limit",
                    "feedback_required"
                )):
                    add_log(
                        "Batch stopped because Instagram rejected or limited requests.",
                        "WARN"
                    )
                    break

            if index < total - 1:
                delay = random.randint(
                    planner["min_delay"],
                    planner["max_delay"]
                )

                add_log(
                    f"Waiting {delay} seconds before next message."
                )

                if sender_stop.wait(delay):
                    add_log(
                        "Batch stopped by user.",
                        "WARN"
                    )
                    break

        else:
            add_log(
                "Confirmed message batch completed.",
                "SUCCESS"
            )

    finally:
        with state_lock:
            state["sender_running"] = False

        add_log(
            "Message sender is idle."
        )


# ==================================================
# START MESSAGE BATCH
# ==================================================

@app.post("/api/send/start")
def api_send_start():
    global sender_thread

    body = request.get_json(silent=True) or {}

    messages = body.get("messages", [])

    if not isinstance(messages, list) or not messages:
        return jsonify(
            ok=False,
            error="No messages provided."
        ), 400

    if len(messages) > 5:
        return jsonify(
            ok=False,
            error="A confirmed batch can contain a maximum of five messages."
        ), 400

    cleaned = [
        str(message).strip()
        for message in messages
        if str(message).strip()
    ]

    if not cleaned:
        return jsonify(
            ok=False,
            error="No valid messages provided."
        ), 400

    if any(len(message) > 2000 for message in cleaned):
        return jsonify(
            ok=False,
            error="Each message must be 2000 characters or fewer."
        ), 400

    with client_lock:
        connected = client is not None

    if not connected:
        return jsonify(
            ok=False,
            error="Connect Instagram before sending."
        ), 400

    with state_lock:
        if not state["thread_id"].isdigit():
            return jsonify(
                ok=False,
                error="Enter a valid Group Thread ID."
            ), 400

        if state["sender_running"]:
            return jsonify(
                ok=False,
                error="A batch is already running."
            ), 409

    with sender_lock:

        if sender_thread and sender_thread.is_alive():
            return jsonify(
                ok=False,
                error="Previous batch is still stopping."
            ), 409

        sender_stop.clear()

        with state_lock:
            state["sender_running"] = True

        sender_thread = threading.Thread(
            target=sender_worker,
            args=(cleaned,),
            daemon=True,
            name="ConfirmedMessageBatch"
        )

        sender_thread.start()

    return jsonify(
        ok=True,
        count=len(cleaned),
        message="Confirmed batch started."
    )


# ==================================================
# STOP MESSAGE SENDER
# ==================================================

@app.post("/api/send/stop")
def api_send_stop():
    sender_stop.set()

    add_log(
        "Message sender stop requested.",
        "WARN"
    )

    return jsonify(
        ok=True,
        message="Sender stop requested."
    )


# ==================================================
# CLEAR LOGS
# ==================================================

@app.post("/api/logs/clear")
def api_clear_logs():
    with state_lock:
        state["logs"] = []

    return jsonify(ok=True)


# ==================================================
# DASHBOARD STATE
# ==================================================

@app.get("/api/state")
def api_state():

    with client_lock:
        connected = client is not None

    with state_lock:
        result = dict(state)

        result["logs"] = list(state["logs"])

        result["connected"] = connected

        # Names expected by the dashboard JavaScript.
        result["monitor_running"] = state["monitor_running"]
        result["sender_running"] = state["sender_running"]

        return jsonify(result)


# ==================================================
# PAGES
# ==================================================

@app.get("/")
def index():
    return render_template("index.html")


@app.get("/health")
def health():
    return jsonify(
        status="ok",
        application="Group Locker"
    )


# ==================================================
# ERROR HANDLERS
# ==================================================

@app.errorhandler(404)
def not_found(error):
    return jsonify(
        ok=False,
        error="Requested endpoint not found."
    ), 404


@app.errorhandler(413)
def request_too_large(error):
    return jsonify(
        ok=False,
        error="Request is too large."
    ), 413


@app.errorhandler(500)
def server_error(error):
    logger.exception("Internal server error")

    return jsonify(
        ok=False,
        error="Internal server error. Check server logs."
    ), 500


# ==================================================
# INITIALIZE
# ==================================================

load_config()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000)),
        debug=False
    )
