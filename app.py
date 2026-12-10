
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

DATA_FILE = Path(
    os.environ.get("CONFIG_FILE", "config.json")
)

state_lock = threading.RLock()
client_lock = threading.RLock()
instagram_lock = threading.RLock()

monitor_lock = threading.Lock()
sender_lock = threading.Lock()

client = None

monitor_thread = None
sender_thread = None

monitor_stop = threading.Event()
sender_stop = threading.Event()


# ==================================================
# STATE
# ==================================================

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
        message = message.replace(
            secret,
            "[REDACTED]"
        )

    return message[:250]


def json_error(message, status=400):
    return jsonify(
        ok=False,
        error=message
    ), status


# ==================================================
# CONFIGURATION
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
            DATA_FILE.read_text(
                encoding="utf-8"
            )
        )

        with state_lock:
            state["thread_id"] = str(
                config.get("thread_id", "")
            ).strip()

            state["locked_name"] = str(
                config.get(
                    "locked_name",
                    "GROUP LOCKED"
                )
            )[:80]

            # Support older configuration files.
            old_interval = config.get("interval", 15)

            state["min_interval"] = max(
                1,
                min(
                    300,
                    int(
                        config.get(
                            "min_interval",
                            old_interval
                        )
                    )
                )
            )

            state["max_interval"] = max(
                state["min_interval"],
                min(
                    300,
                    int(
                        config.get(
                            "max_interval",
                            old_interval
                        )
                    )
                )
            )

            planner = config.get("planner", {})

            messages = planner.get("messages", [])

            if not isinstance(messages, list):
                messages = []

            state["planner"] = {
                "messages": [
                    str(message).strip()[:1000]
                    for message in messages
                    if str(message).strip()
                ][:100],

                "message_type": (
                    "random"
                    if planner.get("message_type") == "random"
                    else "sequential"
                ),

                "min_delay": max(
                    1,
                    min(
                        3600,
                        int(planner.get("min_delay", 6))
                    )
                ),

                "max_delay": max(
                    1,
                    min(
                        3600,
                        int(planner.get("max_delay", 7))
                    )
                )
            }

            if (
                state["planner"]["min_delay"]
                > state["planner"]["max_delay"]
            ):
                state["planner"]["max_delay"] = (
                    state["planner"]["min_delay"]
                )

        add_log(
            "Configuration loaded successfully.",
            "SUCCESS"
        )

    except Exception as exc:
        add_log(
            f"Configuration loading failed: {safe_error(exc)}",
            "WARN"
        )


def update_group_config(body):
    thread_id = str(
        body.get("thread_id", "")
    ).strip()

    locked_name = str(
        body.get("locked_name", "")
    ).strip()

    try:
        min_interval = int(
            body.get("min_interval", 10)
        )

        max_interval = int(
            body.get("max_interval", 20)
        )

    except (TypeError, ValueError):
        raise ValueError(
            "Name-change intervals must be numbers."
        )

    if not thread_id:
        raise ValueError(
            "Enter a Group Thread ID."
        )

    if not thread_id.isdigit():
        raise ValueError(
            "Group Thread ID must contain digits only."
        )

    if len(thread_id) > 40:
        raise ValueError(
            "Group Thread ID is too long."
        )

    if not locked_name:
        raise ValueError(
            "Enter a locked group name."
        )

    if len(locked_name) > 80:
        raise ValueError(
            "Group name must be 80 characters or fewer."
        )

    if not 1 <= min_interval <= 300:
        raise ValueError(
            "Minimum name interval must be between 1 and 300 seconds."
        )

    if not 1 <= max_interval <= 300:
        raise ValueError(
            "Maximum name interval must be between 1 and 300 seconds."
        )

    if min_interval > max_interval:
        raise ValueError(
            "Minimum interval cannot be greater than maximum interval."
        )

    with state_lock:
        state["thread_id"] = thread_id
        state["locked_name"] = locked_name

        state["min_interval"] = min_interval
        state["max_interval"] = max_interval

    save_config()


