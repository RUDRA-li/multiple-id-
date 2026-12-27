
"use strict";

// ==========================================
// API HELPER
// ==========================================

const $ = (id) => document.getElementById(id);

async function api(url, data = undefined) {
    const options = {
        method: data === undefined ? "GET" : "POST",
        headers: {
            "Content-Type": "application/json"
        }
    };

    if (data !== undefined) {
        options.body = JSON.stringify(data);
    }

    const response = await fetch(url, options);

    let result;

    try {
        result = await response.json();
    } catch {
        throw new Error("Server returned an invalid response.");
    }

    if (!response.ok || result.ok === false) {
        throw new Error(result.error || "Request failed.");
    }

    return result;
}


// ==========================================
// STATUS HELPER
// ==========================================

function setStatus(id, message) {
    const element = $(id);

    if (element) {
        element.textContent = message;
    }
}


// ==========================================
// SESSION ID HELPER
// ==========================================

function getSessionIds() {
    const value = $("sessionId").value;

    return [...new Set(
        value
            .split(/[,\r\n]+/)
            .map(id => id.trim())
            .filter(Boolean)
    )];
}


// ==========================================
// MESSAGE HELPERS
// ==========================================

function getMessages() {
    return $("messages").value
        .split(/\r?\n/)
        .map(message => message.trim())
        .filter(message => message.length > 0);
}


function showPreview(messages) {
    const preview = $("messagePreview");

    if (!messages.length) {
        preview.textContent = "Enter messages to preview.";
        return;
    }

    preview.textContent = messages
        .map((message, index) => `${index + 1}. ${message}`)
        .join("\n");
}


function updateBatchPreview() {
    const messages = getMessages().slice(0, 5);
    const preview = $("sendBatchPreview");

    if (!messages.length) {
        preview.textContent =
            "Enter messages in the planner to prepare a batch.";
        return;
    }

    preview.textContent = messages
        .map((message, index) => `${index + 1}. ${message}`)
        .join("\n");
}


// ==========================================
// MULTIPLE INSTAGRAM SESSION LOGIN
// ==========================================

async function login() {
    const sessionids = getSessionIds();

    if (!sessionids.length) {
        setStatus("loginStatus", "Enter at least one Session ID.");
        return;
    }

    const button = $("loginBtn");

    button.disabled = true;

    setStatus(
        "loginStatus",
        `Connecting ${sessionids.length} session(s) to Instagram...`
    );

    try {
        const result = await api("/api/login", {
            sessionids: sessionids
        });

        const accounts = result.accounts || [];

        let message =
            `${result.connected} session(s) connected successfully.\n` +
            accounts.map((name, index) =>
                `Session ${index + 1}: @${name}`
            ).join("\n");

        if (result.session_errors?.length) {
            message += "\n\nSome sessions failed:\n";

            message += result.session_errors.map(error =>
                `Session ${error.session}: ${error.error}`
            ).join("\n");
        }

        setStatus("loginStatus", message);

        $("sessionId").value = "";

        await refreshState();

    } catch (error) {
        setStatus(
            "loginStatus",
            `Login failed: ${error.message}`
        );
    } finally {
        button.disabled = false;
    }
}


// ==========================================
// LOGOUT
// ==========================================

async function logout() {
    const confirmed = window.confirm(
        "Are you sure you want to log out from all sessions?"
    );

    if (!confirmed) return;

    try {
        await api("/api/logout", {});

        setStatus("loginStatus", "All sessions logged out.");

        await refreshState();

    } catch (error) {
        setStatus("loginStatus", error.message);
    }
}


// ==========================================
// GROUP CONFIGURATION
// ==========================================

async function saveConfig() {
    const threadId = $("threadId").value.trim();
    const lockedName = $("lockedName").value.trim();
    const interval = Number($("interval").value);

    if (!threadId) {
        setStatus("loginStatus", "Enter a group Thread ID.");
        return false;
    }

    if (!lockedName) {
        setStatus("loginStatus", "Enter a locked group name.");
        return false;
    }

    if (!Number.isInteger(interval) || interval < 1 || interval > 300) {
        setStatus(
            "loginStatus",
            "Interval must be between 1 and 300 seconds."
        );
        return false;
    }

    try {
        await api("/api/config", {
            thread_id: threadId,
            locked_name: lockedName,
            interval: interval
        });

        setStatus("loginStatus", "Group settings saved.");

        return true;

    } catch (error) {
        setStatus("loginStatus", error.message);
        return false;
    }
}


