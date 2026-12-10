
import os
import json
import time
import uuid
import random
import logging
import threading

from pathlib import Path
from datetime import datetime

from flask import Flask, request, jsonify, render_template


# ============================================================
# GROUP LOCKER
# Flask + instagrapi
# ============================================================

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024

DATA_FILE = Path(os.environ.get("CONFIG_FILE", "config.json"))

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("group-locker")


# ============================================================
# LOCKS AND GLOBAL STATE
# ============================================================

config_lock = threading.RLock()
clients_lock = threading.RLock()
worker_lock = threading.RLock()
instagram_lock = threading.RLock()

clients = {}
monitor_thread = None
monitor_stop = threading.Event()
sender_stop = threading.Event()

state = {
    "running": False,
    "sending": False,
    "active_session": None,
    "active_group": None,
    "current_name": "—",
    "account": "Not connected",
    "logs": []
}

config = {
    "sessions": [],
    "groups": []
}


# ============================================================
# LOGGING
# ============================================================

def add_log(message, level="INFO"):
    entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "level": level,
        "message": str(message)[:300]
    }

    with config_lock:
        state["logs"].append(entry)
        state["logs"] = state["logs"][-150:]

    log_method = getattr(logger, level.lower(), logger.info)
    log_method(entry["message"])


def safe_error(exc, secret=None):
    message = f"{type(exc).__name__}: {exc}"

    if secret:
        message = message.replace(secret, "[REDACTED]")

    return message[:250]


def api_error(message, status=400):
    return jsonify(ok=False, error=message), status


# ============================================================
# CONFIGURATION STORAGE
# ============================================================

def default_config():
    return {
        "sessions": [],
        "groups": []
    }


def normalize_config(data):
    """
    Supports both the old single-group config and the
    newer multi-session/multi-group config.
    """

    result = default_config()

    if not isinstance(data, dict):
        return result

    # New format
    if isinstance(data.get("sessions"), list):
        result["sessions"] = data["sessions"]

    if isinstance(data.get("groups"), list):
        result["groups"] = data["groups"]

    # Old single-group format migration
    if not result["groups"] and data.get("thread_id"):
        result["groups"].append({
            "id": str(uuid.uuid4()),
            "name": "Default Group",
            "session_id": "",
            "thread_id": str(data.get("thread_id", "")),
            "locked_name": str(
                data.get("locked_name", "GROUP LOCKED")
            ),
            "min_interval": int(data.get("interval", 15)),
            "max_interval": int(data.get("interval", 15)),
            "messages": [],
            "message_type": "sequential",
            "min_delay": 5,
            "max_delay": 10
        })

    # Sanitize and normalize sessions
    clean_sessions = []

    for item in result["sessions"]:
        if not isinstance(item, dict):
            continue

        session_id = str(item.get("id") or uuid.uuid4())
        session_name = str(
            item.get("name") or "Instagram Account"
        )[:80]
        session_token = str(
            item.get("sessionid") or item.get("session_id") or ""
        ).strip()

        if not session_token:
            continue

        clean_sessions.append({
            "id": session_id,
            "name": session_name,
            "sessionid": session_token
        })

    result["sessions"] = clean_sessions

    # Sanitize groups
    clean_groups = []

    for item in result["groups"]:
        if not isinstance(item, dict):
            continue

        thread_id = str(item.get("thread_id", "")).strip()

        if thread_id and not thread_id.isdigit():
            continue

        try:
            minimum = int(item.get("min_interval", 15))
            maximum = int(item.get("max_interval", minimum))
            minimum = max(1, min(300, minimum))
            maximum = max(minimum, min(300, maximum))
        except (ValueError, TypeError):
            minimum, maximum = 15, 15

        try:
            min_delay = int(item.get("min_delay", 5))
            max_delay = int(item.get("max_delay", 10))
            min_delay = max(1, min(3600, min_delay))
            max_delay = max(min_delay, min(3600, max_delay))
        except (ValueError, TypeError):
            min_delay, max_delay = 5, 10

        messages = item.get("messages", [])

        if not isinstance(messages, list):
            messages = []

        clean_groups.append({
            "id": str(item.get("id") or uuid.uuid4()),
            "name": str(item.get("name") or "Group")[:80],
            "session_id": str(item.get("session_id") or ""),
            "thread_id": thread_id,
            "locked_name": str(
                item.get("locked_name") or "GROUP LOCKED"
            )[:80],
            "min_interval": minimum,
            "max_interval": maximum,
            "messages": [
                str(message)[:1000]
                for message in messages[:100]
                if str(message).strip()
            ],
            "message_type": (
                "random"
                if item.get("message_type") == "random"
                else "sequential"
            ),
            "min_delay": min_delay,
            "max_delay": max_delay
        })

    result["groups"] = clean_groups

    return result