# ==================================================
# INSTAGRAM CLIENT
# ==================================================

def get_client():
    with client_lock:
        return client


def is_connected():
    return get_client() is not None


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
        return json_error(
            "Please enter your Instagram session ID."
        )

    if len(sessionid) > 8192:
        return json_error(
            "Invalid session ID length."
        )

    add_log(
        "Attempting Instagram authentication..."
    )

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

        # Stop existing workers before replacing the client.
        monitor_stop.set()
        sender_stop.set()

        with instagram_lock:
            with client_lock:
                client = candidate

        with state_lock:
            state["account"] = username
            state["current_name"] = "—"

        add_log(
            f"Instagram connected as @{username}.",
            "SUCCESS"
        )

        return jsonify(
            ok=True,
            account=username
        )

    except Exception as exc:
        error = safe_error(
            exc,
            sessionid
        )

        if "467" in error:
            error = (
                "Instagram rejected the session (HTTP 467). "
                "Complete any security verification through "
                "Instagram and use a valid session."
            )

        add_log(
            f"Login failed: {error}",
            "ERROR"
        )

        return json_error(error)

    finally:
        sessionid = None


# ==================================================
# INSTAGRAM LOGOUT
# ==================================================

@app.post("/api/logout")
def api_logout():
    global client

    monitor_stop.set()
    sender_stop.set()

    with instagram_lock:
        with client_lock:
            old_client = client
            client = None

        if old_client:
            try:
                old_client.logout()
            except Exception:
                pass

    with state_lock:
        state["account"] = "Not connected"
        state["monitor_running"] = False
        state["sender_running"] = False
        state["current_name"] = "—"

    add_log(
        "Instagram disconnected.",
        "SUCCESS"
    )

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
def api_save_config():
    body = request.get_json(silent=True) or {}

    try:
        update_group_config(body)

        add_log(
            "Group configuration saved.",
            "SUCCESS"
        )

        return jsonify(
            ok=True,
            thread_id=state["thread_id"],
            locked_name=state["locked_name"],
            min_interval=state["min_interval"],
            max_interval=state["max_interval"]
        )

    except (ValueError, TypeError) as exc:
        return json_error(str(exc))

    except OSError as exc:
        add_log(
            f"Configuration save failed: {safe_error(exc)}",
            "ERROR"
        )

        return json_error(
            "Could not save configuration.",
            500
        )


# ==================================================
# MESSAGE PLANNER
# ==================================================

@app.post("/api/planner")
def api_save_planner():
    body = request.get_json(silent=True) or {}

    messages = body.get("messages", [])

    if not isinstance(messages, list):
        return json_error(
            "Messages must be provided as a list."
        )

    if not messages:
        return json_error(
            "Enter at least one message."
        )

    if len(messages) > 100:
        return json_error(
            "You can save up to 100 planner messages."
        )

    clean_messages = []

    for message in messages:
        message = str(message).strip()

        if not message:
            continue

        if len(message) > 1000:
            return json_error(
                "Each message must be 1000 characters or fewer."
            )

        clean_messages.append(message)

    if not clean_messages:
        return json_error(
            "Enter at least one valid message."
        )

    message_type = body.get(
        "message_type",
        "sequential"
    )

    if message_type not in ("random", "sequential"):
        return json_error(
            "Invalid message type."
        )

    try:
        min_delay = int(
            body.get("min_delay", 6)
        )

        max_delay = int(
            body.get("max_delay", 7)
        )

    except (TypeError, ValueError):
        return json_error(
            "Message delays must be numbers."
        )

    if not 1 <= min_delay <= 3600:
        return json_error(
            "Minimum message delay must be between 1 and 3600 seconds."
        )

    if not 1 <= max_delay <= 3600:
        return json_error(
            "Maximum message delay must be between 1 and 3600 seconds."
        )

    if min_delay > max_delay:
        return json_error(
            "Minimum delay cannot be greater than maximum delay."
        )

    with state_lock:
        state["planner"] = {
            "messages": clean_messages,
            "message_type": message_type,
            "min_delay": min_delay,
            "max_delay": max_delay
        }

    try:
        save_config()

    except OSError as exc:
        add_log(
            f"Planner save failed: {safe_error(exc)}",
            "ERROR"
        )

        return json_error(
            "Could not save message planner.",
            500
        )

    add_log(
        f"{len(clean_messages)} planner message(s) saved.",
        "SUCCESS"
    )

    return jsonify(
        ok=True,
        count=len(clean_messages)
    )


