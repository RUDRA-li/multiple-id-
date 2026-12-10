
import os
import json
import time
import uuid
import random
import threading
import logging
from datetime import datetime
from flask import Flask, request, jsonify, render_template

from instagrapi import Client

app = Flask(__name__)

CONFIG_FILE = os.getenv("CONFIG_FILE", "config.json")
MAX_BATCH_MESSAGES = 5

# --------------------------------------------------
# APPLICATION STATE
# --------------------------------------------------

state_lock = threading.RLock()
clients_lock = threading.RLock()

clients = {}
logs = []

state = {
    "monitor_running": False,
    "sender_running": False,
    "active_session": None,
    "active_group": None,
    "account": None,
    "current_name": None
}

monitor_thread = None
monitor_stop = threading.Event()
sender_stop = threading.Event()


# --------------------------------------------------
# LOGGING
# --------------------------------------------------

def add_log(message, level="INFO"):
    entry = {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "level": level,
        "message": str(message)
    }

    with state_lock:
        logs.append(entry)

        if len(logs) > 300:
            del logs[:-300]

    print(f"[{entry['time']}] [{level}] {message}")


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

def default_config():
    return {
        "sessions": [],
        "groups": []
    }


def load_config():
    if not os.path.exists(CONFIG_FILE):
        return default_config()

    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)

        if not isinstance(data, dict):
            return default_config()

        data.setdefault("sessions", [])
        data.setdefault("groups", [])

        return data

    except Exception as error:
        add_log(f"Config loading error: {error}", "ERROR")
        return default_config()


config = load_config()


def save_config():
    directory = os.path.dirname(CONFIG_FILE)

    if directory:
        os.makedirs(directory, exist_ok=True)

    temporary_file = CONFIG_FILE + ".tmp"

    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(config, file, indent=4)

    os.replace(temporary_file, CONFIG_FILE)


def find_session(session_id):
    return next(
        (item for item in config["sessions"]
         if item["id"] == session_id),
        None
    )


def find_group(group_id):
    return next(
        (item for item in config["groups"]
         if item["id"] == group_id),
        None
    )


# --------------------------------------------------
# INSTAGRAM CLIENTS
# --------------------------------------------------

def create_client(session_string):
    client = Client()

    client.login_by_sessionid(session_string)

    return client


def get_client(session_id):
    with clients_lock:
        if session_id in clients:
            return clients[session_id]

    session = find_session(session_id)

    if not session:
        raise ValueError("Session not found.")

    client = create_client(session["session_id"])

    with clients_lock:
        clients[session_id] = client

    return client


def restore_sessions():
    for session in config["sessions"]:
        try:
            client = create_client(session["session_id"])

            with clients_lock:
                clients[session["id"]] = client

            add_log(f"Session restored: {session['name']}")

        except Exception as error:
            add_log(
                f"Could not restore {session['name']}: {error}",
                "WARNING"
            )


# --------------------------------------------------
# SESSION MANAGEMENT
# --------------------------------------------------

@app.route("/api/sessions", methods=["GET"])
def get_sessions():
    result = []

    for session in config["sessions"]:
        result.append({
            "id": session["id"],
            "name": session["name"],
            "connected": session["id"] in clients
        })

    return jsonify({
        "success": True,
        "sessions": result
    })


@app.route("/api/sessions", methods=["POST"])
def add_session():
    data = request.get_json(silent=True) or {}

    name = str(data.get("name", "")).strip()
    session_string = str(data.get("session_id", "")).strip()

    if not session_string:
        return jsonify({
            "success": False,
            "error": "Session ID is required."
        }), 400

    if not name:
        name = f"Account {len(config['sessions']) + 1}"

    try:
        client = create_client(session_string)

        session_id = str(uuid.uuid4())

        session = {
            "id": session_id,
            "name": name,
            "session_id": session_string
        }

        config["sessions"].append(session)

        with clients_lock:
            clients[session_id] = client

        save_config()

        add_log(f"Session connected: {name}")

        return jsonify({
            "success": True,
            "message": "Instagram session connected.",
            "session": {
                "id": session_id,
                "name": name,
                "connected": True
            }
        })

    except Exception as error:
        add_log(f"Session login failed: {error}", "ERROR")

        return jsonify({
            "success": False,
            "error": str(error)
        }), 400


