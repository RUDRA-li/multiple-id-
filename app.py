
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
    "SECRET_KEY",
    "change-this-secret-key"
)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

DATA_FILE = Path(
    os.environ.get("CONFIG_FILE", "config.json")
)

state_lock = threading.RLock()
clients_lock = threading.RLock()

# Session credentials are intentionally memory-only.
clients = {}
client_operation_locks = {}

# One monitor per logical group/account pair.
monitors = {}
groups = []

# Existing repeat sender.
sender_thread = None
sender_stop = threading.Event()
sender_lock = threading.Lock()
sender_running = False
sender_target = ""

# Guided rotation.
workflow_lock = threading.RLock()
workflow_batch_thread = None
workflow_batch_stop = threading.Event()

workflow_state = {
    "active": False,
    "batch_running": False,
    "steps": [],
    "current_index": 0,
    "last_result": "Not started"
}

logs = []


# =========================================
# LOGGING
# =========================================

def log(message, level="INFO"):
    with state_lock:
        logs.append({
            "time": datetime.now().strftime("%H:%M:%S"),
            "level": level,
            "message": str(message)
        })

        del logs[:-250]


# =========================================
# NORMALIZATION HELPERS
# =========================================

def normalize_accounts(group):
    """
    Supports the new multi-account format and
    the previous single-account configuration.
    """

    accounts = group.get("accounts")

    if isinstance(accounts, list):
        result = [
            str(account).strip()
            for account in accounts
            if str(account).strip()
        ]

        return list(dict.fromkeys(result))

    account = str(group.get("account", "")).strip()

    return [account] if account else []


def normalize_messages(messages):
    if isinstance(messages, str):
        messages = [
            item.strip()
            for item in messages.replace("\r", "").split("\n")
            if item.strip()
        ]

    if not isinstance(messages, list):
        return []

    return [
        str(message).strip()
        for message in messages
        if str(message).strip()
    ]


def normalize_plan(plan, fallback=None):
    """
    Normalize one account's message plan.
    Older group-level settings remain supported.
    """

    plan = plan if isinstance(plan, dict) else {}
    fallback = fallback if isinstance(fallback, dict) else {}

    messages = normalize_messages(
        plan.get(
            "messages",
            fallback.get("messages", [])
        )
    )

    try:
        min_delay = int(
            plan.get(
                "min_delay",
                fallback.get("min_delay", 6)
            )
        )

        max_delay = int(
            plan.get(
                "max_delay",
                fallback.get("max_delay", 7)
            )
        )

    except (TypeError, ValueError):
        min_delay = 6
        max_delay = 7

    min_delay = max(1, min(3600, min_delay))
    max_delay = max(min_delay, min(3600, max_delay))

    return {
        "messages": messages,
        "min_delay": min_delay,
        "max_delay": max_delay
    }


def safe_group(group):
    """
    Return the public group representation.
    Session credentials are never included.
    """

    accounts = normalize_accounts(group)

    plans = group.get("account_plans", {})
    statuses = group.get("account_statuses", {})

    safe_plans = {}

    for account in accounts:
        safe_plans[account] = normalize_plan(
            plans.get(account),
            group
        )

    return {
        "id": group.get("id"),
        "account": accounts[0] if accounts else "",
        "accounts": accounts,

        "thread_id": group.get("thread_id", ""),
        "locked_name": group.get("locked_name", ""),
        "interval": group.get("interval", 15),

        "messages": group.get("messages", []),
        "message_type": group.get(
            "message_type",
            "sequential"
        ),

        "min_delay": group.get("min_delay", 6),
        "max_delay": group.get("max_delay", 7),

        "account_plans": safe_plans,
        "account_statuses": statuses,

        "current_name": group.get("current_name", "—"),
        "monitor_running": group.get(
            "monitor_running",
            False
        ),
        "last_checked": group.get("last_checked", "—")
    }


def find_group(group_id):
    return next(
        (
            group
            for group in groups
            if group.get("id") == group_id
        ),
        None
    )


