
import os
import json
import random
import threading
import logging
import time

from pathlib import Path
from datetime import datetime
from http.cookies import SimpleCookie

from flask import Flask, render_template, request, jsonify
from instagrapi import Client

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 256 * 1024

DATA_FILE = Path(os.environ.get("CONFIG_FILE", "config.json"))
SESSION_FILE = Path(os.environ.get("SESSION_FILE", "session.json"))

state_lock = threading.RLock()
client_lock = threading.RLock()
monitor_lock = threading.Lock()
sender_lock = threading.Lock()

clients = []
client = None

monitor_stop = threading.Event()
sender_stop = threading.Event()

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
    """Accept comma-separated, newline-separated or list values."""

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

    temp_file = file_path.with_suffix(file_path.suffix + ".tmp")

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


saved_session_ids = []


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
    """Load saved session IDs from session.json."""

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
# SESSION MANAGEMENT - IMPROVED
# =====================================

def extract_session_id(value):
    """
    Accept:
    1. Raw sessionid value
    2. sessionid=VALUE
    3. Full browser Cookie header
    """

    raw = str(value or "").strip()

    if not raw:
        raise ValueError("Session ID is empty.")

    if raw.lower().startswith("cookie:"):
        raw = raw.split(":", 1)[1].strip()

    if "sessionid=" in raw.lower():
        cookie = SimpleCookie()

        try:
            cookie.load(raw)
        except Exception:
            pass

        if "sessionid" in cookie:
            raw = cookie["sessionid"].value
        else:
            for item in raw.split(";"):
                item = item.strip()

                if item.lower().startswith("sessionid="):
                    raw = item.split("=", 1)[1].strip()
                    break

    raw = raw.strip().strip('"').strip("'")

    if not raw:
        raise ValueError(
            "Could not extract sessionid from input."
        )

    if ";" in raw or raw.lower().startswith("sessionid="):
        raise ValueError(
            "Invalid session format. "
            "Please provide the sessionid cookie."
        )

    return raw


def connect_session(session_id):
    """
    Connect and verify an Instagram session.
    """

    clean_session_id = extract_session_id(session_id)

    cl = Client()

    cl.login_by_sessionid(clean_session_id)

    account = cl.account_info()

    username = getattr(account, "username", None)

    if not username:
        raise RuntimeError(
            "Instagram did not return an authenticated username."
        )

    cl.username = username

    return cl