@app.route("/api/sessions/<session_id>", methods=["DELETE"])
def remove_session(session_id):
    session = find_session(session_id)

    if not session:
        return jsonify({
            "success": False,
            "error": "Session not found."
        }), 404

    # Stop operations using this session before removing it.
    active_group = find_group(state["active_group"])

    if active_group and active_group["session_id"] == session_id:
        stop_monitor_internal()
        stop_sender_internal()

    with clients_lock:
        clients.pop(session_id, None)

    config["sessions"] = [
        item for item in config["sessions"]
        if item["id"] != session_id
    ]

    config["groups"] = [
        item for item in config["groups"]
        if item["session_id"] != session_id
    ]

    save_config()

    add_log(f"Session removed: {session['name']}")

    return jsonify({
        "success": True,
        "message": "Session and its group configurations removed."
    })


# --------------------------------------------------
# GROUP MANAGEMENT
# --------------------------------------------------

@app.route("/api/groups", methods=["GET"])
def get_groups():
    result = []

    for group in config["groups"]:
        session = find_session(group["session_id"])

        result.append({
            **group,
            "session_name": session["name"] if session else "Unknown"
        })

    return jsonify({
        "success": True,
        "groups": result
    })


@app.route("/api/groups", methods=["POST"])
def add_group():
    data = request.get_json(silent=True) or {}

    session_id = str(data.get("session_id", "")).strip()
    thread_id = str(data.get("thread_id", "")).strip()
    locked_name = str(data.get("locked_name", "")).strip()

    if not find_session(session_id):
        return jsonify({
            "success": False,
            "error": "Select a valid Instagram session."
        }), 400

    if not thread_id or not thread_id.isdigit():
        return jsonify({
            "success": False,
            "error": "Enter a valid numeric group Thread ID."
        }), 400

    if not locked_name:
        return jsonify({
            "success": False,
            "error": "Enter a group name."
        }), 400

    try:
        min_interval = int(data.get("min_interval", 10))
        max_interval = int(data.get("max_interval", 20))

        if min_interval < 5 or max_interval < min_interval:
            raise ValueError()

    except (ValueError, TypeError):
        return jsonify({
            "success": False,
            "error": "Invalid name-check intervals."
        }), 400

    group = {
        "id": str(uuid.uuid4()),
        "session_id": session_id,
        "thread_id": thread_id,
        "locked_name": locked_name,
        "min_interval": min_interval,
        "max_interval": max_interval,
        "messages": [],
        "message_order": "sequential",
        "min_delay": 5,
        "max_delay": 10
    }

    config["groups"].append(group)
    save_config()

    add_log(f"Group configuration added: {thread_id}")

    return jsonify({
        "success": True,
        "group": group
    })


@app.route("/api/groups/<group_id>", methods=["PUT"])
def update_group(group_id):
    group = find_group(group_id)

    if not group:
        return jsonify({
            "success": False,
            "error": "Group not found."
        }), 404

    data = request.get_json(silent=True) or {}

    if "locked_name" in data:
        name = str(data["locked_name"]).strip()

        if not name:
            return jsonify({
                "success": False,
                "error": "Group name cannot be empty."
            }), 400

        group["locked_name"] = name

    if "messages" in data:
        messages = data["messages"]

        if not isinstance(messages, list):
            return jsonify({
                "success": False,
                "error": "Messages must be a list."
            }), 400

        group["messages"] = [
            str(message).strip()
            for message in messages
            if str(message).strip()
        ]

    if "message_order" in data:
        if data["message_order"] not in ["sequential", "random"]:
            return jsonify({
                "success": False,
                "error": "Invalid message order."
            }), 400

        group["message_order"] = data["message_order"]

    if "min_delay" in data or "max_delay" in data:
        try:
            minimum = int(data.get("min_delay", group["min_delay"]))
            maximum = int(data.get("max_delay", group["max_delay"]))

            if minimum < 1 or maximum < minimum:
                raise ValueError()

            group["min_delay"] = minimum
            group["max_delay"] = maximum

        except (ValueError, TypeError):
            return jsonify({
                "success": False,
                "error": "Invalid message delays."
            }), 400

    save_config()

    return jsonify({
        "success": True,
        "group": group
    })


