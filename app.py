
import os
import json
import random
import threading
import logging

from pathlib import Path
from datetime import datetime
from flask import Flask, render_template, request, jsonify
from instagrapi import Client

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024

DATA_FILE = Path(os.environ.get("CONFIG_FILE", "config.json"))

state_lock = threading.RLock()
client_lock = threading.RLock()
monitor_lock = threading.Lock()
sender_lock = threading.Lock()

clients = []
monitor_thread = None
sender_thread = None

monitor_stop = threading.Event()
sender_stop = threading.Event()

state = {
    "account": None,
    "accounts": [],
    "thread_id": "",
    "locked_name": "",
    "interval": 15,
    "current_name": "—",
    "monitor_running": False,
    "sender_running": False,
    "planner": {
        "messages": [],
        "message_type": "sequential",
        "min_delay": 6,
        "max_delay": 7
    },
    "logs": []
}


# ==========================================
# LOGGING
# ==========================================

def log(message):
    entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "message": str(message)
    }

    with state_lock:
        state["logs"].append(entry)
        state["logs"] = state["logs"][-150:]


# ==========================================
# CONFIGURATION
# ==========================================

def save_config():
    with state_lock:
        data = {
            "thread_id": state["thread_id"],
            "locked_name": state["locked_name"],
            "interval": state["interval"],
            "planner": state["planner"]
        }

    try:
        DATA_FILE.write_text(
            json.dumps(data, indent=2),
            encoding="utf-8"
        )
    except Exception as exc:
        log(f"Could not save config: {exc}")


def load_config():
    if not DATA_FILE.exists():
        return

    try:
        data = json.loads(
            DATA_FILE.read_text(encoding="utf-8")
        )

        with state_lock:
            state["thread_id"] = str(
                data.get("thread_id", "")
            )

            state["locked_name"] = str(
                data.get("locked_name", "")
            )

            state["interval"] = int(
                data.get("interval", 15)
            )

            state["planner"].update(
                data.get("planner", {})
            )

    except Exception as exc:
        logging.exception("Config load failed: %s", exc)


# ==========================================
# SESSION HELPERS
# ==========================================

def parse_session_ids(value):
    if isinstance(value, list):
        values = value
    else:
        values = str(value or "").replace(
            "\r", "\n"
        ).replace(",", "\n").split("\n")

    result = []
    seen = set()

    for item in values:
        session_id = str(item).strip()

        if session_id and session_id not in seen:
            result.append(session_id)
            seen.add(session_id)

    return result


def get_clients():
    with client_lock:
        return list(clients)


def get_client():
    current = get_clients()
    return current[0] if current else None


def refresh_accounts():
    accounts = [
        cl.username or "Connected"
        for cl in get_clients()
    ]

    with state_lock:
        state["accounts"] = accounts
        state["account"] = (
            accounts[0] if accounts else None
        )


# ==========================================
# STOP CONTROLS
# ==========================================

def stop_monitor():
    global monitor_thread

    monitor_stop.set()
    thread = monitor_thread

    if (
        thread
        and thread.is_alive()
        and thread is not threading.current_thread()
    ):
        thread.join(timeout=3)

    with state_lock:
        state["monitor_running"] = False


def stop_sender():
    global sender_thread

    sender_stop.set()
    thread = sender_thread

    if (
        thread
        and thread.is_alive()
        and thread is not threading.current_thread()
    ):
        thread.join(timeout=3)

    with state_lock:
        state["sender_running"] = False


# ==========================================
# GROUP NAME MONITOR
# EXISTING BEHAVIOUR PRESERVED
# ==========================================

def monitor_worker():
    log("Group monitor started.")

    try:
        while not monitor_stop.is_set():

            cl = get_client()

            with state_lock:
                thread_id = state["thread_id"].strip()
                locked_name = state["locked_name"]

                interval = max(
                    5,
                    min(300, int(state["interval"]))
                )

            if not cl:
                log("Monitor stopped: Instagram disconnected.")
                break

            if not thread_id or not locked_name:
                log("Configure group ID and locked name.")
                break

            try:
                with client_lock:
                    thread_info = cl.direct_thread(thread_id)

                current = (
                    getattr(thread_info, "thread_title", None)
                    or ""
                )

                with state_lock:
                    state["current_name"] = current or "—"

                if current and current != locked_name:

                    log(f"Group title changed: {current}")

                    with client_lock:
                        cl.direct_thread_update_title(
                            thread_id,
                            locked_name
                        )

                    log(f"Restored group title: {locked_name}")

                else:
                    log(
                        f"Group title checked: "
                        f"{current or 'unnamed'}"
                    )

            except Exception as exc:
                log(f"Monitor error: {exc}")

            monitor_stop.wait(interval)

    finally:
        with state_lock:
            state["monitor_running"] = False

        log("Group monitor stopped.")


# ==========================================
# MULTIPLE SESSION MESSAGE SENDER
# ==========================================

