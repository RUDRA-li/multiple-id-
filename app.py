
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
SESSION_FILE = Path(os.environ.get("SESSION_FILE", "session.json"))

state_lock = threading.RLock()
client_lock = threading.RLock()
monitor_lock = threading.Lock()
sender_lock = threading.Lock()
name_changer_lock = threading.Lock()
session_restore_lock = threading.Lock()

client = None
monitor_thread = None
sender_thread = None
name_changer_thread = None

monitor_stop = threading.Event()
sender_stop = threading.Event()
name_changer_stop = threading.Event()

session_restore_started = False

state = {
    "account": None,
    "thread_id": "",
    "locked_name": "",
    "interval": 15,
    "current_name": "—",
    "monitor_running": False,
    "sender_running": False,
    "name_changer_running": False,
    "session_status": "not_checked",

    "planner": {
        "messages": [],
        "message_type": "sequential",
        "min_delay": 6,
        "max_delay": 7
    },

    "name_changer": {
        "names": [],
        "min_delay": 10,
        "max_delay": 20
    },

    "logs": []
}


# -------------------------------
# LOGGING
# -------------------------------

def log(message):
    entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "message": str(message)
    }

    with state_lock:
        state["logs"].append(entry)
        state["logs"] = state["logs"][-150:]


# -------------------------------
# CONFIGURATION
# -------------------------------

def save_config():
    with state_lock:
        data = {
            "thread_id": state["thread_id"],
            "locked_name": state["locked_name"],
            "interval": state["interval"],
            "planner": state["planner"],
            "name_changer": state["name_changer"]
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

            state["name_changer"].update(
                data.get("name_changer", {})
            )

    except Exception as exc:
        logging.exception("Config load failed: %s", exc)


# -------------------------------
# SESSION STORAGE
# -------------------------------

def save_session(session_id):
    """Save the session ID locally with restricted file permissions."""

    try:
        SESSION_FILE.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        SESSION_FILE.write_text(
            json.dumps({
                "sessionid": session_id
            }),
            encoding="utf-8"
        )

        try:
            os.chmod(SESSION_FILE, 0o600)
        except OSError:
            pass

        log("Instagram session saved securely.")

    except Exception as exc:
        log(f"Could not save session: {exc}")


def delete_session():
    try:
        if SESSION_FILE.exists():
            SESSION_FILE.unlink()
    except Exception as exc:
        log(f"Could not delete saved session: {exc}")


def restore_session():
    global client

    if not SESSION_FILE.exists():
        with state_lock:
            state["session_status"] = "not_saved"

        log("No saved Instagram session found.")
        return

    try:
        saved_data = json.loads(
            SESSION_FILE.read_text(encoding="utf-8")
        )

        session_id = str(
            saved_data.get("sessionid", "")
        ).strip()

        if not session_id:
            raise ValueError("Saved session ID is empty.")

        new_client = Client()
        new_client.login_by_sessionid(session_id)

        username = new_client.username or "Connected"

        with client_lock:
            client = new_client

        with state_lock:
            state["account"] = username
            state["session_status"] = "connected"

        log(f"Saved session restored for @{username}.")

    except Exception as exc:
        with client_lock:
            client = None

        with state_lock:
            state["account"] = None
            state["session_status"] = "expired"

        log(f"Saved session could not be restored: {exc}")
        log("Please log in again with a new session ID.")


def start_session_restore():
    global session_restore_started

    with session_restore_lock:
        if session_restore_started:
            return

        session_restore_started = True

        threading.Thread(
            target=restore_session,
            daemon=True
        ).start()


@app.before_request
def automatic_session_restore():
    start_session_restore()


# -------------------------------
# CLIENT
# -------------------------------

def get_client():
    with client_lock:
        return client


# -------------------------------
# STOP FUNCTIONS
# -------------------------------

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


def stop_name_changer():
    global name_changer_thread

    name_changer_stop.set()
    thread = name_changer_thread

    if (
        thread
        and thread.is_alive()
        and thread is not threading.current_thread()
    ):
        thread.join(timeout=3)

    with state_lock:
        state["name_changer_running"] = False


# -------------------------------
# GROUP NAME MONITOR
# -------------------------------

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


# -------------------------------
# CONTINUOUS MESSAGE SENDER
# -------------------------------

def sender_worker(
    messages,
    mode,
    min_delay,
    max_delay,
    thread_id
):
    sent = 0
    cycle = 0

    log(f"Sender started with {len(messages)} messages.")

    try:
        cl = get_client()

        if not cl:
            log("Sender stopped: Instagram disconnected.")
            return

        while not sender_stop.is_set():

            cycle += 1
            queue = list(messages)

            if mode == "random":
                random.shuffle(queue)

            log(f"Starting cycle #{cycle}")

            for index, message in enumerate(queue, start=1):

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
                        f"Cycle {cycle}: "
                        f"Message {index}/{len(queue)} "
                        f"completed. Total: {sent}"
                    )

                except Exception as exc:
                    log(f"Send failed: {exc}")
                    sender_stop.set()
                    break

                delay = random.randint(
                    min_delay,
                    max_delay
                )

                log(f"Waiting {delay} seconds.")

                if sender_stop.wait(delay):
                    break

        log(f"Sender finished. Total: {sent}")

    finally:
        with state_lock:
            state["sender_running"] = False