@app.route("/api/groups/<group_id>", methods=["DELETE"])
def delete_group(group_id):
    global state

    group = find_group(group_id)

    if not group:
        return jsonify({
            "success": False,
            "error": "Group not found."
        }), 404

    if state["active_group"] == group_id:
        stop_monitor_internal()
        stop_sender_internal()

    config["groups"] = [
        item for item in config["groups"]
        if item["id"] != group_id
    ]

    save_config()

    add_log(f"Group removed: {group['thread_id']}")

    return jsonify({
        "success": True,
        "message": "Group removed."
    })


# --------------------------------------------------
# GROUP NAME CHANGER
# --------------------------------------------------

def monitor_worker(group_id):
    global state

    group = find_group(group_id)

    if not group:
        return

    try:
        client = get_client(group["session_id"])

        add_log(
            f"Name monitoring started for group {group['thread_id']}"
        )

        while not monitor_stop.is_set():
            group = find_group(group_id)

            if not group:
                break

            try:
                thread = client.direct_thread(group["thread_id"])

                current_name = getattr(thread, "thread_title", None)

                with state_lock:
                    state["current_name"] = current_name

                if current_name != group["locked_name"]:
                    client.direct_thread_update_title(
                        group["thread_id"],
                        group["locked_name"]
                    )

                    add_log(
                        f"Group name restored: {group['locked_name']}"
                    )

                else:
                    add_log(
                        f"Group name checked: {current_name}"
                    )

            except Exception as error:
                add_log(
                    f"Group name check failed: {error}",
                    "ERROR"
                )

            delay = random.randint(
                group["min_interval"],
                group["max_interval"]
            )

            monitor_stop.wait(delay)

    except Exception as error:
        add_log(f"Monitor error: {error}", "ERROR")

    finally:
        with state_lock:
            state["monitor_running"] = False

        add_log("Name monitoring stopped.")


def stop_monitor_internal():
    monitor_stop.set()

    with state_lock:
        state["monitor_running"] = False


@app.route("/api/groups/<group_id>/monitor/start", methods=["POST"])
def start_group_monitor(group_id):
    global monitor_thread

    group = find_group(group_id)

    if not group:
        return jsonify({
            "success": False,
            "error": "Group not found."
        }), 404

    if state["monitor_running"]:
        return jsonify({
            "success": False,
            "error": "Stop the current monitor before selecting another group."
        }), 409

    try:
        get_client(group["session_id"])
    except Exception as error:
        return jsonify({
            "success": False,
            "error": str(error)
        }), 400

    monitor_stop.clear()

    with state_lock:
        state["active_session"] = group["session_id"]
        state["active_group"] = group_id
        state["monitor_running"] = True

    monitor_thread = threading.Thread(
        target=monitor_worker,
        args=(group_id,),
        daemon=True
    )

    monitor_thread.start()

    add_log(f"Monitoring selected group: {group['thread_id']}")

    return jsonify({
        "success": True,
        "message": "Group-name monitoring started."
    })


@app.route("/api/monitor/stop", methods=["POST"])
def stop_monitor():
    stop_monitor_internal()

    return jsonify({
        "success": True,
        "message": "Monitoring stopped."
    })


# --------------------------------------------------
# MANUALLY CONFIRMED MESSAGE BATCH
# --------------------------------------------------

def stop_sender_internal():
    sender_stop.set()

    with state_lock:
        state["sender_running"] = False