def sender_worker(
    messages,
    mode,
    min_delay,
    max_delay,
    thread_id
):
    sent = 0
    cycle = 0

    log("Multiple session sender started.")

    try:
        session_clients = get_clients()

        if not session_clients:
            log("Sender stopped: No connected sessions.")
            return

        log(
            f"Connected sessions available: "
            f"{len(session_clients)}"
        )

        # Continuous loop until Stop Sender is pressed.
        while not sender_stop.is_set():

            cycle += 1

            log(f"Starting cycle #{cycle}")

            # Session 1 -> Session 2 -> Session 3...
            for session_index, cl in enumerate(
                session_clients,
                start=1
            ):

                if sender_stop.is_set():
                    break

                username = cl.username or f"Session {session_index}"

                log(
                    f"Switching to Session {session_index}: "
                    f"@{username}"
                )

                queue = list(messages)

                if mode == "random":
                    random.shuffle(queue)

                # Current session sends its complete message list.
                for message_index, message in enumerate(
                    queue,
                    start=1
                ):

                    if sender_stop.is_set():
                        break

                    try:
                        with client_lock:
                            cl.direct_send(
                                message,
                                thread_ids=[thread_id]
                            )

                        sent += 1

                        log(
                            f"Session {session_index} "
                            f"(@{username}): "
                            f"Message {message_index}/"
                            f"{len(queue)} sent. "
                            f"Total: {sent}"
                        )

                    except Exception as exc:
                        log(
                            f"Session {session_index} "
                            f"send failed: {exc}"
                        )

                        # Skip remaining messages for this session
                        # and continue with the next session.
                        break

                    delay = random.randint(
                        min_delay,
                        max_delay
                    )

                    log(
                        f"Session {session_index}: "
                        f"Waiting {delay} seconds."
                    )

                    if sender_stop.wait(delay):
                        break

                if sender_stop.is_set():
                    break

                log(
                    f"Session {session_index} "
                    f"(@{username}) completed its turn."
                )

            if sender_stop.is_set():
                break

            log(
                f"Cycle #{cycle} completed. "
                f"Starting next cycle."
            )

        log(f"Sender finished. Total messages: {sent}")

    finally:
        with state_lock:
            state["sender_running"] = False


# ==========================================
# HOME
# ==========================================

@app.route("/")
def index():
    return render_template("index.html")


@app.get("/health")
def health():
    return jsonify({"ok": True})


# ==========================================
# MULTIPLE SESSION LOGIN
# ==========================================

@app.post("/api/login")
def api_login():
    global clients

    data = request.get_json(silent=True) or {}

    session_ids = parse_session_ids(
        data.get(
            "sessionids",
            data.get(
                "session_ids",
                data.get("sessionid", "")
            )
        )
    )

    if not session_ids:
        return jsonify({
            "ok": False,
            "error": "Enter at least one Session ID."
        }), 400

    stop_monitor()
    stop_sender()

    connected_clients = []
    errors = []

    for index, session_id in enumerate(
        session_ids,
        start=1
    ):

        try:
            new_client = Client()

            new_client.login_by_sessionid(session_id)

            username = new_client.username or "Connected"

            connected_clients.append(new_client)

            log(
                f"Session {index} connected successfully "
                f"as @{username}."
            )

        except Exception as exc:

            errors.append({
                "session": index,
                "error": str(exc)
            })

            log(
                f"Session {index} login failed: {exc}"
            )

    with client_lock:
        clients = connected_clients

    refresh_accounts()

    if not connected_clients:
        return jsonify({
            "ok": False,
            "error": "No session could be connected.",
            "session_errors": errors
        }), 400

    accounts = [
        cl.username or "Connected"
        for cl in connected_clients
    ]

    log(
        f"Login completed. "
        f"{len(connected_clients)} session(s) connected."
    )

    return jsonify({
        "ok": True,
        "account": accounts[0],
        "accounts": accounts,
        "connected": len(connected_clients),
        "session_errors": errors
    })


# ==========================================
# LOGOUT
# ==========================================

@app.post("/api/logout")
def api_logout():
    global clients

    stop_monitor()
    stop_sender()

    with client_lock:
        clients = []

    refresh_accounts()

    with state_lock:
        state["current_name"] = "—"

    log("All Instagram sessions logged out.")

    return jsonify({"ok": True})


# ==========================================
# CONFIG
# ==========================================

@app.get("/api/config")
def api_get_config():

    with state_lock:
        return jsonify({
            "ok": True,
            "thread_id": state["thread_id"],
            "locked_name": state["locked_name"],
            "interval": state["interval"],
            "planner": state["planner"]
        })


@app.post("/api/config")
def api_save_config():

    data = request.get_json(silent=True) or {}

    try:
        interval = int(
            data.get("interval", 15)
        )

        if not 1 <= interval <= 300:
            raise ValueError(
                "Interval must be between 1 and 300."
            )

        with state_lock:
            state["thread_id"] = str(
                data.get("thread_id", "")
            ).strip()

            state["locked_name"] = str(
                data.get("locked_name", "")
            ).strip()

            state["interval"] = interval

        save_config()

        log("Group settings saved.")

        return jsonify({"ok": True})

    except Exception as exc:
        return jsonify({
            "ok": False,
            "error": str(exc)
        }), 400