def save_config():
    with config_lock:
        snapshot = json.loads(json.dumps(config))

    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)

    temp_file = DATA_FILE.with_name(
        DATA_FILE.name + ".tmp"
    )

    temp_file.write_text(
        json.dumps(snapshot, indent=2),
        encoding="utf-8"
    )

    try:
        os.chmod(temp_file, 0o600)
    except OSError:
        pass

    temp_file.replace(DATA_FILE)


def load_config():
    global config

    if not DATA_FILE.exists():
        return

    try:
        raw = json.loads(
            DATA_FILE.read_text(encoding="utf-8")
        )

        config = normalize_config(raw)

        add_log("Saved configuration loaded.", "SUCCESS")

        # Persist migration only after successful parsing.
        save_config()

    except Exception as exc:
        add_log(
            "Could not load configuration: " + safe_error(exc),
            "ERROR"
        )


def get_session_record(session_id):
    with config_lock:
        for item in config["sessions"]:
            if item["id"] == str(session_id):
                return dict(item)

    return None


def get_group_record(group_id):
    with config_lock:
        for item in config["groups"]:
            if item["id"] == str(group_id):
                return dict(item)

    return None


# ============================================================
# INSTAGRAM CLIENT MANAGEMENT
# ============================================================

def authenticate_session(session_record):
    """
    Recreates an Instagram client from the saved session ID.
    The session ID is never returned through an API response.
    """

    from instagrapi import Client

    session_id = session_record["id"]
    session_token = session_record["sessionid"]

    with clients_lock:
        existing = clients.get(session_id)

    if existing is not None:
        return existing

    candidate = Client()

    try:
        authenticated = candidate.login_by_sessionid(
            session_token
        )

        if not authenticated:
            raise RuntimeError(
                "Instagram did not accept this session."
            )

        username = getattr(candidate, "username", None)

        if not username:
            raise RuntimeError(
                "Instagram did not return an account username."
            )

        with clients_lock:
            # Another request may have authenticated at the same time.
            existing = clients.get(session_id)

            if existing is not None:
                return existing

            clients[session_id] = candidate

        add_log(
            f"Connected Instagram account @{username}.",
            "SUCCESS"
        )

        return candidate

    except Exception:
        # Do not call candidate.logout() here.
        raise


def get_client(session_id):
    session_record = get_session_record(session_id)

    if not session_record:
        raise ValueError("Saved session was not found.")

    return authenticate_session(session_record)


def public_sessions():
    with config_lock:
        records = list(config["sessions"])

    with clients_lock:
        connected_ids = set(clients.keys())

    return [
        {
            "id": item["id"],
            "name": item["name"],
            "connected": item["id"] in connected_ids
        }
        for item in records
    ]


# ============================================================
# SESSION API
# ============================================================

@app.get("/api/sessions")
def list_sessions():
    return jsonify(
        ok=True,
        sessions=public_sessions()
    )


