
import os
import json
import random
import threading
import logging
import time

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

clients = []
client = None

monitor_thread = None
sender_thread = None

monitor_stop = threading.Event()
sender_stop = threading.Event()

saved_session_ids = []

state = {
    "account": None,
    "accounts": [],
    "thread_id": "",
    "thread_ids": [],
    "locked_name": "",
    "interval": 15,
    "current_name": "—",
    "monitor_running": False,
    "sender_running": False,
    "name_changer": {
        "names": [],
        "min_delay": 10,
        "max_delay": 20
    },
    "planner": {
        "messages": [],
        "message_type": "sequential",
        "min_delay": 6,
        "max_delay": 7
    },
    "logs": []
}

# =====================================
# HELPERS
# =====================================

def log(message):
    entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "message": str(message)
    }

    with state_lock:
        state["logs"].append(entry)
        state["logs"] = state["logs"][-150:]

def parse_list(value):
    if isinstance(value, list):
        values = value
    else:
        values = str(value or "").replace("\n", ",").split(",")

    result = []

    for item in values:
        item = str(item).strip()

        if item and item not in result:
            result.append(item)

    return result

def get_groups():
    with state_lock:
        groups = list(state["thread_ids"])

        if not groups and state["thread_id"]:
            groups = parse_list(state["thread_id"])

        return groups

def get_clients():
    with client_lock:
        return list(clients)

def get_client():
    with client_lock:
        return clients[0] if clients else None

def refresh_accounts():
    accounts = []

    for cl in get_clients():
        accounts.append(cl.username or "Connected")

    with state_lock:
        state["accounts"] = accounts
        state["account"] = accounts[0] if accounts else None

def atomic_save_file(file_path, data):
    file_path.parent.mkdir(parents=True, exist_ok=True)

    temp_file = file_path.with_suffix(
        file_path.suffix + ".tmp"
    )

    temp_file.write_text(
        json.dumps(data, indent=2),
        encoding="utf-8"
    )

    try:
        os.chmod(temp_file, 0o600)
    except OSError:
        pass

    temp_file.replace(file_path)

    try:
        os.chmod(file_path, 0o600)
    except OSError:
        pass

def atomic_save(data):
    atomic_save_file(DATA_FILE, data)

def save_sessions():
    with client_lock:
        session_ids = list(saved_session_ids)

    atomic_save_file(
        SESSION_FILE,
        {"session_ids": session_ids}
    )

    log(
        f"Saved {len(session_ids)} session ID(s) "
        f"to {SESSION_FILE.name}."
    )

def save_config():
    with state_lock:
        data = {
            "thread_id": state["thread_id"],
            "thread_ids": state["thread_ids"],
            "locked_name": state["locked_name"],
            "interval": state["interval"],
            "name_changer": state["name_changer"],
            "planner": state["planner"]
        }

    try:
        atomic_save(data)
    except Exception as exc:
        log(f"Could not save configuration: {exc}")

def load_config():
    if not DATA_FILE.exists():
        return

    try:
        data = json.loads(
            DATA_FILE.read_text(encoding="utf-8")
        )

        with state_lock:
            groups = data.get("thread_ids", [])

            if not groups:
                groups = parse_list(
                    data.get("thread_id", "")
                )

            state["thread_ids"] = parse_list(groups)
            state["thread_id"] = ",".join(
                state["thread_ids"]
            )

            state["locked_name"] = str(
                data.get("locked_name", "")
            )

            state["interval"] = int(
                data.get("interval", 15)
            )

            state["name_changer"].update(
                data.get("name_changer", {})
            )

            state["planner"].update(
                data.get("planner", {})
            )

        log("Saved configuration loaded.")

    except Exception as exc:
        logging.exception(
            "Config load failed: %s",
            exc
        )

def load_sessions():
    session_ids = []

    if SESSION_FILE.exists():
        try:
            data = json.loads(
                SESSION_FILE.read_text(encoding="utf-8")
            )

            if isinstance(data, list):
                session_ids = parse_list(data)

            elif isinstance(data, dict):
                session_ids = parse_list(
                    data.get("session_ids", [])
                )

        except Exception as exc:
            logging.exception(
                "Session file load failed: %s",
                exc
            )

    elif DATA_FILE.exists():
        try:
            old_data = json.loads(
                DATA_FILE.read_text(encoding="utf-8")
            )

            session_ids = parse_list(
                old_data.get("session_ids", [])
            )

            if session_ids:
                atomic_save_file(
                    SESSION_FILE,
                    {"session_ids": session_ids}
                )

                log(
                    "Migrated saved sessions from "
                    "config.json to session.json."
                )

        except Exception as exc:
            logging.exception(
                "Legacy session migration failed: %s",
                exc
            )

    with client_lock:
        saved_session_ids.clear()
        saved_session_ids.extend(session_ids)

    if session_ids:
        log(
            f"Loaded {len(session_ids)} saved session ID(s) "
            f"from {SESSION_FILE.name}."
        )