@app.route("/api/groups/<group_id>/send", methods=["POST"])
def send_group_batch(group_id):
    group = find_group(group_id)

    if not group:
        return jsonify({
            "success": False,
            "error": "Group not found."
        }), 404

    if state["sender_running"]:
        return jsonify({
            "success": False,
            "error": "Another message batch is already running."
        }), 409

    data = request.get_json(silent=True) or {}

    if data.get("confirm") is not True:
        return jsonify({
            "success": False,
            "error": "Explicit confirmation is required."
        }), 400

    messages = data.get("messages", group["messages"])

    if not isinstance(messages, list):
        return jsonify({
            "success": False,
            "error": "Messages must be a list."
        }), 400

    messages = [
        str(message).strip()
        for message in messages
        if str(message).strip()
    ]

    if not messages:
        return jsonify({
            "success": False,
            "error": "No messages were provided."
        }), 400

    if len(messages) > MAX_BATCH_MESSAGES:
        return jsonify({
            "success": False,
            "error": f"Maximum {MAX_BATCH_MESSAGES} messages per batch."
        }), 400

    try:
        client = get_client(group["session_id"])
    except Exception as error:
        return jsonify({
            "success": False,
            "error": str(error)
        }), 400

    if group["message_order"] == "random":
        random.shuffle(messages)

    try:
        minimum = int(group["min_delay"])
        maximum = int(group["max_delay"])
    except (ValueError, TypeError):
        return jsonify({
            "success": False,
            "error": "Invalid delay settings."
        }), 400

    sender_stop.clear()

    with state_lock:
        state["sender_running"] = True
        state["active_session"] = group["session_id"]
        state["active_group"] = group_id

    def worker():
        global state

        try:
            add_log(
                f"Confirmed batch started for group {group['thread_id']}"
            )

            for index, message in enumerate(messages):
                if sender_stop.is_set():
                    break

                try:
                    client.direct_send(
                        message,
                        thread_ids=[int(group["thread_id"])]
                    )

                    add_log(
                        f"Message {index + 1}/{len(messages)} sent "
                        f"to group {group['thread_id']}"
                    )

                except Exception as error:
                    add_log(
                        f"Message sending failed: {error}",
                        "ERROR"
                    )
                    break

                if index < len(messages) - 1:
                    delay = random.randint(minimum, maximum)

                    if sender_stop.wait(delay):
                        break

            add_log("Message batch finished.")

        finally:
            with state_lock:
                state["sender_running"] = False

    threading.Thread(
        target=worker,
        daemon=True
    ).start()

    return jsonify({
        "success": True,
        "message": "Confirmed message batch started.",
        "count": len(messages)
    })


@app.route("/api/send/stop", methods=["POST"])
def stop_sender():
    stop_sender_internal()

    return jsonify({
        "success": True,
        "message": "Message sending stopped."
    })


# --------------------------------------------------
# LEGACY ENDPOINT COMPATIBILITY
# --------------------------------------------------

@app.route("/api/login", methods=["POST"])
def legacy_login():
    data = request.get_json(silent=True) or {}

    response = add_session_internal(
        data.get("session_id", ""),
        data.get("name", "Default Account")
    )

    return jsonify(response)


def add_session_internal(session_string, name):
    session_string = str(session_string).strip()

    if not session_string:
        return {
            "success": False,
            "error": "Session ID is required."
        }

    try:
        client = create_client(session_string)

        session_id = str(uuid.uuid4())

        session = {
            "id": session_id,
            "name": str(name).strip() or "Default Account",
            "session_id": session_string
        }

        config["sessions"].append(session)

        with clients_lock:
            clients[session_id] = client

        save_config()

        return {
            "success": True,
            "message": "Instagram session connected.",
            "session": {
                "id": session_id,
                "name": session["name"],
                "connected": True
            }
        }

    except Exception as error:
        return {
            "success": False,
            "error": str(error)
        }


@app.route("/api/logout", methods=["POST"])
def legacy_logout():
    stop_monitor_internal()
    stop_sender_internal()

    with clients_lock:
        clients.clear()

    add_log("All Instagram sessions disconnected.")

    return jsonify({
        "success": True,
        "message": "All sessions disconnected."
    })


@app.route("/api/config", methods=["GET"])
def legacy_get_config():
    return jsonify({
        "sessions": [
            {
                "id": item["id"],
                "name": item["name"]
            }
            for item in config["sessions"]
        ],
        "groups": config["groups"]
    })