# -------------------------------
# MULTIPLE GROUP NAME CHANGER
# -------------------------------

def name_changer_worker(
    names,
    min_delay,
    max_delay,
    thread_id
):
    changes = 0

    log(
        f"Name changer started with {len(names)} names."
    )

    try:
        cl = get_client()

        if not cl:
            log("Name changer stopped: Instagram disconnected.")
            return

        while not name_changer_stop.is_set():

            for index, name in enumerate(names, start=1):

                if name_changer_stop.is_set():
                    break

                try:
                    with client_lock:
                        cl.direct_thread_update_title(
                            thread_id,
                            name
                        )

                    changes += 1

                    with state_lock:
                        state["current_name"] = name

                    log(
                        f"Group name changed to: {name} "
                        f"({index}/{len(names)}). "
                        f"Total changes: {changes}"
                    )

                except Exception as exc:
                    log(f"Name change failed: {exc}")
                    name_changer_stop.set()
                    break

                delay = random.randint(
                    min_delay,
                    max_delay
                )

                log(
                    f"Next name change in {delay} seconds."
                )

                if name_changer_stop.wait(delay):
                    break

    finally:
        with state_lock:
            state["name_changer_running"] = False

        log(
            f"Name changer stopped. Total changes: {changes}"
        )


# -------------------------------
# HOME
# -------------------------------

@app.route("/")
def index():
    return render_template("index.html")


@app.get("/health")
def health():
    return jsonify({"ok": True})


# -------------------------------
# LOGIN
# -------------------------------

@app.post("/api/login")
def api_login():
    global client

    data = request.get_json(silent=True) or {}

    session_id = str(
        data.get("sessionid", "")
    ).strip()

    if not session_id:
        return jsonify({
            "ok": False,
            "error": "Enter your session ID."
        }), 400

    stop_monitor()
    stop_sender()
    stop_name_changer()

    try:
        new_client = Client()
        new_client.login_by_sessionid(session_id)

        username = new_client.username or "Connected"

        with client_lock:
            client = new_client

        with state_lock:
            state["account"] = username
            state["session_status"] = "connected"

        save_session(session_id)

        log(f"Logged in as @{username}")

        return jsonify({
            "ok": True,
            "account": username
        })

    except Exception as exc:

        with client_lock:
            client = None

        with state_lock:
            state["account"] = None
            state["session_status"] = "expired"

        log(f"Login failed: {exc}")

        return jsonify({
            "ok": False,
            "error": str(exc)
        }), 400


# -------------------------------
# LOGOUT
# -------------------------------

@app.post("/api/logout")
def api_logout():
    global client

    stop_monitor()
    stop_sender()
    stop_name_changer()

    with client_lock:
        client = None

    with state_lock:
        state["account"] = None
        state["session_status"] = "not_saved"

    delete_session()

    log("Logged out. Saved session deleted.")

    return jsonify({"ok": True})


# -------------------------------
# CONFIG
# -------------------------------

@app.get("/api/config")
def api_get_config():

    with state_lock:
        return jsonify({
            "ok": True,
            "thread_id": state["thread_id"],
            "locked_name": state["locked_name"],
            "interval": state["interval"],
            "planner": state["planner"],
            "name_changer": state["name_changer"]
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


# -------------------------------
# MESSAGE PLANNER
# -------------------------------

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
        min_delay = int(data.get("min_delay", 6))
        max_delay = int(data.get("max_delay", 7))

        if not 1 <= min_delay <= max_delay <= 3600:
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

        log(f"Planner saved ({len(messages)} messages).")

        return jsonify({
            "ok": True,
            "count": len(messages)
        })

    except Exception as exc:
        return jsonify({
            "ok": False,
            "error": str(exc)
        }), 400


# -------------------------------
# START MESSAGE SENDER
# -------------------------------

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

    if not get_client():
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

    mode = planner.get("message_type", "sequential")
    min_delay = int(planner.get("min_delay", 6))
    max_delay = int(planner.get("max_delay", 7))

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
        "count": len(messages)
    })


