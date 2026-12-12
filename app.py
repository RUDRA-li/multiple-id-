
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
    Checks only the selected feature, so stopping one
    feature does not stop the other.
    """
    end_time = time.monotonic() + max(0, seconds)

    while time.monotonic() < end_time:
        if not feature_running(feature):
            return False

        remaining = end_time - time.monotonic()
        time.sleep(min(0.25, max(0, remaining)))

    return feature_running(feature)


def ensure_orchestrator():
    """Start the shared worker if it is not already running."""
    global orchestrator_thread

    with orchestrator_lock:
        if orchestrator_thread and orchestrator_thread.is_alive():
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
                sender_active = bool(state["sender_running"])
                monitor_active = bool(state["monitor_running"])
                planner = dict(state["planner"])
                name_config = dict(state["name_changer"])
                fallback_name = state["locked_name"]

            # Stop worker only when BOTH features are stopped.
            if not sender_active and not monitor_active:
                break

            try:
                session_clients = get_clients()
                groups = get_groups()

                names = (
                    parse_list(name_config.get("names", []))
                    or parse_list(fallback_name)
                )

                # Do not automatically switch off either feature
                # if sessions or groups are temporarily unavailable.
                if not session_clients:
                    log("Waiting for connected sessions...")
                    time.sleep(3)
                    continue

                if not groups:
                    log("Waiting for configured groups...")
                    time.sleep(3)
                    continue

                if sender_active and not planner.get("messages"):
                    log("Message sending paused: no saved messages.")

                    with state_lock:
                        state["sender_running"] = False

                    continue

                if monitor_active and not names:
                    log("Name changing paused: no configured names.")

                    with state_lock:
                        state["monitor_running"] = False

                    continue

                cycle += 1

                message_min = int(planner.get("min_delay", 6))
                message_max = int(planner.get("max_delay", 7))

                name_min = int(name_config.get("min_delay", 10))
                name_max = int(name_config.get("max_delay", 20))

                cycle_name = (
                    names[name_index % len(names)]
                    if monitor_active and names
                    else None
                )

                log(f"Starting group-by-group cycle #{cycle}.")

                for group_index, thread_id in enumerate(
                    groups, start=1
                ):

                    with state_lock:
                        sender_active = bool(state["sender_running"])
                        monitor_active = bool(state["monitor_running"])
                        planner = dict(state["planner"])

                    if not sender_active and not monitor_active:
                        break

                    log(
                        f"Switching to Group "
                        f"{group_index}/{len(groups)}: {thread_id}"
                    )

                    # ---------------------------------
                    # 1. MESSAGE SENDER
                    # ---------------------------------

                    if sender_active:

                        for session_index, cl in enumerate(
                            session_clients, start=1
                        ):

                            if not feature_running("sender_running"):
                                break

                            with state_lock:
                                current_planner = dict(state["planner"])

                            messages = list(
                                current_planner.get("messages", [])
                            )

                            if current_planner.get("message_type") == "random":
                                random.shuffle(messages)

                            username = (
                                cl.username or f"Session {session_index}"
                            )

                            log(
                                f"Group {group_index} | "
                                f"Session {session_index}/"
                                f"{len(session_clients)} (@{username})"
                            )

                            for message_index, message in enumerate(
                                messages, start=1
                            ):

                                if not feature_running("sender_running"):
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
                                        f"Send failed | Group {thread_id} | "
                                        f"Session {session_index}: {exc}"
                                    )

                                if feature_running("sender_running"):

                                    with state_lock:
                                        current_planner = dict(
                                            state["planner"]
                                        )

                                    dmin = int(
                                        current_planner.get(
                                            "min_delay", message_min
                                        )
                                    )

                                    dmax = int(
                                        current_planner.get(
                                            "max_delay", message_max
                                        )
                                    )

                                    delay = random.randint(
                                        dmin, dmax
                                    )

                                    log(
                                        f"Message delay: {delay}s "
                                        f"(range {dmin}-{dmax}s)."
                                    )

                                    wait_for_feature(
                                        "sender_running", delay
                                    )

                    # ---------------------------------
                    # 2. NAME CHANGER
                    # ---------------------------------

                    if feature_running("monitor_running"):

                        with state_lock:
                            current_name_config = dict(
                                state["name_changer"]
                            )
                            current_fallback = state["locked_name"]

                        current_names = (
                            parse_list(
                                current_name_config.get("names", [])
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

                            if feature_running("monitor_running"):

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

                                        if current_title != chosen_name:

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
                                        state["current_name"] = chosen_name

                                except Exception as exc:
                                    log(
                                        f"Name change failed | "
                                        f"Group {thread_id}: {exc}"
                                    )

                            if feature_running("monitor_running"):

                                with state_lock:
                                    current_name_config = dict(
                                        state["name_changer"]
                                    )

                                dmin = int(
                                    current_name_config.get(
                                        "min_delay", name_min
                                    )
                                )

                                dmax = int(
                                    current_name_config.get(
                                        "max_delay", name_max
                                    )
                                )

                                delay = random.randint(dmin, dmax)

                                log(
                                    f"Name-change delay: {delay}s "
                                    f"(range {dmin}-{dmax}s)."
                                )

                                wait_for_feature(
                                    "monitor_running", delay
                                )

                # Move to the next configured name.
                if feature_running("monitor_running") and names:
                    name_index = (name_index + 1) % len(names)

            except Exception as exc:
                # An unexpected cycle error must not turn off
                # either feature.
                log(f"Sequence cycle error: {exc}")
                time.sleep(1)

    except Exception as exc:
        log(f"Orchestrator worker error: {exc}")

    finally:
        log(
            f"Group sequence worker finished. "
            f"Messages sent: {sent}; "
            f"name updates: {name_updates}."
        )

        # IMPORTANT:
        # Never automatically turn off both running flags here.
        # If a feature was started while this worker was exiting,
        # start a fresh worker for it.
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