// ==========================================
// MESSAGE PLANNER
// ==========================================

async function savePlanner() {
    const messages = getMessages();

    const mode = $("messageType").value;
    const minDelay = Number($("minDelay").value);
    const maxDelay = Number($("maxDelay").value);

    if (!messages.length) {
        setStatus("plannerStatus", "Enter at least one message.");
        return false;
    }

    if (!["random", "sequential"].includes(mode)) {
        setStatus("plannerStatus", "Invalid message type.");
        return false;
    }

    if (
        !Number.isInteger(minDelay) ||
        !Number.isInteger(maxDelay) ||
        minDelay < 1 ||
        maxDelay > 3600 ||
        minDelay > maxDelay
    ) {
        setStatus(
            "plannerStatus",
            "Check your delay values. Minimum must be less than or equal to maximum."
        );
        return false;
    }

    try {
        const result = await api("/api/planner", {
            messages: messages,
            message_type: mode,
            min_delay: minDelay,
            max_delay: maxDelay
        });

        setStatus(
            "plannerStatus",
            `${result.count} message(s) saved successfully.`
        );

        updateBatchPreview();

        return true;

    } catch (error) {
        setStatus("plannerStatus", error.message);
        return false;
    }
}


function previewMessages() {
    let messages = getMessages();

    if (!messages.length) {
        showPreview([]);
        return;
    }

    if ($("messageType").value === "random") {
        messages = [...messages];

        for (let i = messages.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));

            [messages[i], messages[j]] =
                [messages[j], messages[i]];
        }
    }

    showPreview(messages);
}


async function copyMessages() {
    const messages = getMessages();

    if (!messages.length) {
        setStatus("plannerStatus", "No messages to copy.");
        return;
    }

    try {
        await navigator.clipboard.writeText(messages.join("\n"));

        setStatus("plannerStatus", "Messages copied to clipboard.");

    } catch (error) {
        setStatus(
            "plannerStatus",
            "Clipboard access failed. Check browser permissions."
        );
    }
}


// ==========================================
// GROUP MONITOR CONTROLS
// ==========================================

async function startMonitor() {
    const saved = await saveConfig();

    if (!saved) return;

    try {
        await api("/api/start", {});

        setStatus("monitorStatus", "ON");

        await refreshState();

    } catch (error) {
        setStatus("monitorStatus", error.message);
    }
}


async function stopMonitor() {
    try {
        await api("/api/stop", {});

        setStatus("monitorStatus", "OFF");

        await refreshState();

    } catch (error) {
        setStatus("monitorStatus", error.message);
    }
}


// ==========================================
// MESSAGE SENDER
// ==========================================

async function sendBatch() {
    const messages = getMessages().slice(0, 5);

    if (!messages.length) {
        setStatus("senderStatus", "Enter messages first.");
        return;
    }

    const confirmed = window.confirm(
        "SEND CONFIRMATION\n\n" +
        `You are about to send ${messages.length} message(s).\n\n` +
        messages
            .map((message, index) => `${index + 1}. ${message}`)
            .join("\n\n") +
        "\n\nContinue?"
    );

    if (!confirmed) {
        setStatus("senderStatus", "Sending cancelled.");
        return;
    }

    const saved = await savePlanner();

    if (!saved) return;

    try {
        const result = await api("/api/send/start", {
            messages: messages
        });

        setStatus(
            "senderStatus",
            `Sender started. ${result.count} message(s) queued. ` +
            `${result.connected} session(s) connected.`
        );

        await refreshState();

    } catch (error) {
        setStatus("senderStatus", error.message);
    }
}