def restore_sessions():
    global client

    with client_lock:
        ids = list(saved_session_ids)

    if not ids:
        return

    log(
        f"Restoring {len(ids)} saved session(s)."
    )

    restored = []

    for index, session_id in enumerate(ids, start=1):
        try:
            cl = connect_session(session_id)

            restored.append(cl)

            log(
                f"Session {index} restored successfully: "
                f"@{cl.username}"
            )

        except Exception as exc:
            log(
                f"Session {index} restore failed "
                f"({type(exc).__name__}): {exc}"
            )

    with client_lock:
        clients.clear()
        clients.extend(restored)

        client = clients[0] if clients else None

    refresh_accounts()

    log(
        f"Session restoration complete: "
        f"{len(restored)}/{len(ids)} connected."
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
            clean_session_id = extract_session_id(
                session_id
            )

            cl = connect_session(clean_session_id)

            connected.append(cl)
            successful_sessions.append(
                clean_session_id
            )

            log(
                f"Session {index} connected and verified: "
                f"@{cl.username}"
            )

        except Exception as exc:
            error_message = (
                f"{type(exc).__name__}: {str(exc)}"
            )

            errors.append({
                "session": index,
                "error": error_message
            })

            log(
                f"Session {index} login failed: "
                f"{error_message}"
            )

    if not connected:
        log(
            "Login failed: No session could be connected."
        )

        return False, errors

    with client_lock:
        clients.clear()
        clients.extend(connected)

        client = clients[0]

        saved_session_ids.clear()
        saved_session_ids.extend(successful_sessions)

    refresh_accounts()
    save_sessions()

    log(
        f"Login completed: {len(connected)} of "
        f"{len(session_ids)} session(s) connected."
    )

    return True, errors

# =====================================
# GROUP-BY-GROUP ORCHESTRATOR
# =====================================

orchestrator_thread = None
orchestrator_lock = threading.Lock()


def stop_monitor():
    """Stop only name changing."""
    with state_lock:
        state["monitor_running"] = False


def stop_sender():
    """Stop only message sending."""
    with state_lock:
        state["sender_running"] = False


def feature_running(feature):
    with state_lock:
        return bool(state.get(feature, False))


def wait_for_feature(feature, seconds):
    """
    Interruptible delay.
    Stopping one feature does not stop the other.
    """

    end_time = time.monotonic() + max(0, seconds)

    while time.monotonic() < end_time:
        if not feature_running(feature):
            return False

        remaining = end_time - time.monotonic()

        time.sleep(
            min(0.25, max(0, remaining))
        )

    return feature_running(feature)


def ensure_orchestrator():
    """Start one shared worker."""
    global orchestrator_thread

    with orchestrator_lock:
        if (
            orchestrator_thread
            and orchestrator_thread.is_alive()
        ):
            return

        orchestrator_thread = threading.Thread(
            target=orchestrator_worker,
            daemon=True,
            name="group-locker-orchestrator"
        )

        orchestrator_thread.start()


def orchestrator_worker():
    global orchestrator_thread

    sent = 0
    name_updates = 0
    cycle = 0
    name_index = 0

    log("Group sequence worker started.")

    try:
        while True:

            with state_lock:
                sender_active = bool(
                    state["sender_running"]
                )

                monitor_active = bool(
                    state["monitor_running"]
                )

                planner = dict(state["planner"])
                name_config = dict(state["name_changer"])
                fallback_name = state["locked_name"]

            if not sender_active and not monitor_active:
                break

            try:
                session_clients = get_clients()
                groups = get_groups()

                names = (
                    parse_list(
                        name_config.get("names", [])
                    )
                    or parse_list(fallback_name)
                )

                if not session_clients:
                    log("Waiting for connected sessions...")
                    time.sleep(3)
                    continue

                if not groups:
                    log("Waiting for configured groups...")
                    time.sleep(3)
                    continue

                if (
                    sender_active
                    and not planner.get("messages")
                ):
                    log(
                        "Message sending paused: "
                        "no saved messages."
                    )

                    with state_lock:
                        state["sender_running"] = False

                    continue

                if monitor_active and not names:
                    log(
                        "Name changing paused: "
                        "no configured names."
                    )

                    with state_lock:
                        state["monitor_running"] = False

                    continue

                cycle += 1

                message_min = int(
                    planner.get("min_delay", 6)
                )

                message_max = int(
                    planner.get("max_delay", 7)
                )

                name_min = int(
                    name_config.get("min_delay", 10)
                )

                name_max = int(
                    name_config.get("max_delay", 20)
                )

                cycle_name = (
                    names[name_index % len(names)]
                    if monitor_active and names
                    else None
                )

                log(
                    f"Starting group-by-group cycle #{cycle}."
                )

                for group_index, thread_id in enumerate(
                    groups,
                    start=1
                ):

                    with state_lock:
                        sender_active = bool(
                            state["sender_running"]
                        )

                        monitor_active = bool(
                            state["monitor_running"]
                        )

                        planner = dict(state["planner"])

                    if not sender_active and not monitor_active:
                        break

                    log(
                        f"Switching to Group "
                        f"{group_index}/{len(groups)}: "
                        f"{thread_id}"
                    )

                    # ---------------------------------
                    # 1. MESSAGE SENDER
                    # ---------------------------------

                    if sender_active:

                        for session_index, cl in enumerate(
                            session_clients,
                            start=1
                        ):

                            if not feature_running(
                                "sender_running"
                            ):
                                break

                            with state_lock:
                                current_planner = dict(
                                    state["planner"]
                                )

                            messages = list(
                                current_planner.get(
                                    "messages", []
                                )
                            )

                            if (
                                current_planner.get(
                                    "message_type"
                                ) == "random"
                            ):
                                random.shuffle(messages)

                            username = (
                                cl.username
                                or f"Session {session_index}"
                            )

                            log(
                                f"Group {group_index} | "
                                f"Session {session_index}/"
                                f"{len(session_clients)} "
                                f"(@{username})"
                            )

                            for message_index, message in enumerate(
                                messages,
                                start=1
                            ):

                                if not feature_running(
                                    "sender_running"
                                ):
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
                                        f"Message {message_index}/"
                                        f"{len(messages)} sent. "
                                        f"Total: {sent}"
                                    )

                                except Exception as exc:
                                    log(
                                        f"Send failed | "
                                        f"Group {thread_id} | "
                                        f"Session {session_index}: "
                                        f"{exc}"
                                    )

                                if feature_running(
                                    "sender_running"
                                ):

                                    with state_lock:
                                        current_planner = dict(
                                            state["planner"]
                                        )

                                    dmin = int(
                                        current_planner.get(
                                            "min_delay",
                                            message_min
                                        )
                                    )

                                    dmax = int(
                                        current_planner.get(
                                            "max_delay",
                                            message_max
                                        )
                                    )

                                    delay = random.randint(
                                        dmin,
                                        dmax
                                    )

                                    log(
                                        f"Message delay: {delay}s "
                                        f"(range {dmin}-{dmax}s)."
                                    )

                                    wait_for_feature(
                                        "sender_running",
                                        delay
                                    )

                    # ---------------------------------
                    # 2. NAME CHANGER
                    # ---------------------------------

                    if feature_running("monitor_running"):

                        with state_lock:
                            current_name_config = dict(
                                state["name_changer"]
                            )

                            current_fallback = (
                                state["locked_name"]
                            )

                        current_names = (
                            parse_list(
                                current_name_config.get(
                                    "names", []
                                )
                            )
                            or parse_list(current_fallback)
                        )

                        if current_names:

                            chosen_name = (
                                cycle_name
                                or current_names[
                                    name_index % len(current_names)
                                ]
                            )

                            if feature_running(
                                "monitor_running"
                            ):

                                try:
                                    with client_lock:
                                        thread_info = (
                                            session_clients[0].direct_thread(
                                                thread_id
                                            )
                                        )

                                        current_title = (
                                            getattr(
                                                thread_info,
                                                "thread_title",
                                                None
                                            ) or ""
                                        )

                                        if (
                                            current_title
                                            != chosen_name
                                        ):

                                            session_clients[0].direct_thread_update_title(
                                                thread_id,
                                                chosen_name
                                            )

                                            name_updates += 1

                                            log(
                                                f"Group {group_index} | "
                                                f"Name changed to "
                                                f"'{chosen_name}'. "
                                                f"Total updates: "
                                                f"{name_updates}"
                                            )

                                        else:
                                            log(
                                                f"Group {group_index} | "
                                                f"Name already matches "
                                                f"'{chosen_name}'."
                                            )

                                    with state_lock:
                                        state["current_name"] = (
                                            chosen_name
                                        )

                                except Exception as exc:
                                    log(
                                        f"Name change failed | "
                                        f"Group {thread_id}: {exc}"
                                    )

                            if feature_running(
                                "monitor_running"
                            ):

                                with state_lock:
                                    current_name_config = dict(
                                        state["name_changer"]
                                    )

                                dmin = int(
                                    current_name_config.get(
                                        "min_delay",
                                        name_min
                                    )
                                )

                                dmax = int(
                                    current_name_config.get(
                                        "max_delay",
                                        name_max
                                    )
                                )

                                delay = random.randint(
                                    dmin,
                                    dmax
                                )

                                log(
                                    f"Name-change delay: {delay}s "
                                    f"(range {dmin}-{dmax}s)."
                                )

                                wait_for_feature(
                                    "monitor_running",
                                    delay
                                )

                if feature_running("monitor_running") and names:
                    name_index = (
                        name_index + 1
                    ) % len(names)

            except Exception as exc:
                log(
                    f"Sequence cycle error: {exc}"
                )

                time.sleep(1)

    except Exception as exc:
        log(
            f"Orchestrator worker error: {exc}"
        )

    finally:
        log(
            f"Group sequence worker finished. "
            f"Messages sent: {sent}; "
            f"name updates: {name_updates}."
        )

        with orchestrator_lock:
            orchestrator_thread = None

            with state_lock:
                still_active = (
                    state["sender_running"]
                    or state["monitor_running"]
                )

            if still_active:
                orchestrator_thread = threading.Thread(
                    target=orchestrator_worker,
                    daemon=True,
                    name="group-locker-orchestrator"
                )

                orchestrator_thread.start()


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

    accounts = state["accounts"]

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

    log("Logged out. Saved sessions retained.")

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

    with state_lock:
        if state["sender_running"]:
            return jsonify({
                "ok": False,
                "error": "Sender is already running."
            }), 409

        state["planner"] = {
            "messages": messages,
            "message_type": mode,
            "min_delay": min_delay,
            "max_delay": max_delay
        }

        state["sender_running"] = True

    ensure_orchestrator()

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
            or parse_list(state["locked_name"])
        )

    if not groups or not names:
        return jsonify({
            "ok": False,
            "error": (
                "Save group IDs and at least one "
                "comma-separated group name first."
            )
        }), 400

    with state_lock:
        if state["monitor_running"]:
            return jsonify({
                "ok": False,
                "error": "Monitor already running."
            }), 409

        state["monitor_running"] = True

    ensure_orchestrator()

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

    log("Monitor stop requested.")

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