@app.post("/api/sessions")
def add_session():
    body = request.get_json(silent=True) or {}

    name = str(
        body.get("name") or body.get("session_name") or ""
    ).strip()

    session_token = str(
        body.get("sessionid")
        or body.get("session_id")
        or ""
    ).strip()

    if not session_token:
        return api_error("Enter an Instagram session ID.")

    if len(session_token) > 8192:
        return api_error("Session ID is too long.")

    if not name:
        name = "Instagram Account"

    if len(name) > 80:
        return api_error("Session name is too long.")

    session_id = str(uuid.uuid4())

    record = {
        "id": session_id,
        "name": name,
        "sessionid": session_token
    }

    # Authenticate before saving the new account.
    try:
        from instagrapi import Client

        candidate = Client()

        authenticated = candidate.login_by_sessionid(
            session_token
        )

        if not authenticated:
            raise RuntimeError(
                "Instagram rejected this session."
            )

        username = getattr(candidate, "username", None)

        if not username:
            raise RuntimeError(
                "Instagram did not return an account username."
            )

        record["name"] = name or username

        with config_lock:
            config["sessions"].append(record)

        with clients_lock:
            clients[session_id] = candidate

        save_config()

        add_log(
            f"Added Instagram account @{username}.",
            "SUCCESS"
        )

        return jsonify(
            ok=True,
            session={
                "id": session_id,
                "name": record["name"],
                "connected": True
            },
            sessions=public_sessions()
        )

    except Exception as exc:
        return api_error(
            "Instagram login failed: " +
            safe_error(exc, session_token)
        )


@app.delete("/api/sessions/<session_id>")
def delete_session(session_id):
    if state.get("active_session") == session_id:
        return api_error(
            "Stop the active operation before removing this account.",
            409
        )

    with config_lock:
        original_count = len(config["sessions"])

        config["sessions"] = [
            item for item in config["sessions"]
            if item["id"] != session_id
        ]

        if len(config["sessions"]) == original_count:
            return api_error("Session was not found.", 404)

        # Detach groups from the removed account.
        for group in config["groups"]:
            if group.get("session_id") == session_id:
                group["session_id"] = ""

    with clients_lock:
        # Local disconnect only. Do not call Instagram logout.
        clients.pop(session_id, None)

    save_config()

    add_log("Saved session removed.", "SUCCESS")

    return jsonify(
        ok=True,
        sessions=public_sessions()
    )


# Compatibility login endpoint for the original dashboard.
@app.post("/api/login")
def legacy_login():
    body = request.get_json(silent=True) or {}

    session_token = str(
        body.get("sessionid")
        or body.get("session_id")
        or ""
    ).strip()

    if not session_token:
        return api_error("Enter an Instagram session ID.")

    # Reuse an existing saved session if its token matches.
    with config_lock:
        existing = next(
            (
                item for item in config["sessions"]
                if item["sessionid"] == session_token
            ),
            None
        )

    if existing:
        try:
            client = get_client(existing["id"])
            username = getattr(client, "username", "Connected")

            return jsonify(
                ok=True,
                account=username,
                session_id=existing["id"]
            )
        except Exception as exc:
            return api_error(
                "Instagram login failed: " +
                safe_error(exc, session_token)
            )

    # Otherwise create a saved session.
    name = str(body.get("name") or "Instagram Account")

    response, status = add_session_internal(
        name,
        session_token
    )

    if status != 200:
        return api_error(response, status)

    return jsonify(
        ok=True,
        account=response["name"],
        session_id=response["id"]
    )


def add_session_internal(name, session_token):
    from instagrapi import Client

    candidate = Client()

    authenticated = candidate.login_by_sessionid(
        session_token
    )

    if not authenticated:
        raise RuntimeError("Instagram rejected this session.")

    username = getattr(candidate, "username", None)

    if not username:
        raise RuntimeError("Instagram username was not returned.")

    session_id = str(uuid.uuid4())

    record = {
        "id": session_id,
        "name": str(name or username)[:80],
        "sessionid": session_token
    }

    with config_lock:
        config["sessions"].append(record)

    with clients_lock:
        clients[session_id] = candidate

    save_config()

    add_log(
        f"Instagram connected as @{username}.",
        "SUCCESS"
    )

    return {
        "id": session_id,
        "name": record["name"]
    }, 200