async function stopSender() {
    try {
        await api("/api/send/stop", {});

        setStatus("senderStatus", "Stop requested.");

        await refreshState();

    } catch (error) {
        setStatus("senderStatus", error.message);
    }
}


// ==========================================
// LIVE LOGS
// ==========================================

function renderLogs(logs) {
    const container = $("liveLogs");

    container.replaceChildren();

    if (!logs || logs.length === 0) {
        const empty = document.createElement("p");

        empty.textContent = "Waiting for activity...";

        container.appendChild(empty);

        return;
    }

    logs.forEach(entry => {
        const line = document.createElement("p");

        line.textContent =
            `[${entry.time || "--:--:--"}] ${entry.message || ""}`;

        container.appendChild(line);
    });

    container.scrollTop = container.scrollHeight;
}


async function clearLogs() {
    try {
        await api("/api/logs/clear", {});

        lastLogs = "";

        renderLogs([]);

    } catch (error) {
        console.error("Could not clear logs:", error);
    }
}


// ==========================================
// DASHBOARD REFRESH
// ==========================================

let initialized = false;
let lastLogs = "";
let refreshInProgress = false;


async function refreshState() {
    if (refreshInProgress) return;

    refreshInProgress = true;

    try {
        const result = await api("/api/state");

        // Load saved settings only once.
        if (!initialized) {
            const config = await api("/api/config");

            $("threadId").value = config.thread_id || "";
            $("lockedName").value = config.locked_name || "";
            $("interval").value = config.interval || 15;

            const planner = config.planner || {};

            $("messages").value =
                (planner.messages || []).join("\n");

            $("messageType").value =
                planner.message_type || "sequential";

            $("minDelay").value =
                planner.min_delay || 6;

            $("maxDelay").value =
                planner.max_delay || 7;

            showPreview(getMessages());

            updateBatchPreview();

            initialized = true;
        }

        // Multiple account status.
        const accounts = result.accounts || [];

        if (accounts.length) {
            setStatus(
                "accountStatus",
                `${accounts.length} session(s) connected: ` +
                accounts.map(name => `@${name}`).join(", ")
            );
        } else {
            setStatus("accountStatus", "Not connected");
        }

        // Monitor status.
        setStatus(
            "monitorStatus",
            result.monitor_running ? "ON" : "OFF"
        );

        // Current group name.
        setStatus(
            "currentName",
            result.current_name || "—"
        );

        // Sender status.
        setStatus(
            "senderStatus",
            result.sender_running
                ? "Message sender running..."
                : "Sender idle."
        );

        // Logs.
        const logs = result.logs || [];
        const signature = JSON.stringify(logs);

        if (signature !== lastLogs) {
            renderLogs(logs);
            lastLogs = signature;
        }

    } catch (error) {
        console.error("Dashboard refresh error:", error);

    } finally {
        refreshInProgress = false;
    }
}


// ==========================================
// EVENT LISTENERS
// ==========================================

function initializeDashboard() {

    // Login and logout.
    $("loginBtn").addEventListener("click", login);

    $("logoutBtn").addEventListener("click", logout);

    // Group settings.
    $("saveConfigBtn").addEventListener("click", saveConfig);

    $("startBtn").addEventListener("click", startMonitor);

    $("stopBtn").addEventListener("click", stopMonitor);

    // Planner.
    $("savePlannerBtn").addEventListener("click", savePlanner);

    $("previewBtn").addEventListener("click", previewMessages);

    $("copyBtn").addEventListener("click", copyMessages);

    // Sender.
    $("sendBatchBtn").addEventListener("click", sendBatch);

    $("stopSenderBtn").addEventListener("click", stopSender);

    // Live logs.
    $("clearLogsBtn").addEventListener("click", clearLogs);

    // Live message preview.
    $("messages").addEventListener("input", () => {
        showPreview(getMessages());
        updateBatchPreview();
    });

    $("messageType").addEventListener("change", previewMessages);

    // Initial load.
    refreshState();

    // Refresh status and logs.
    setInterval(refreshState, 2500);
}


// ==========================================
// START APPLICATION
// ==========================================

document.addEventListener("DOMContentLoaded", initializeDashboard);