def get_monitor_key(group_id, account):
    return f"{group_id}:{account}"


def get_account_plan(group, account):
    plans = group.get("account_plans", {})

    return normalize_plan(
        plans.get(account),
        group
    )


# =========================================
# CONFIGURATION STORAGE
# =========================================

def save_config():
    with state_lock:
        payload = {
            "groups": [
                safe_group(group)
                for group in groups
            ]
        }

    try:
        DATA_FILE.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        DATA_FILE.write_text(
            json.dumps(payload, indent=2),
            encoding="utf-8"
        )

    except Exception as exc:
        log(
            f"Could not save settings: {exc}",
            "ERROR"
        )


def load_config():
    global groups

    if not DATA_FILE.exists():
        return

    try:
        payload = json.loads(
            DATA_FILE.read_text(encoding="utf-8")
        )

        loaded = payload.get("groups", [])

        restored = []

        for item in loaded:
            if not isinstance(item, dict):
                continue

            group = dict(item)

            group["id"] = (
                group.get("id")
                or uuid.uuid4().hex[:10]
            )

            accounts = normalize_accounts(group)

            group["accounts"] = accounts
            group["account"] = (
                accounts[0] if accounts else ""
            )

            group.setdefault("account_plans", {})
            group.setdefault("account_statuses", {})

            # Migrate old group-level message settings
            # into account-specific plans.
            for account in accounts:
                if account not in group["account_plans"]:
                    group["account_plans"][account] = (
                        normalize_plan({}, group)
                    )

            group["monitor_running"] = False
            group["account_statuses"] = {}

            restored.append(group)

        with state_lock:
            groups = restored

        log(
            f"Loaded {len(restored)} saved group configuration(s)."
        )

    except Exception as exc:
        log(
            f"Could not load saved settings: {exc}",
            "ERROR"
        )


# =========================================
# ACCOUNT LOOKUP
# =========================================

def get_account_client(account):
    with clients_lock:
        client = clients.get(account)
        operation_lock = client_operation_locks.get(account)

    return client, operation_lock


# =========================================
# GROUP NAME RESTORATION
# =========================================

def restore_group_name(group_id, account):
    """
    Check the group title using the selected account.
    Restore the saved locked name if it has changed.
    """

    with state_lock:
        group = find_group(group_id)
        snapshot = dict(group) if group else None

    if not snapshot:
        raise RuntimeError(
            "Group configuration no longer exists."
        )

    client, operation_lock = get_account_client(account)

    if client is None or operation_lock is None:
        raise RuntimeError(
            f"Account @{account} is disconnected."
        )

    thread_id = snapshot["thread_id"]
    locked_name = snapshot["locked_name"]

    with operation_lock:
        thread_info = client.direct_thread(thread_id)

    current_name = (
        getattr(thread_info, "thread_title", None)
        or "(no group title)"
    )

    with state_lock:
        live = find_group(group_id)

        if live:
            live["current_name"] = current_name
            live["last_checked"] = (
                datetime.now().strftime("%H:%M:%S")
            )

    if current_name != locked_name:

        log(
            f"@{account} / {thread_id}: "
            f"group name changed to '{current_name}'. "
            f"Restoring '{locked_name}'.",
            "WARN"
        )

        with operation_lock:
            client.direct_thread_update_title(
                thread_id,
                locked_name
            )

        with state_lock:
            live = find_group(group_id)

            if live:
                live["current_name"] = locked_name
                live["last_checked"] = (
                    datetime.now().strftime("%H:%M:%S")
                )

        log(
            f"@{account} / {thread_id}: "
            f"group name restored to '{locked_name}'.",
            "SUCCESS"
        )

    else:
        log(
            f"@{account} / {thread_id}: "
            "group name matches the locked name."
        )

    return current_name


# =========================================
# INDEPENDENT GROUP NAME MONITOR
# =========================================