@app.post("/api/logout")
def logout():
    """
    Local disconnect only.

    Do not call Client.logout(), because that sends a logout
    request to Instagram and can invalidate the active session.
    """

    body = request.get_json(silent=True) or {}
    session_id = str(body.get("session_id") or "").strip()

    if session_id and state.get("active_session") == session_id:
        return api_error(
            "Stop the active operation before disconnecting.",
            409
        )

    with clients_lock:
        if session_id:
            clients.pop(session_id, None)
        else:
            clients.clear()

    with config_lock:
        state["account"] = "Not connected"

    add_log("Local Instagram connection cleared.", "SUCCESS")

    return jsonify(ok=True)


# ============================================================
# GROUP API
# ============================================================

@app.get("/api/groups")
def list_groups():
    with config_lock:
        groups = json.loads(json.dumps(config["groups"]))

    return jsonify(ok=True, groups=groups)


@app.post("/api/groups")
def add_group():
    body = request.get_json(silent=True) or {}

    name = str(body.get("name") or "New Group").strip()
    thread_id = str(body.get("thread_id") or "").strip()
    session_id = str(body.get("session_id") or "").strip()
    locked_name = str(
        body.get("locked_name") or "GROUP LOCKED"
    ).strip()

    if not thread_id.isdigit():
        return api_error("Enter a valid numeric Group Thread ID.")

    if not get_session_record(session_id):
        return api_error("Select a saved Instagram session.")

    if not name or len(name) > 80:
        return api_error("Group label must be 1-80 characters.")

    if not locked_name or len(locked_name) > 80:
        return api_error("Locked name must be 1-80 characters.")

    try:
        minimum = int(body.get("min_interval", 15))
        maximum = int(body.get("max_interval", minimum))
        minimum = max(1, min(300, minimum))
        maximum = max(minimum, min(300, maximum))
    except (TypeError, ValueError):
        return api_error("Invalid name-change interval.")

    group = {
        "id": str(uuid.uuid4()),
        "name": name,
        "session_id": session_id,
        "thread_id": thread_id,
        "locked_name": locked_name,
        "min_interval": minimum,
        "max_interval": maximum,
        "messages": [],
        "message_type": "sequential",
        "min_delay": 5,
        "max_delay": 10
    }

    with config_lock:
        config["groups"].append(group)

    save_config()

    add_log(f"Group added: {name}", "SUCCESS")

    return jsonify(ok=True, group=group)


@app.put("/api/groups/<group_id>")
def update_group(group_id):
    body = request.get_json(silent=True) or {}

    with config_lock:
        group = next(
            (
                item for item in config["groups"]
                if item["id"] == group_id
            ),
            None
        )

        if group is None:
            return api_error("Group was not found.", 404)

        if state.get("active_group") == group_id and (
            "thread_id" in body
            or "session_id" in body
        ):
            return api_error(
                "Stop the active monitor before changing its account or thread.",
                409
            )

        if "name" in body:
            name = str(body["name"]).strip()

            if not name or len(name) > 80:
                return api_error("Invalid group label.")

            group["name"] = name

        if "thread_id" in body:
            thread_id = str(body["thread_id"]).strip()

            if not thread_id.isdigit():
                return api_error("Invalid Group Thread ID.")

            group["thread_id"] = thread_id

        if "session_id" in body:
            session_id = str(body["session_id"])

            if not get_session_record(session_id):
                return api_error("Saved session was not found.")

            group["session_id"] = session_id

        if "locked_name" in body:
            locked_name = str(body["locked_name"]).strip()

            if not locked_name or len(locked_name) > 80:
                return api_error("Invalid locked group name.")

            group["locked_name"] = locked_name

        if "min_interval" in body or "max_interval" in body:
            try:
                minimum = int(
                    body.get("min_interval", group["min_interval"])
                )
                maximum = int(
                    body.get("max_interval", group["max_interval"])
                )

                if not 1 <= minimum <= maximum <= 300:
                    raise ValueError

                group["min_interval"] = minimum
                group["max_interval"] = maximum

            except (TypeError, ValueError):
                return api_error(
                    "Intervals must be between 1 and 300 seconds."
                )

        if "messages" in body:
            messages = body["messages"]

            if not isinstance(messages, list):
                return api_error("Messages must be a list.")

            group["messages"] = [
                str(message).strip()[:1000]
                for message in messages[:100]
                if str(message).strip()
            ]

        if "message_type" in body:
            group["message_type"] = (
                "random"
                if body["message_type"] == "random"
                else "sequential"
            )

        if "min_delay" in body or "max_delay" in body:
            try:
                minimum = int(
                    body.get("min_delay", group["min_delay"])
                )
                maximum = int(
                    body.get("max_delay", group["max_delay"])
                )

                if not 1 <= minimum <= maximum <= 3600:
                    raise ValueError

                group["min_delay"] = minimum
                group["max_delay"] = maximum

            except (TypeError, ValueError):
                return api_error(
                    "Message delays must be between 1 and 3600 seconds."
                )

        updated = dict(group)

    save_config()

    add_log(f"Group settings saved: {updated['name']}", "SUCCESS")

    return jsonify(ok=True, group=updated)