# =====================================
# SESSION MANAGEMENT
# =====================================

def connect_session(session_id):
    session_id = str(session_id).strip()

    session_id = session_id.strip('"').strip("'")

    if session_id.startswith("sessionid="):
        session_id = session_id[len("sessionid="):]

    session_id = session_id.strip()

    if not session_id:
        raise ValueError("Empty session ID")

    cl = Client()

    cl.login_by_sessionid(session_id)

    if not cl.username:
        raise ValueError(
            "Instagram username could not be verified."
        )

    return cl

def restore_sessions():
    global client

    with client_lock:
        ids = list(saved_session_ids)

    if not ids:
        return

    log(f"Restoring {len(ids)} saved session(s).")

    restored = []

    for index, session_id in enumerate(ids, start=1):
        try:
            cl = connect_session(session_id)

            restored.append(cl)

            log(
                f"Session {index} restored: "
                f"@{cl.username}"
            )

        except Exception as exc:
            log(
                f"Session {index} restore failed: "
                f"{type(exc).__name__}: {exc}"
            )

    with client_lock:
        clients.clear()
        clients.extend(restored)

        client = clients[0] if clients else None

    refresh_accounts()

    log(
        f"Session restoration completed: "
        f"{len(restored)} connected."
    )

def login_sessions(session_ids):
    global client

    connected = []
    successful_sessions = []
    errors = []

    for index, session_id in enumerate(
        session_ids,
        start=1
    ):
        try:
            cl = connect_session(session_id)

            connected.append(cl)
            successful_sessions.append(session_id)

            log(
                f"Session {index} connected successfully: "
                f"@{cl.username}"
            )

        except Exception as exc:
            error_message = str(exc)

            errors.append({
                "session": index,
                "error": (
                    f"{type(exc).__name__}: "
                    f"{error_message}"
                )
            })

            log(
                f"Session {index} login failed: "
                f"{type(exc).__name__}: {error_message}"
            )

    if connected:
        with client_lock:
            clients.clear()
            clients.extend(connected)

            client = clients[0]

            saved_session_ids.clear()
            saved_session_ids.extend(
                successful_sessions
            )

        refresh_accounts()
        save_sessions()

        log(
            f"Login completed: {len(connected)} successful, "
            f"{len(errors)} failed."
        )

        return True, errors

    log("Login failed: No valid session could be connected.")

    return False, errors

# =====================================
# STOP CONTROLS
# =====================================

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

# =====================================
# GROUP NAME MONITOR
# =====================================

def monitor_worker():
    log(
        "Group Name Monitor started "
        "with integrated name rotation."
    )

    name_index = 0
    changes = 0

    try:
        while not monitor_stop.is_set():

            session_clients = get_clients()
            groups = get_groups()

            with state_lock:
                configured = dict(
                    state.get("name_changer", {})
                )

                fallback_name = state.get(
                    "locked_name", ""
                )

            names = (
                parse_list(configured.get("names", []))
                or parse_list(fallback_name)
            )

            min_delay = int(
                configured.get("min_delay", 10)
            )

            max_delay = int(
                configured.get("max_delay", 20)
            )

            if not session_clients:
                log(
                    "Monitor stopped: "
                    "No connected sessions."
                )
                break

            if not groups or not names:
                log(
                    "Configure group IDs and "
                    "at least one group name."
                )
                break

            new_name = names[
                name_index % len(names)
            ]

            name_index += 1

            log(
                f"Applying name "
                f"{name_index}/{len(names)}: "
                f"'{new_name}'"
            )

            for group_index, thread_id in enumerate(
                groups,
                start=1
            ):
                if monitor_stop.is_set():
                    break

                for session_index, cl in enumerate(
                    session_clients,
                    start=1
                ):
                    if monitor_stop.is_set():
                        break

                    try:
                        with client_lock:
                            thread_info = cl.direct_thread(
                                thread_id
                            )

                            current = (
                                getattr(
                                    thread_info,
                                    "thread_title",
                                    None
                                ) or ""
                            )

                            if current != new_name:
                                cl.direct_thread_update_title(
                                    thread_id,
                                    new_name
                                )

                                changes += 1

                                log(
                                    f"Group {group_index} | "
                                    f"Session {session_index}: "
                                    f"name changed to "
                                    f"'{new_name}'. "
                                    f"Updates: {changes}"
                                )

                            else:
                                log(
                                    f"Group {group_index} | "
                                    f"Session {session_index}: "
                                    f"name already matches "
                                    f"'{new_name}'."
                                )

                        with state_lock:
                            state["current_name"] = new_name

                    except Exception as exc:
                        log(
                            f"Group {thread_id} | "
                            f"Session {session_index} "
                            f"error: {exc}"
                        )

            if monitor_stop.is_set():
                break

            delay = random.randint(
                min_delay,
                max_delay
            )

            log(
                f"Next name in {delay} seconds "
                f"(delay range {min_delay}-{max_delay}s)."
            )

            if monitor_stop.wait(delay):
                break

        log(
            f"Group Name Monitor finished. "
            f"Total name updates: {changes}"
        )

    finally:
        with state_lock:
            state["monitor_running"] = False

        log("Group Name Monitor stopped.")