@app.route("/api/config", methods=["POST"])
def legacy_save_config():
    data = request.get_json(silent=True) or {}

    # Legacy single-group fields are accepted only when
    # a session is available.
    session_id = data.get("session_id")

    if not session_id and config["sessions"]:
        session_id = config["sessions"][0]["id"]

    if data.get("thread_id") and session_id:
        group_id = data.get("group_id")
        group = find_group(group_id) if group_id else None

        if group:
            group["thread_id"] = str(data["thread_id"])
            group["locked_name"] = str(
                data.get("locked_name", group["locked_name"])
            )
        else:
            config["groups"].append({
                "id": str(uuid.uuid4()),
                "session_id": session_id,
                "thread_id": str(data["thread_id"]),
                "locked_name": str(data.get("locked_name", "")),
                "min_interval": int(data.get("min_interval", 10)),
                "max_interval": int(data.get("max_interval", 20)),
                "messages": [],
                "message_order": "sequential",
                "min_delay": 5,
                "max_delay": 10
            })

    save_config()

    return jsonify({
        "success": True,
        "message": "Configuration saved."
    })


@app.route("/api/planner", methods=["POST"])
def legacy_planner():
    data = request.get_json(silent=True) or {}

    group_id = data.get("group_id")
    group = find_group(group_id) if group_id else None

    if not group:
        return jsonify({
            "success": False,
            "error": "Select a group first."
        }), 400

    return update_group(group_id)


@app.route("/api/start", methods=["POST"])
def legacy_start():
    data = request.get_json(silent=True) or {}
    group_id = data.get("group_id")

    if not group_id and config["groups"]:
        group_id = config["groups"][0]["id"]

    if not group_id:
        return jsonify({
            "success": False,
            "error": "Add a group first."
        }), 400

    return start_group_monitor(group_id)


@app.route("/api/stop", methods=["POST"])
def legacy_stop():
    stop_monitor_internal()

    return jsonify({
        "success": True,
        "message": "Monitoring stopped."
    })


@app.route("/api/send/start", methods=["POST"])
def legacy_send_start():
    data = request.get_json(silent=True) or {}

    group_id = data.get("group_id")

    if not group_id and config["groups"]:
        group_id = config["groups"][0]["id"]

    if not group_id:
        return jsonify({
            "success": False,
            "error": "Select a group first."
        }), 400

    data["confirm"] = data.get("confirm", False)

    return send_group_batch_legacy(group_id, data)


def send_group_batch_legacy(group_id, data):
    group = find_group(group_id)

    if not group:
        return jsonify({
            "success": False,
            "error": "Group not found."
        }), 404

    if data.get("confirm") is not True:
        return jsonify({
            "success": False,
            "error": "Confirm the batch before sending."
        }), 400

    messages = data.get("messages", group["messages"])

    with app.test_request_context(
        json={
            "confirm": True,
            "messages": messages
        }
    ):
        return send_group_batch(group_id)


@app.route("/api/logs/clear", methods=["POST"])
def clear_logs():
    with state_lock:
        logs.clear()

    return jsonify({
        "success": True
    })


@app.route("/api/state", methods=["GET"])
def get_state():
    with state_lock:
        current_state = dict(state)

    return jsonify({
        **current_state,
        "sender_running": state["sender_running"],
        "monitor_running": state["monitor_running"],
        "sessions": [
            {
                "id": item["id"],
                "name": item["name"],
                "connected": item["id"] in clients
            }
            for item in config["sessions"]
        ],
        "groups": [
            {
                "id": item["id"],
                "thread_id": item["thread_id"],
                "locked_name": item["locked_name"],
                "session_id": item["session_id"]
            }
            for item in config["groups"]
        ],
        "logs": list(logs[-100:])
    })


# --------------------------------------------------
# DASHBOARD
# --------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/health")
def health():
    return jsonify({
        "status": "healthy",
        "application": "Group Locker"
    })


# --------------------------------------------------
# STARTUP
# --------------------------------------------------

if __name__ == "__main__":
    restore_sessions()

    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", 5000)),
        debug=False
    )