# -------------------------------
# STOP MESSAGE SENDER
# -------------------------------

@app.post("/api/send/stop")
def api_send_stop():

    stop_sender()
    log("Sender stop requested.")

    return jsonify({"ok": True})


# -------------------------------
# SAVE MULTIPLE GROUP NAMES
# -------------------------------

@app.post("/api/name-changer/config")
def api_save_name_changer():

    data = request.get_json(silent=True) or {}

    names = [
        line.strip()
        for line in str(
            data.get("names", "")
        ).splitlines()
        if line.strip()
    ]

    try:
        min_delay = int(data.get("min_delay", 10))
        max_delay = int(data.get("max_delay", 20))

        if not 1 <= min_delay <= max_delay <= 3600:
            raise ValueError(
                "Delays must be 1–3600 seconds."
            )

        if not names:
            raise ValueError(
                "Enter at least one group name."
            )

        if len(names) > 50:
            raise ValueError(
                "Maximum 50 group names allowed."
            )

        with state_lock:
            state["name_changer"] = {
                "names": names,
                "min_delay": min_delay,
                "max_delay": max_delay
            }

        save_config()

        log(
            f"Name changer settings saved "
            f"({len(names)} names)."
        )

        return jsonify({
            "ok": True,
            "count": len(names)
        })

    except Exception as exc:
        return jsonify({
            "ok": False,
            "error": str(exc)
        }), 400


# -------------------------------
# START MULTIPLE NAME CHANGER
# -------------------------------

@app.post("/api/name-changer/start")
def api_name_changer_start():
    global name_changer_thread

    if not get_client():
        return jsonify({
            "ok": False,
            "error": "Log in first."
        }), 400

    with state_lock:
        thread_id = state["thread_id"].strip()
        settings = dict(state["name_changer"])
        monitor_running = state["monitor_running"]

    if not thread_id:
        return jsonify({
            "ok": False,
            "error": "Save a group thread ID first."
        }), 400

    if monitor_running:
        return jsonify({
            "ok": False,
            "error": (
                "Stop the locked-name monitor before "
                "starting the name changer."
            )
        }), 409

    names = list(settings.get("names", []))

    if not names:
        return jsonify({
            "ok": False,
            "error": "Save at least one group name first."
        }), 400

    min_delay = int(settings.get("min_delay", 10))
    max_delay = int(settings.get("max_delay", 20))

    with name_changer_lock:

        if (
            name_changer_thread
            and name_changer_thread.is_alive()
        ):
            return jsonify({
                "ok": False,
                "error": "Name changer is already running."
            }), 409

        name_changer_stop.clear()

        with state_lock:
            state["name_changer_running"] = True

        name_changer_thread = threading.Thread(
            target=name_changer_worker,
            args=(
                names,
                min_delay,
                max_delay,
                thread_id
            ),
            daemon=True
        )

        name_changer_thread.start()

    return jsonify({
        "ok": True,
        "count": len(names)
    })


# -------------------------------
# STOP MULTIPLE NAME CHANGER
# -------------------------------

@app.post("/api/name-changer/stop")
def api_name_changer_stop():

    stop_name_changer()
    log("Name changer stop requested.")

    return jsonify({"ok": True})


# -------------------------------
# START GROUP MONITOR
# -------------------------------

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

        name_changer_running = state["name_changer_running"]

    if name_changer_running:
        return jsonify({
            "ok": False,
            "error": (
                "Stop the name changer before starting "
                "the locked-name monitor."
            )
        }), 409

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


# -------------------------------
# STOP GROUP MONITOR
# -------------------------------

@app.post("/api/stop")
def api_stop():

    stop_monitor()

    return jsonify({"ok": True})


# -------------------------------
# LIVE STATE
# -------------------------------

@app.get("/api/state")
def api_state():

    with state_lock:
        return jsonify({
            "ok": True,
            "account": state["account"],
            "current_name": state["current_name"],
            "monitor_running": state["monitor_running"],
            "sender_running": state["sender_running"],
            "name_changer_running": state["name_changer_running"],
            "session_status": state["session_status"],
            "logs": list(state["logs"])
        })


# -------------------------------
# CLEAR LOGS
# -------------------------------

@app.post("/api/logs/clear")
def api_clear_logs():

    with state_lock:
        state["logs"] = []

    return jsonify({"ok": True})


# -------------------------------
# LOAD CONFIG AND RUN
# -------------------------------

load_config()

if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False
    )