@app.delete("/api/groups/<group_id>")
def delete_group(group_id):
    if state.get("active_group") == group_id:
        return api_error(
            "Stop the active operation before deleting this group.",
            409
        )

    with config_lock:
        old_count = len(config["groups"])

        config["groups"] = [
            item for item in config["groups"]
            if item["id"] != group_id
        ]

        if len(config["groups"]) == old_count:
            return api_error("Group was not found.", 404)

    save_config()

    add_log("Group removed.", "SUCCESS")

    return jsonify(ok=True)


# ============================================================
# GROUP NAME MONITOR
# ============================================================

def monitor_worker(group_id):
    global monitor_thread

    add_log("Group name monitor started.", "SUCCESS")

    try:
        while not monitor_stop.is_set():
            group = get_group_record(group_id)

            if not group:
                add_log("Group no longer exists.", "WARN")
                break

            session_id = group["session_id"]
            thread_id = group["thread_id"]
            target_name = group["locked_name"]

            if not thread_id.isdigit():
                add_log("Invalid group Thread ID.", "ERROR")
                break

            try:
                active_client = get_client(session_id)

                with instagram_lock:
                    thread = active_client.direct_thread(
                        int(thread_id),
                        amount=1
                    )

                    current_name = (
                        getattr(thread, "thread_title", "") or ""
                    )

                    with config_lock:
                        state["current_name"] = (
                            current_name or "(untitled)"
                        )

                    if current_name != target_name:
                        add_log(
                            f"Group name differs for {group['name']}.",
                            "WARN"
                        )

                        if monitor_stop.is_set():
                            break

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

                        with config_lock:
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
                                "Instagram did not confirm the name update.",
                                "WARN"
                            )
                    else:
                        add_log(
                            f"Group name is correct: {current_name}"
                        )

            except Exception as exc:
                error = safe_error(exc)

                add_log(
                    "Group monitor error: " + error,
                    "ERROR"
                )

                low = error.lower()

                if any(word in low for word in (
                    "467",
                    "challenge",
                    "checkpoint",
                    "login_required",
                    "user_has_logged_out",
                    "429",
                    "rate limit",
                    "feedback_required"
                )):
                    add_log(
                        "Monitor stopped because Instagram rejected or limited the request.",
                        "WARN"
                    )
                    break

            minimum = group["min_interval"]
            maximum = group["max_interval"]

            delay = random.randint(minimum, maximum)

            if monitor_stop.wait(delay):
                break

    finally:
        with config_lock:
            state["running"] = False
            state["active_group"] = None
            state["active_session"] = None

        add_log("Group name monitor stopped.", "WARN")