def monitor_worker(group_id, account, stop_event):
    monitor_key = get_monitor_key(group_id, account)

    log(
        f"Monitor started for group {group_id} / @{account}."
    )

    try:
        while not stop_event.is_set():

            with state_lock:
                group = find_group(group_id)
                snapshot = dict(group) if group else None

            if not snapshot:
                break

            client, operation_lock = get_account_client(account)

            if client is None or operation_lock is None:
                log(
                    f"@{account}: disconnected; monitor paused.",
                    "WARN"
                )
                break

            try:
                restore_group_name(group_id, account)

            except Exception as exc:
                log(
                    f"Monitor error for group "
                    f"{snapshot['thread_id']} / @{account}: {exc}",
                    "ERROR"
                )

            stop_event.wait(
                max(
                    5,
                    min(300, int(snapshot.get("interval", 15)))
                )
            )

    finally:
        with state_lock:
            live = find_group(group_id)

            if live:
                statuses = live.setdefault(
                    "account_statuses",
                    {}
                )

                statuses[account] = {
                    **statuses.get(account, {}),
                    "monitor_running": False
                }

                live["monitor_running"] = any(
                    item.get("monitor_running", False)
                    for item in statuses.values()
                )

            monitors.pop(monitor_key, None)

        log(
            f"Monitor stopped for group {group_id} / @{account}."
        )


# =========================================
# EXISTING REPEAT SENDER
# =========================================

def sender_worker(
    group_snapshot,
    account,
    messages,
    mode,
    min_delay,
    max_delay
):
    global sender_running, sender_target

    sent = 0

    thread_id = group_snapshot["thread_id"]

    log(
        f"Repeat sender started for "
        f"@{account} / {thread_id} "
        f"with {len(messages)} message(s)."
    )

    try:
        client, operation_lock = get_account_client(account)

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

            log(
                f"@{account}: starting message cycle #{cycle}."
            )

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
                        f"Send failed for "
                        f"@{account} / {thread_id}: {exc}",
                        "ERROR"
                    )

                    sender_stop.set()
                    break

                if sender_stop.is_set():
                    break

                delay = random.randint(
                    min_delay,
                    max_delay
                )

                log(
                    f"Sender waiting {delay} seconds."
                )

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


# =========================================
# STOP ALL MONITORS
# =========================================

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

            for account in group.get("account_statuses", {}):
                group["account_statuses"][account][
                    "monitor_running"
                ] = False

        monitors.clear()


# =========================================
# GUIDED WORKFLOW STATE
# =========================================

def get_workflow_snapshot():
    with workflow_lock:
        steps = workflow_state["steps"]
        index = workflow_state["current_index"]

        current = (
            dict(steps[index])
            if index < len(steps)
            else None
        )

        return {
            "active": workflow_state["active"],
            "batch_running": workflow_state["batch_running"],
            "total_steps": len(steps),
            "current_step": index + 1 if current else None,
            "completed_steps": index,
            "current": current,
            "last_result": workflow_state["last_result"]
        }


def build_workflow_steps():
    """
    Build steps in this order:

    Group 1 / Account 1
    Group 1 / Account 2
    Group 2 / Account 1
    Group 2 / Account 2
    ...
    """

    with state_lock:
        configured = [
            dict(group)
            for group in groups
        ]

    with clients_lock:
        connected = set(clients)

    steps = []

    for group_number, group in enumerate(
        configured,
        start=1
    ):

        accounts = normalize_accounts(group)

        if not accounts:
            raise ValueError(
                f"Group {group_number} has no assigned accounts."
            )

        for account in accounts:

            if account not in connected:
                raise ValueError(
                    f"Connect @{account} before starting rotation."
                )

            plan = get_account_plan(group, account)

            messages = plan["messages"]

            if not 4 <= len(messages) <= 5:
                raise ValueError(
                    f"Group {group_number}, @{account}: "
                    "configure exactly 4 or 5 messages."
                )

            steps.append({
                "group_id": group["id"],
                "group_number": group_number,
                "group_name": group["locked_name"],
                "thread_id": group["thread_id"],
                "account": account,
                "messages": messages,
                "min_delay": plan["min_delay"],
                "max_delay": plan["max_delay"]
            })

    if not steps:
        raise ValueError(
            "No account/group steps were configured."
        )

    return steps