# ==========================================
# MESSAGE PLANNER
# ==========================================

@app.post("/api/planner")
def api_save_planner():

    data = request.get_json(silent=True) or {}

    messages = [
        line.strip()
        for line in str(
            data.get("messages", "")
        ).splitlines()
        if line.strip()
    ]

    mode = data.get(
        "message_type",
        "sequential"
    )

    if mode not in ("random", "sequential"):
        return jsonify({
            "ok": False,
            "error": "Invalid message order."
        }), 400

    try:
        min_delay = int(
            data.get("min_delay", 6)
        )

        max_delay = int(
            data.get("max_delay", 7)
        )

        if not (
            1 <= min_delay <= max_delay <= 3600
        ):
            raise ValueError(
                "Delays must be 1–3600 seconds."
            )

        with state_lock:
            state["planner"] = {
                "messages": messages,
                "message_type": mode,
                "min_delay": min_delay,
                "max_delay": max_delay
            }

        save_config()

        log(
            f"Planner saved ({len(messages)} messages)."
        )

        return jsonify({
            "ok": True,
            "count": len(messages)
        })

    except Exception as exc:
        return jsonify({
            "ok": False,
            "error": str(exc)
        }), 400


# ==========================================
# START SENDER
# ==========================================

@app.post("/api/send/start")
def api_send_start():
    global sender_thread

    data = request.get_json(silent=True) or {}

    supplied = data.get("messages")

    if isinstance(supplied, list):
        messages = [
            str(item).strip()
            for item in supplied
            if str(item).strip()
        ]
    else:
        with state_lock:
            messages = list(
                state["planner"]["messages"]
            )

    with state_lock:
        thread_id = state["thread_id"].strip()
        planner = dict(state["planner"])

    connected_clients = get_clients()

    if not connected_clients:
        return jsonify({
            "ok": False,
            "error": "Log in first."
        }), 400

    if not thread_id:
        return jsonify({
            "ok": False,
            "error": "Save a group thread ID first."
        }), 400

    if not messages:
        return jsonify({
            "ok": False,
            "error": "There are no messages."
        }), 400

    mode = planner.get(
        "message_type",
        "sequential"
    )

    min_delay = int(
        planner.get("min_delay", 6)
    )

    max_delay = int(
        planner.get("max_delay", 7)
    )

    with sender_lock:

        if sender_thread and sender_thread.is_alive():
            return jsonify({
                "ok": False,
                "error": "Sender is already running."
            }), 409

        sender_stop.clear()

        with state_lock:
            state["sender_running"] = True

        sender_thread = threading.Thread(
            target=sender_worker,
            args=(
                messages,
                mode,
                min_delay,
                max_delay,
                thread_id
            ),
            daemon=True
        )

        sender_thread.start()

    return jsonify({
        "ok": True,
        "count": len(messages),
        "connected": len(connected_clients)
    })


# ==========================================
# STOP SENDER
# ==========================================

@app.post("/api/send/stop")
def api_send_stop():

    stop_sender()

    log("Sender stop requested.")

    return jsonify({"ok": True})


# ==========================================
# START GROUP MONITOR
# ==========================================

@app.post("/api/start")
def api_start():
    global monitor_thread

    if not get_client():
        return jsonify({
            "ok": False,
            "error": "Log in first."
        }), 400

    with state_lock:
        if (
            not state["thread_id"]
            or not state["locked_name"]
        ):
            return jsonify({
                "ok": False,
                "error": "Save group settings first."
            }), 400

    with monitor_lock:

        if monitor_thread and monitor_thread.is_alive():
            return jsonify({
                "ok": False,
                "error": "Monitor already running."
            }), 409

        monitor_stop.clear()

        with state_lock:
            state["monitor_running"] = True

        monitor_thread = threading.Thread(
            target=monitor_worker,
            daemon=True
        )

        monitor_thread.start()

    return jsonify({"ok": True})


# ==========================================
# STOP GROUP MONITOR
# ==========================================

@app.post("/api/stop")
def api_stop():

    stop_monitor()

    return jsonify({"ok": True})


# ==========================================
# LIVE STATE
# ==========================================

@app.get("/api/state")
def api_state():

    with state_lock:
        return jsonify({
            "ok": True,
            "account": state["account"],
            "accounts": list(state["accounts"]),
            "connected_sessions": len(state["accounts"]),
            "current_name": state["current_name"],
            "monitor_running": state["monitor_running"],
            "sender_running": state["sender_running"],
            "logs": list(state["logs"])
        })


# ==========================================
# CLEAR LOGS
# ==========================================

@app.post("/api/logs/clear")
def api_clear_logs():

    with state_lock:
        state["logs"] = []

    return jsonify({"ok": True})


# ==========================================
# LOAD CONFIG AND RUN
# ==========================================

load_config()

if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False
    )