@app.post("/api/groups/<group_id>/monitor/start")
def start_group_monitor(group_id):
    global monitor_thread

    group = get_group_record(group_id)

    if not group:
        return api_error("Group was not found.", 404)

    if not get_session_record(group["session_id"]):
        return api_error("The group's Instagram session is missing.")

    if not group["thread_id"].isdigit():
        return api_error("Enter a valid Group Thread ID.")

    with worker_lock:
        if monitor_thread and monitor_thread.is_alive():
            return api_error(
                "A monitor is already running. Stop it first.",
                409
            )

        if state["sending"]:
            return api_error(
                "Stop the current message batch before starting the monitor.",
                409
            )

        monitor_stop.clear()

        with config_lock:
            state["running"] = True
            state["active_group"] = group_id
            state["active_session"] = group["session_id"]

        monitor_thread = threading.Thread(
            target=monitor_worker,
            args=(group_id,),
            daemon=True,
            name="GroupLockerMonitor"
        )

        monitor_thread.start()

    return jsonify(
        ok=True,
        message="Group name monitor started."
    )


@app.post("/api/monitor/stop")
@app.post("/api/stop")
def stop_group_monitor():
    monitor_stop.set()

    add_log("Monitor stop requested.", "WARN")

    return jsonify(
        ok=True,
        message="Monitor stop requested."
    )


# Legacy start route
@app.post("/api/start")
def legacy_start():
    body = request.get_json(silent=True) or {}

    with config_lock:
        groups = list(config["groups"])

    if not groups:
        return api_error("Add a group before starting.")

    group_id = str(body.get("group_id") or groups[0]["id"])

    if body.get("thread_id"):
        update_body = {
            key: body[key]
            for key in (
                "thread_id",
                "locked_name",
                "min_interval",
                "max_interval"
            )
            if key in body
        }

        with app.test_request_context(
            json=update_body,
            method="PUT"
        ):
            result = update_group(group_id)

            if isinstance(result, tuple) and result[1] >= 400:
                return result

    return start_group_monitor(group_id)


# ============================================================
# MANUALLY CONFIRMED MESSAGE BATCH
# ============================================================

def send_group_batch(group_id, body):
    if body.get("confirm") is not True:
        return api_error(
            "Explicit confirmation is required before sending."
        )

    group = get_group_record(group_id)

    if not group:
        return api_error("Group was not found.", 404)

    session_id = str(
        body.get("session_id") or group["session_id"]
    )

    if session_id != group["session_id"]:
        return api_error(
            "Selected account does not match this group's account."
        )

    if not get_session_record(session_id):
        return api_error("Saved Instagram session was not found.")

    messages = body.get("messages", group["messages"])

    if not isinstance(messages, list):
        return api_error("Messages must be a list.")

    messages = [
        str(message).strip()[:1000]
        for message in messages
        if str(message).strip()
    ]

    if not messages:
        return api_error("Add at least one message.")

    if len(messages) > 5:
        return api_error(
            "A manually confirmed batch is limited to five messages."
        )

    if not group["thread_id"].isdigit():
        return api_error("Invalid Group Thread ID.")

    with worker_lock:
        if state["running"] or state["sending"]:
            return api_error(
                "Another operation is running. Stop it before sending.",
                409
            )

        sender_stop.clear()

        with config_lock:
            state["sending"] = True
            state["active_group"] = group_id
            state["active_session"] = session_id

    sent = 0

    try:
        active_client = get_client(session_id)

        for index, message in enumerate(messages):
            if sender_stop.is_set():
                break

            try:
                with instagram_lock:
                    active_client.direct_send(
                        message,
                        thread_ids=[int(group["thread_id"])]
                    )

                sent += 1

                add_log(
                    f"Message {sent}/{len(messages)} sent to {group['name']}.",
                    "SUCCESS"
                )

            except Exception as exc:
                error = safe_error(exc)

                add_log(
                    "Message send failed: " + error,
                    "ERROR"
                )

                break

            if index < len(messages) - 1:
                delay = random.randint(
                    group["min_delay"],
                    group["max_delay"]
                )

                if sender_stop.wait(delay):
                    break

        return jsonify(
            ok=True,
            sent=sent,
            total=len(messages),
            message=f"Sent {sent} of {len(messages)} messages."
        )

    except Exception as exc:
        return api_error(
            "Could not send messages: " + safe_error(exc)
        )

    finally:
        with config_lock:
            state["sending"] = False
            state["active_group"] = None
            state["active_session"] = None