# =========================================
# GUIDED WORKFLOW BATCH WORKER
# =========================================

def workflow_batch_worker(step):
    account = step["account"]
    thread_id = step["thread_id"]
    messages = list(step["messages"])

    sent = 0
    success = False

    try:
        client, operation_lock = get_account_client(account)

        if client is None or operation_lock is None:
            raise RuntimeError(
                f"Account @{account} is disconnected."
            )

        log(
            f"Approved batch started: "
            f"Group {step['group_number']} / "
            f"@{account} / {len(messages)} messages."
        )

        for index, message in enumerate(
            messages,
            start=1
        ):

            if workflow_batch_stop.is_set():
                raise RuntimeError(
                    "Batch stopped by user."
                )

            with operation_lock:
                client.direct_send(
                    message,
                    thread_ids=[thread_id]
                )

            sent += 1

            log(
                f"@{account}: message "
                f"{index}/{len(messages)} sent to "
                f"group {thread_id}.",
                "SUCCESS"
            )

            # Wait between messages only.
            if index < len(messages):

                delay = random.randint(
                    step["min_delay"],
                    step["max_delay"]
                )

                log(
                    f"@{account}: waiting {delay} seconds."
                )

                if workflow_batch_stop.wait(delay):
                    raise RuntimeError(
                        "Batch stopped by user."
                    )

        if workflow_batch_stop.is_set():
            raise RuntimeError(
                "Batch stopped before name check."
            )

        # Check/restore the name after this account's batch.
        restore_group_name(
            step["group_id"],
            account
        )

        success = True

    except Exception as exc:
        log(
            f"Workflow batch failed for "
            f"@{account} / {thread_id}: {exc}",
            "ERROR"
        )

    finally:
        with workflow_lock:
            workflow_state["batch_running"] = False

            if success:
                workflow_state["current_index"] += 1

                if workflow_state["current_index"] >= len(
                    workflow_state["steps"]
                ):
                    workflow_state["active"] = False

                    workflow_state["last_result"] = (
                        "All configured account/group steps completed."
                    )

                else:
                    workflow_state["last_result"] = (
                        f"Batch completed for @{account}. "
                        "Approve the next batch to continue."
                    )

            else:
                workflow_state["last_result"] = (
                    f"Batch for @{account} did not complete. "
                    "The current step has not advanced."
                )

                if workflow_batch_stop.is_set():
                    workflow_state["active"] = False

        if success:
            log(
                f"Batch completed for @{account}. "
                "Workflow advanced to the next step.",
                "SUCCESS"
            )


def stop_workflow():
    workflow_batch_stop.set()

    with workflow_lock:
        workflow_state["active"] = False
        workflow_state["last_result"] = (
            "Workflow stopped by user."
        )

    thread = workflow_batch_thread

    if (
        thread
        and thread.is_alive()
        and thread is not threading.current_thread()
    ):
        thread.join(timeout=3)


# =========================================
# HOME AND HEALTH
# =========================================

@app.route("/")
def index():
    return render_template("index.html")


@app.get("/health")
def health():
    return jsonify({"ok": True})


# =========================================
# MULTIPLE SESSION LOGIN
# =========================================