# =====================================
# REPEATED MESSAGE SENDER
# =====================================

def sender_worker(
    messages,
    mode,
    min_delay,
    max_delay,
    thread_ids
):
    sent = 0
    cycle = 0

    log(
        f"Sender started: {len(messages)} messages, "
        f"{len(thread_ids)} group(s)."
    )

    try:
        while not sender_stop.is_set():

            session_clients = get_clients()

            if not session_clients:
                log(
                    "Sender stopped: "
                    "No connected sessions."
                )
                break

            cycle += 1

            log(
                f"Starting message cycle #{cycle}"
            )

            for group_index, thread_id in enumerate(
                thread_ids,
                start=1
            ):
                if sender_stop.is_set():
                    break

                log(
                    f"Switching to Group "
                    f"{group_index}/{len(thread_ids)}: "
                    f"{thread_id}"
                )

                for session_index, cl in enumerate(
                    session_clients,
                    start=1
                ):
                    if sender_stop.is_set():
                        break

                    username = (
                        cl.username
                        or f"Session {session_index}"
                    )

                    log(
                        f"Using Session {session_index}/"
                        f"{len(session_clients)} "
                        f"(@{username}) for Group "
                        f"{group_index}."
                    )

                    queue = list(messages)

                    if mode == "random":
                        random.shuffle(queue)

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
                                f"Group {group_index} | "
                                f"Session {session_index} | "
                                f"Message "
                                f"{message_index}/{len(queue)} "
                                f"sent. Total: {sent}"
                            )

                        except Exception as exc:
                            log(
                                f"Send failed | "
                                f"Group {thread_id} | "
                                f"Session {session_index}: "
                                f"{exc}"
                            )

                            continue

                        delay = random.randint(
                            min_delay,
                            max_delay
                        )

                        log(
                            f"Waiting {delay} seconds."
                        )

                        if sender_stop.wait(delay):
                            break

            if sender_stop.is_set():
                break

        log(
            f"Sender finished. Total sent: {sent}"
        )

    finally:
        with state_lock:
            state["sender_running"] = False

# =====================================
# HOME AND HEALTH
# =====================================

@app.route("/")
def index():
    return render_template("index.html")

@app.get("/health")
def health():
    return jsonify({"ok": True})

# =====================================
# LOGIN
# =====================================

@app.post("/api/login")
def api_login():
    data = request.get_json(silent=True) or {}

    session_ids = parse_list(
        data.get("sessionids")
        or data.get("session_ids")
        or data.get("sessionid", "")
    )

    if not session_ids:
        return jsonify({
            "ok": False,
            "error": "Enter at least one session ID."
        }), 400

    stop_monitor()
    stop_sender()

    success, errors = login_sessions(session_ids)

    if not success:
        return jsonify({
            "ok": False,
            "error": "No session could be connected.",
            "session_errors": errors
        }), 400

    with state_lock:
        accounts = list(state["accounts"])

    return jsonify({
        "ok": True,
        "account": (
            accounts[0] if accounts else "Connected"
        ),
        "accounts": accounts,
        "connected": len(accounts),
        "session_errors": errors
    })

# =====================================
# SAVED SESSION STATUS
# =====================================

@app.get("/api/sessions")
def api_sessions():
    with client_lock:
        saved_count = len(saved_session_ids)

    with state_lock:
        accounts = list(state["accounts"])

    return jsonify({
        "ok": True,
        "saved_count": saved_count,
        "connected_count": len(accounts),
        "accounts": accounts
    })

# =====================================
# LOGOUT
# =====================================

@app.post("/api/logout")
def api_logout():
    global client

    stop_monitor()
    stop_sender()

    with client_lock:
        clients.clear()
        client = None

    refresh_accounts()

    log(
        "Logged out. Saved sessions retained."
    )

    return jsonify({
        "ok": True,
        "saved_sessions": len(saved_session_ids)
    })