@app.post("/api/groups/<group_id>/send")
def send_group_messages(group_id):
    body = request.get_json(silent=True) or {}
    return send_group_batch(group_id, body)


@app.post("/api/send/stop")
def stop_sender():
    sender_stop.set()

    add_log("Message batch stop requested.", "WARN")

    return jsonify(ok=True)


# Legacy sender endpoint
@app.post("/api/send/start")
def legacy_send_start():
    body = request.get_json(silent=True) or {}

    group_id = str(body.get("group_id") or "")

    if not group_id:
        with config_lock:
            groups = list(config["groups"])

        if not groups:
            return api_error("No groups are configured.")

        group_id = groups[0]["id"]

    return send_group_batch(group_id, body)


# ============================================================
# LEGACY CONFIGURATION AND PLANNER
# ============================================================

@app.post("/api/config")
def legacy_config():
    body = request.get_json(silent=True) or {}

    with config_lock:
        groups = list(config["groups"])

    if not groups:
        return api_error(
            "Create a group first, then save its configuration."
        )

    group_id = str(body.get("group_id") or groups[0]["id"])

    group = get_group_record(group_id)

    if not group:
        return api_error("Group was not found.", 404)

    update_body = {
        key: body[key]
        for key in (
            "thread_id",
            "locked_name",
            "min_interval",
            "max_interval"
        )
        if key in body
    }

    with app.test_request_context(
        json=update_body,
        method="PUT"
    ):
        return update_group(group_id)


@app.post("/api/planner")
def save_planner():
    body = request.get_json(silent=True) or {}

    group_id = str(body.get("group_id") or "")

    if not group_id:
        return api_error("Select a group first.")

    group = get_group_record(group_id)

    if not group:
        return api_error("Group was not found.", 404)

    update_body = {
        key: body[key]
        for key in (
            "messages",
            "message_type",
            "min_delay",
            "max_delay"
        )
        if key in body
    }

    with app.test_request_context(
        json=update_body,
        method="PUT"
    ):
        return update_group(group_id)


# ============================================================
# DASHBOARD STATE
# ============================================================

@app.get("/api/state")
def get_state():
    with config_lock:
        current_state = dict(state)
        current_state["logs"] = list(state["logs"])

    connected_sessions = public_sessions()

    connected = any(
        item["connected"] for item in connected_sessions
    )

    account_name = "Not connected"

    active_session = current_state.get("active_session")

    if active_session:
        record = get_session_record(active_session)

        if record:
            account_name = record["name"]

    elif connected_sessions:
        connected_names = [
            item["name"]
            for item in connected_sessions
            if item["connected"]
        ]

        if connected_names:
            account_name = ", ".join(connected_names)

    with config_lock:
        groups = json.loads(json.dumps(config["groups"]))

    return jsonify(
        ok=True,
        connected=connected,
        account=account_name,
        sessions=connected_sessions,
        groups=groups,
        running=current_state["running"],
        sending=current_state["sending"],
        active_session=current_state["active_session"],
        active_group=current_state["active_group"],
        current_name=current_state["current_name"],
        logs=current_state["logs"]
    )


@app.post("/api/logs/clear")
def clear_logs():
    with config_lock:
        state["logs"] = []

    return jsonify(ok=True)


# ============================================================
# PAGES AND HEALTH
# ============================================================

@app.get("/")
def index():
    return render_template("index.html")


@app.get("/health")
def health():
    return jsonify(
        status="ok",
        application="Group Locker"
    )


@app.errorhandler(404)
def not_found(error):
    return jsonify(
        ok=False,
        error="Requested endpoint not found."
    ), 404


@app.errorhandler(413)
def too_large(error):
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


# ============================================================
# STARTUP
# ============================================================

# This executes when Gunicorn imports app.py as well as when
# the app is started directly.
load_config()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000)),
        debug=False
    )