@app.post("/api/sessions/login")
def api_sessions_login():

    data = request.get_json(silent=True) or {}

    session_ids = data.get("session_ids", [])

    if isinstance(session_ids, str):
        session_ids = [
            item.strip()
            for item in session_ids.split(",")
            if item.strip()
        ]

    if not isinstance(session_ids, list):
        return jsonify({
            "ok": False,
            "error": "Provide comma-separated session IDs."
        }), 400

    session_ids = [
        str(item).strip()
        for item in session_ids
        if str(item).strip()
    ]

    if not session_ids:
        return jsonify({
            "ok": False,
            "error": "Enter at least one session ID."
        }), 400

    if len(session_ids) > 10:
        return jsonify({
            "ok": False,
            "error": (
                "A maximum of 10 sessions can be connected at once."
            )
        }), 400

    connected = []
    failed = []

    for index, session_id in enumerate(
        session_ids,
        start=1
    ):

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

            log(
                f"Connected Instagram account @{username}."
            )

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

    stop_workflow()
    stop_all_monitors()
    stop_sender()

    with clients_lock:
        count = len(clients)

        clients.clear()
        client_operation_locks.clear()

    log(
        f"Disconnected {count} account(s). "
        "Session credentials cleared from memory."
    )

    return jsonify({"ok": True})


# =========================================
# GROUP CONFIGURATIONS
# =========================================