# =====================================
# CONFIG
# =====================================

@app.get("/api/config")
def api_get_config():
    with state_lock:
        return jsonify({
            "ok": True,
            "thread_id": state["thread_id"],
            "thread_ids": state["thread_ids"],
            "locked_name": state["locked_name"],
            "interval": state["interval"],
            "name_changer": state["name_changer"],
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

        groups = parse_list(
            data.get("thread_ids")
            or data.get("thread_id", "")
        )

        locked_name = str(
            data.get("locked_name", "")
        ).strip()

        names = parse_list(locked_name)

        min_delay = int(
            data.get("min_delay", 10)
        )

        max_delay = int(
            data.get("max_delay", 20)
        )

        if not names:
            raise ValueError(
                "Enter at least one group name, "
                "separated by commas."
            )

        if (
            len(names) > 100
            or any(len(name) > 80 for name in names)
        ):
            raise ValueError(
                "Maximum 100 names are allowed; "
                "each name must be 80 characters or fewer."
            )

        if not 1 <= min_delay <= max_delay <= 3600:
            raise ValueError(
                "Delay must be 1–3600 seconds, "
                "and minimum cannot exceed maximum."
            )

        with state_lock:
            state["thread_ids"] = groups

            state["thread_id"] = ",".join(groups)

            state["locked_name"] = locked_name

            state["interval"] = interval

            state["name_changer"] = {
                "names": names,
                "min_delay": min_delay,
                "max_delay": max_delay
            }

        save_config()

        log(
            f"Group settings saved: {len(groups)} group(s)."
        )

        return jsonify({
            "ok": True,
            "groups": groups,
            "count": len(groups)
        })

    except Exception as exc:
        return jsonify({
            "ok": False,
            "error": str(exc)
        }), 400

# =====================================
# MESSAGE PLANNER
# =====================================

@app.post("/api/planner")
def api_save_planner():
    data = request.get_json(silent=True) or {}

    supplied = data.get("messages", "")

    if isinstance(supplied, list):
        messages = [
            str(item).strip()
            for item in supplied
            if str(item).strip()
        ]

    else:
        messages = [
            line.strip()
            for line in str(supplied).splitlines()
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

# =====================================
# START SENDER
# =====================================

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

    groups = parse_list(
        data.get("thread_ids")
        or get_groups()
    )

    with state_lock:
        planner = dict(state["planner"])

    if not get_client():
        return jsonify({
            "ok": False,
            "error": "Log in first."
        }), 400

    if not groups:
        return jsonify({
            "ok": False,
            "error": "Save at least one group ID first."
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
                groups
            ),
            daemon=True
        )

        sender_thread.start()

    return jsonify({
        "ok": True,
        "count": len(messages),
        "groups": len(groups)
    })

# =====================================
# STOP SENDER
# =====================================

@app.post("/api/send/stop")
def api_send_stop():
    stop_sender()

    log("Sender stop requested.")

    return jsonify({"ok": True})

# =====================================
# START GROUP MONITOR
# =====================================

@app.post("/api/start")
def api_start():
    global monitor_thread

    if not get_clients():
        return jsonify({
            "ok": False,
            "error": "Log in first."
        }), 400

    groups = get_groups()

    with state_lock:
        names = (
            parse_list(
                state.get(
                    "name_changer", {}
                ).get("names", [])
            )
            or parse_list(
                state["locked_name"]
            )
        )

    if not groups or not names:
        return jsonify({
            "ok": False,
            "error": (
                "Save group IDs and at least one "
                "comma-separated group name first."
            )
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

    return jsonify({
        "ok": True,
        "groups": len(groups),
        "sessions": len(get_clients())
    })

# =====================================
# STOP GROUP MONITOR
# =====================================

@app.post("/api/stop")
def api_stop():
    stop_monitor()

    return jsonify({"ok": True})

# =====================================
# LIVE STATE
# =====================================

@app.get("/api/state")
def api_state():
    with state_lock:
        return jsonify({
            "ok": True,
            "account": state["account"],
            "accounts": state["accounts"],
            "current_name": state["current_name"],
            "monitor_running": state["monitor_running"],
            "sender_running": state["sender_running"],
            "logs": list(state["logs"])
        })

# =====================================
# CLEAR LOGS
# =====================================

@app.post("/api/logs/clear")
def api_clear_logs():
    with state_lock:
        state["logs"] = []

    return jsonify({"ok": True})

# =====================================
# STARTUP
# =====================================

load_config()
load_sessions()

if saved_session_ids:
    threading.Thread(
        target=restore_sessions,
        daemon=True
    ).start()

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
    )