# ==================================================
# GROUP NAME MONITOR WORKER
# ==================================================

def monitor_worker():
    add_log(
        "Group name monitor started.",
        "SUCCESS"
    )

    try:
        while not monitor_stop.is_set():

            with state_lock:
                thread_id = state["thread_id"]
                target_name = state["locked_name"]

                min_interval = state["min_interval"]
                max_interval = state["max_interval"]

            active_client = get_client()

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
                # Fetch the selected group.
                with instagram_lock:
                    thread = active_client.direct_thread(
                        int(thread_id),
                        amount=1
                    )

                current_name = (
                    getattr(
                        thread,
                        "thread_title",
                        ""
                    ) or ""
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
                        "Group name differs from the locked name.",
                        "WARN"
                    )

                    # Restore the configured name.
                    with instagram_lock:
                        active_client.direct_thread_update_title(
                            int(thread_id),
                            target_name
                        )

                    if monitor_stop.wait(1):
                        break

                    # Verify the updated name.
                    with instagram_lock:
                        updated = active_client.direct_thread(
                            int(thread_id),
                            amount=1
                        )

                    updated_name = (
                        getattr(
                            updated,
                            "thread_title",
                            ""
                        ) or ""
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
                            "Instagram did not confirm the group name update.",
                            "WARN"
                        )

            except Exception as exc:
                error = safe_error(exc)

                add_log(
                    f"Monitor error: {error}",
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

            # Randomized interval between checks.
            delay = random.randint(
                min_interval,
                max_interval
            )

            if monitor_stop.wait(delay):
                break

    finally:
        with state_lock:
            state["monitor_running"] = False

        add_log(
            "Group name monitor stopped.",
            "WARN"
        )


# ==================================================
# START GROUP MONITOR
# ==================================================

@app.post("/api/start")
def api_start():
    global monitor_thread

    body = request.get_json(silent=True) or {}

    if body:
        try:
            update_group_config(body)

        except (ValueError, TypeError, OSError) as exc:
            return json_error(str(exc))

    if not is_connected():
        return json_error(
            "Connect Instagram before starting."
        )

    with state_lock:
        if not state["thread_id"].isdigit():
            return json_error(
                "Enter a valid Group Thread ID."
            )

        if not state["locked_name"]:
            return json_error(
                "Enter a locked group name."
            )

        if state["monitor_running"]:
            return jsonify(
                ok=True,
                message="Monitor is already running."
            )

    with monitor_lock:
        if monitor_thread and monitor_thread.is_alive():
            return json_error(
                "Previous monitor is still stopping. Try again shortly.",
                409
            )

        monitor_stop.clear()

        with state_lock:
            state["monitor_running"] = True

        monitor_thread = threading.Thread(
            target=monitor_worker,
            daemon=True,
            name="GroupNameMonitor"
        )

        monitor_thread.start()

    add_log(
        "Group name monitor started.",
        "SUCCESS"
    )

    return jsonify(
        ok=True,
        message="Group monitor started."
    )


# ==================================================
# STOP GROUP MONITOR
# ==================================================

@app.post("/api/stop")
def api_stop():
    monitor_stop.set()

    add_log(
        "Group monitor stop requested.",
        "WARN"
    )

    return jsonify(
        ok=True,
        message="Monitor stop requested."
    )


# ==================================================
# MESSAGE SENDER WORKER
# ==================================================

def sender_worker(messages):
    add_log(
        f"Confirmed batch started with {len(messages)} message(s).",
        "SUCCESS"
    )

    try:
        with state_lock:
            planner = dict(state["planner"])

        min_delay = planner["min_delay"]
        max_delay = planner["max_delay"]

        message_type = planner["message_type"]

        batch = list(messages)

        if message_type == "random":
            random.shuffle(batch)

        with state_lock:
            thread_id = state["thread_id"]

        if not thread_id.isdigit():
            add_log(
                "Invalid group Thread ID. Sending stopped.",
                "ERROR"
            )
            return

        active_client = get_client()

        if active_client is None:
            add_log(
                "Instagram is disconnected. Sending stopped.",
                "ERROR"
            )
            return

        for index, message in enumerate(batch):

            if sender_stop.is_set():
                add_log(
                    "Message sending stopped by user.",
                    "WARN"
                )
                break

            active_client = get_client()

            if active_client is None:
                add_log(
                    "Instagram disconnected. Sending stopped.",
                    "ERROR"
                )
                break

            try:
                # Send to the configured group thread.
                with instagram_lock:
                    active_client.direct_send(
                        message,
                        thread_ids=[int(thread_id)]
                    )

                add_log(
                    f"Message {index + 1}/{len(batch)} sent successfully.",
                    "SUCCESS"
                )

            except Exception as exc:
                error = safe_error(exc)

                add_log(
                    f"Message sending failed: {error}",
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
                        "Sending stopped because Instagram rejected or limited requests.",
                        "WARN"
                    )

                break

            # No unnecessary delay after the final message.
            if index < len(batch) - 1:

                delay = random.randint(
                    min_delay,
                    max_delay
                )

                add_log(
                    f"Waiting {delay} second(s) before the next message."
                )

                if sender_stop.wait(delay):
                    add_log(
                        "Message sending stopped by user.",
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

    if not isinstance(messages, list):
        return json_error(
            "Messages must be provided as a list."
        )

    # Require a small, manually confirmed batch.
    if not messages or len(messages) > 5:
        return json_error(
            "A batch must contain between 1 and 5 messages."
        )

    clean_messages = []

    for message in messages:
        message = str(message).strip()

        if not message:
            continue

        if len(message) > 1000:
            return json_error(
                "Each message must be 1000 characters or fewer."
            )

        clean_messages.append(message)

    if not clean_messages:
        return json_error(
            "No valid messages were provided."
        )

    if not is_connected():
        return json_error(
            "Connect Instagram before sending messages."
        )

    with state_lock:
        thread_id = state["thread_id"]

        if not thread_id.isdigit():
            return json_error(
                "Save a valid Group Thread ID first."
            )

        if state["sender_running"]:
            return json_error(
                "A message batch is already running.",
                409
            )

    with sender_lock:
        if sender_thread and sender_thread.is_alive():
            return json_error(
                "Previous sender is still stopping. Try again shortly.",
                409
            )

        sender_stop.clear()

        with state_lock:
            state["sender_running"] = True

        sender_thread = threading.Thread(
            target=sender_worker,
            args=(clean_messages,),
            daemon=True,
            name="ConfirmedMessageBatch"
        )

        sender_thread.start()

    add_log(
        f"{len(clean_messages)} message(s) queued.",
        "SUCCESS"
    )

    return jsonify(
        ok=True,
        count=len(clean_messages),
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
    with state_lock:
        result = dict(state)

        result["planner"] = dict(
            state["planner"]
        )

        result["logs"] = list(
            state["logs"]
        )

    result["connected"] = is_connected()

    return jsonify(result)


# ==================================================
# MAIN PAGE
# ==================================================

@app.get("/")
def index():
    return render_template("index.html")


# ==================================================
# HEALTH CHECK
# ==================================================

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
    logger.exception(
        "Internal server error"
    )

    return jsonify(
        ok=False,
        error="Internal server error. Check server logs."
    ), 500


# ==================================================
# INITIALIZATION
# ==================================================

load_config()


# ==================================================
# RUN
# ==================================================

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(
            os.environ.get("PORT", 10000)
        ),
        debug=False
    )