@app.get("/api/groups")
def api_groups_get():

    with state_lock:
        return jsonify({
            "ok": True,
            "groups": [
                safe_group(group)
                for group in groups
            ]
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

    with clients_lock:
        connected = set(clients)

    validated = []

    with state_lock:
        existing_groups = list(groups)

    for item in incoming:

        if not isinstance(item, dict):
            continue

        accounts = normalize_accounts(item)

        thread_id = str(
            item.get("thread_id", "")
        ).strip()

        locked_name = str(
            item.get("locked_name", "")
        ).strip()

        if not accounts or not thread_id or not locked_name:
            return jsonify({
                "ok": False,
                "error": (
                    "Every group needs at least one account, "
                    "a thread ID, and a locked name."
                )
            }), 400

        for account in accounts:
            if account not in connected:
                return jsonify({
                    "ok": False,
                    "error": (
                        f"Connect @{account} before assigning "
                        "this group."
                    )
                }), 400

        try:
            interval = int(item.get("interval", 15))
            min_delay = int(item.get("min_delay", 6))
            max_delay = int(item.get("max_delay", 7))

        except (TypeError, ValueError):
            return jsonify({
                "ok": False,
                "error": (
                    "Intervals and delay values must be whole numbers."
                )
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

        messages = normalize_messages(
            item.get("messages", [])
        )

        mode = item.get(
            "message_type",
            "sequential"
        )

        if mode not in ("sequential", "random"):
            mode = "sequential"

        old = next(
            (
                group
                for group in existing_groups
                if group.get("id") == item.get("id")
            ),
            None
        )

        old_plans = (
            old.get("account_plans", {})
            if old
            else {}
        )

        incoming_plans = item.get(
            "account_plans",
            {}
        )

        if not isinstance(incoming_plans, dict):
            incoming_plans = {}

        account_plans = {}

        fallback_plan = {
            "messages": messages,
            "min_delay": min_delay,
            "max_delay": max_delay
        }

        for account in accounts:
            account_plans[account] = normalize_plan(
                incoming_plans.get(
                    account,
                    old_plans.get(account, fallback_plan)
                ),
                fallback_plan
            )

        old_statuses = (
            old.get("account_statuses", {})
            if old
            else {}
        )

        account_statuses = {}

        for account in accounts:
            account_statuses[account] = (
                old_statuses.get(account, {
                    "monitor_running": False
                })
            )

        validated.append({
            "id": (
                (old or {}).get("id")
                or str(
                    item.get("id")
                    or uuid.uuid4().hex[:10]
                )
            ),

            "account": accounts[0],
            "accounts": accounts,

            "thread_id": thread_id,
            "locked_name": locked_name,
            "interval": interval,

            "messages": messages,
            "message_type": mode,

            "min_delay": min_delay,
            "max_delay": max_delay,

            "account_plans": account_plans,
            "account_statuses": account_statuses,

            "current_name": (
                (old or {}).get("current_name", "—")
            ),

            "monitor_running": any(
                status_item.get("monitor_running", False)
                for status_item in account_statuses.values()
            ),

            "last_checked": (
                (old or {}).get("last_checked", "—")
            )
        })

    # Stop monitors before replacing saved configurations.
    stop_all_monitors()

    with state_lock:
        groups = validated

    save_config()

    log(
        f"Saved {len(validated)} logical group configuration(s)."
    )

    return jsonify({
        "ok": True,
        "groups": [
            safe_group(group)
            for group in groups
        ]
    })


# =========================================
# EXISTING REPEAT SENDER
# =========================================

@app.post("/api/send/start")
def api_send_start():

    global sender_thread
    global sender_running
    global sender_target

    data = request.get_json(silent=True) or {}

    group_id = str(
        data.get("group_id", "")
    ).strip()

    requested_account = str(
        data.get("account", "")
    ).strip()

    with state_lock:
        group = find_group(group_id)
        snapshot = dict(group) if group else None

    if not snapshot:
        return jsonify({
            "ok": False,
            "error": "Select and save one group first."
        }), 400

    accounts = normalize_accounts(snapshot)

    account = requested_account or (
        accounts[0] if accounts else ""
    )

    if account not in accounts:
        return jsonify({
            "ok": False,
            "error": "The selected account is not assigned to this group."
        }), 400

    plan = get_account_plan(snapshot, account)
    messages = plan["messages"]

    if not messages:
        return jsonify({
            "ok": False,
            "error": (
                "Save messages in the selected group's planner first."
            )
        }), 400

    client, operation_lock = get_account_client(account)

    if client is None or operation_lock is None:
        return jsonify({
            "ok": False,
            "error": (
                "Connect the account assigned to this group first."
            )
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
                account,
                list(messages),
                snapshot.get("message_type", "sequential"),
                plan["min_delay"],
                plan["max_delay"]
            ),
            daemon=True
        )

        sender_thread.start()

    log(
        f"Repeat sender activated for "
        f"@{account} / group {snapshot['thread_id']}."
    )

    return jsonify({
        "ok": True,
        "count": len(messages),
        "account": account
    })


@app.post("/api/send/stop")
def api_send_stop():

    stop_sender()

    log("Sender stop requested.")

    return jsonify({"ok": True})


# =========================================
# GUIDED WORKFLOW API
# =========================================

@app.post("/api/workflow/start")
def api_workflow_start():

    try:
        steps = build_workflow_steps()

    except ValueError as exc:
        return jsonify({
            "ok": False,
            "error": str(exc)
        }), 400

    with workflow_lock:

        if workflow_state["batch_running"]:
            return jsonify({
                "ok": False,
                "error": "A workflow batch is currently running."
            }), 409

        workflow_batch_stop.clear()

        workflow_state["active"] = True
        workflow_state["batch_running"] = False
        workflow_state["steps"] = steps
        workflow_state["current_index"] = 0

        workflow_state["last_result"] = (
            "Workflow ready. Approve the first batch to begin."
        )

    log(
        f"Guided rotation prepared with {len(steps)} "
        "account/group steps."
    )

    return jsonify({
        "ok": True,
        "workflow": get_workflow_snapshot()
    })


@app.get("/api/workflow/state")
def api_workflow_state():

    return jsonify({
        "ok": True,
        "workflow": get_workflow_snapshot()
    })


@app.post("/api/workflow/approve")
def api_workflow_approve():

    global workflow_batch_thread

    with workflow_lock:

        if not workflow_state["active"]:
            return jsonify({
                "ok": False,
                "error": "Prepare the workflow first."
            }), 400

        if workflow_state["batch_running"]:
            return jsonify({
                "ok": False,
                "error": "A batch is already running."
            }), 409

        index = workflow_state["current_index"]
        steps = workflow_state["steps"]

        if index >= len(steps):
            workflow_state["active"] = False

            return jsonify({
                "ok": False,
                "error": "All workflow steps are complete."
            }), 400

        step = dict(steps[index])

        # Recheck that the account is still connected.
        client, operation_lock = get_account_client(
            step["account"]
        )

        if client is None or operation_lock is None:
            return jsonify({
                "ok": False,
                "error": (
                    f"Account @{step['account']} is disconnected."
                )
            }), 400

        workflow_state["batch_running"] = True

        workflow_state["last_result"] = (
            f"Approved batch running for @{step['account']}."
        )

        workflow_batch_stop.clear()

        workflow_batch_thread = threading.Thread(
            target=workflow_batch_worker,
            args=(step,),
            daemon=True
        )

        workflow_batch_thread.start()

    log(
        f"Manual approval received for "
        f"Group {step['group_number']} / @{step['account']}."
    )

    return jsonify({
        "ok": True,
        "message": "Approved batch started.",
        "account": step["account"],
        "group_number": step["group_number"]
    })


@app.post("/api/workflow/stop")
def api_workflow_stop():

    stop_workflow()

    log(
        "Guided workflow stop requested.",
        "WARN"
    )

    return jsonify({"ok": True})


# =========================================
# START ALL INDEPENDENT GROUP MONITORS
# =========================================

@app.post("/api/monitor/start")
def api_monitor_start():

    with state_lock:
        configured = [
            dict(group)
            for group in groups
        ]

    if not configured:
        return jsonify({
            "ok": False,
            "error": (
                "Add and save at least one group "
                "configuration first."
            )
        }), 400

    with clients_lock:
        connected = set(clients)

    missing = sorted({
        account
        for group in configured
        for account in normalize_accounts(group)
        if account not in connected
    })

    if missing:
        return jsonify({
            "ok": False,
            "error": (
                "Reconnect these accounts: "
                + ", ".join(missing)
            )
        }), 400

    started = 0

    for group in configured:

        group_id = group["id"]

        for account in normalize_accounts(group):

            monitor_key = get_monitor_key(
                group_id,
                account
            )

            with state_lock:
                if monitor_key in monitors:
                    continue

                stop_event = threading.Event()

                thread = threading.Thread(
                    target=monitor_worker,
                    args=(
                        group_id,
                        account,
                        stop_event
                    ),
                    daemon=True
                )

                monitors[monitor_key] = {
                    "thread": thread,
                    "stop": stop_event
                }

                live = find_group(group_id)

                if live:
                    statuses = live.setdefault(
                        "account_statuses",
                        {}
                    )

                    statuses[account] = {
                        **statuses.get(account, {}),
                        "monitor_running": True
                    }

                    live["monitor_running"] = True

            thread.start()
            started += 1

    log(
        f"Started {started} independent "
        "group/account monitor(s)."
    )

    return jsonify({
        "ok": True,
        "started": started
    })


@app.post("/api/monitor/stop")
def api_monitor_stop():

    stop_all_monitors()

    log("All group monitors stopped.")

    return jsonify({"ok": True})


# =========================================
# LIVE STATE
# =========================================

@app.get("/api/state")
def api_state():

    with clients_lock:
        accounts = sorted(clients.keys())

    with state_lock:
        group_data = [
            safe_group(group)
            for group in groups
        ]

        log_data = list(logs)

        monitor_running = bool(monitors)

        current_sender_running = sender_running
        current_sender_target = sender_target

    return jsonify({
        "ok": True,
        "accounts": accounts,
        "groups": group_data,

        "monitor_running": monitor_running,

        "sender_running": current_sender_running,
        "sender_target": current_sender_target,

        "workflow": get_workflow_snapshot(),

        "logs": log_data
    })


# =========================================
# CLEAR LOGS
# =========================================

@app.post("/api/logs/clear")
def api_clear_logs():

    with state_lock:
        logs.clear()

    return jsonify({"ok": True})


# =========================================
# LOAD CONFIGURATION AND RUN
# =========================================

load_config()


if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000)),
        debug=False
    )
