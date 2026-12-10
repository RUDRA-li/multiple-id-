
"use strict";

/* =========================================
   GROUP LOCKER - MULTI SESSION DASHBOARD
========================================= */

const API = "";

let sessions = [];
let groups = [];

let selectedSessionId = "";
let selectedGroupId = "";

let state = {
    monitor_running: false,
    sender_running: false,
    active_session: null,
    active_group: null,
    current_name: null,
    logs: []
};

let refreshTimer = null;


/* =========================================
   API HELPERS
========================================= */

async function api(url, options = {}) {
    const response = await fetch(API + url, {
        method: options.method || "GET",
        headers: {
            "Content-Type": "application/json",
            ...(options.headers || {})
        },
        body: options.body !== undefined
            ? JSON.stringify(options.body)
            : undefined
    });

    let result;

    try {
        result = await response.json();
    } catch {
        throw new Error("Server returned an invalid response.");
    }

    if (!response.ok || result.success === false) {
        throw new Error(
            result.error || result.message || "Request failed."
        );
    }

    return result;
}


function showStatus(elementId, message, success = true) {
    const element = document.getElementById(elementId);

    if (!element) return;

    element.textContent = message;
    element.classList.remove("success", "error");

    element.classList.add(success ? "success" : "error");
}


function getElement(id) {
    return document.getElementById(id);
}


function getValue(id) {
    return getElement(id)?.value?.trim() || "";
}


function setValue(id, value) {
    const element = getElement(id);

    if (element) {
        element.value = value ?? "";
    }
}


function setText(id, value) {
    const element = getElement(id);

    if (element) {
        element.textContent = value ?? "";
    }
}


function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, char => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#039;"
    })[char]);
}


/* =========================================
   SESSION MANAGEMENT
========================================= */

async function loadSessions() {
    const result = await api("/api/sessions");

    sessions = result.sessions || [];

    renderSessions();
    updateSessionSelectors();

    if (
        selectedSessionId &&
        !sessions.some(item => item.id === selectedSessionId)
    ) {
        selectedSessionId = "";
    }

    if (!selectedSessionId && sessions.length) {
        selectedSessionId = sessions[0].id;
    }

    updateSessionSelectors();
}


function renderSessions() {
    const container = getElement("sessionList");

    if (!container) return;

    if (!sessions.length) {
        container.innerHTML = `
            <p class="empty-state">No Instagram sessions connected.</p>
        `;
        return;
    }

    container.innerHTML = sessions.map(session => `
        <div class="session-card"
             data-session-id="${escapeHTML(session.id)}">

            <div class="session-info">
                <strong>${escapeHTML(session.name)}</strong>
                <span class="${session.connected ? "success" : "error"}">
                    ${session.connected ? "Connected" : "Disconnected"}
                </span>
            </div>

            <div class="session-actions">
                <button type="button"
                    class="select-session-btn"
                    data-action="select-session"
                    data-id="${escapeHTML(session.id)}">
                    Select
                </button>

                <button type="button"
                    class="remove-session-btn"
                    data-action="remove-session"
                    data-id="${escapeHTML(session.id)}">
                    Remove
                </button>
            </div>
        </div>
    `).join("");
}


function updateSessionSelectors() {
    const selectors = [
        getElement("groupSession"),
        getElement("selectedSession")
    ];

    selectors.forEach(select => {
        if (!select) return;

        const previous = select.value;

        select.innerHTML = `
            <option value="">Select Instagram session</option>
            ${sessions.map(session => `
                <option value="${escapeHTML(session.id)}">
                    ${escapeHTML(session.name)}
                    ${session.connected ? " (Connected)" : ""}
                </option>
            `).join("")}
        `;

        if (sessions.some(session => session.id === previous)) {
            select.value = previous;
        } else if (
            sessions.some(session => session.id === selectedSessionId)
        ) {
            select.value = selectedSessionId;
        }
    });
}


async function addSession() {
    const name = getValue("sessionName");
    const sessionId = getValue("sessionId");

    if (!sessionId) {
        showStatus(
            "sessionStatus",
            "Enter an Instagram session ID.",
            false
        );
        return;
    }

    const button = getElement("addSessionBtn");

    if (button) button.disabled = true;

    try {
        const result = await api("/api/sessions", {
            method: "POST",
            body: {
                name,
                session_id: sessionId
            }
        });

        setValue("sessionName", "");
        setValue("sessionId", "");

        selectedSessionId = result.session.id;

        await loadSessions();
        await loadGroups();

        showStatus(
            "sessionStatus",
            "Instagram session connected successfully."
        );

    } catch (error) {
        showStatus("sessionStatus", error.message, false);

    } finally {
        if (button) button.disabled = false;
    }
}


async function removeSession(sessionId) {
    if (!confirm(
        "Remove this Instagram session and its saved group configurations?"
    )) {
        return;
    }

    try {
        await api(`/api/sessions/${encodeURIComponent(sessionId)}`, {
            method: "DELETE"
        });

        if (selectedSessionId === sessionId) {
            selectedSessionId = "";
        }

        await loadSessions();
        await loadGroups();

        showStatus("sessionStatus", "Session removed.");

    } catch (error) {
        showStatus("sessionStatus", error.message, false);
    }
}


/* =========================================
   GROUP MANAGEMENT
========================================= */

async function loadGroups() {
    const result = await api("/api/groups");

    groups = result.groups || [];

    renderGroups();

    if (
        selectedGroupId &&
        !groups.some(group => group.id === selectedGroupId)
    ) {
        selectedGroupId = "";
    }

    if (!selectedGroupId && groups.length) {
        selectedGroupId = groups[0].id;
    }

    updateGroupSelectors();
    loadSelectedGroup();
}


function renderGroups() {
    const container = getElement("groupList");

    if (!container) return;

    if (!groups.length) {
        container.innerHTML = `
            <p class="empty-state">No groups configured yet.</p>
        `;
        return;
    }

    container.innerHTML = groups.map(group => `
        <div class="group-card ${
            group.id === selectedGroupId ? "selected" : ""
        }">

            <div class="group-info">
                <strong>${escapeHTML(group.locked_name)}</strong>

                <span>
                    Thread ID: ${escapeHTML(group.thread_id)}
                </span>

                <small>
                    Session: ${escapeHTML(group.session_name)}
                </small>
            </div>

            <div class="group-actions">
                <button type="button"
                    data-action="select-group"
                    data-id="${escapeHTML(group.id)}">
                    Open
                </button>

                <button type="button"
                    data-action="delete-group"
                    data-id="${escapeHTML(group.id)}">
                    Delete
                </button>
            </div>
        </div>
    `).join("");
}


function updateGroupSelectors() {
    const select = getElement("selectedGroup");

    if (!select) return;

    select.innerHTML = `
        <option value="">Select a group</option>
        ${groups.map(group => `
            <option value="${escapeHTML(group.id)}">
                ${escapeHTML(group.locked_name)}
                (${escapeHTML(group.thread_id)})
            </option>
        `).join("")}
    `;

    select.value = selectedGroupId;
}


async function addGroup() {
    const sessionId = getValue("groupSession");
    const threadId = getValue("threadId");
    const lockedName = getValue("lockedName");

    const minInterval = Number(getValue("minNameInterval") || 10);
    const maxInterval = Number(getValue("maxNameInterval") || 20);

    if (!sessionId || !threadId || !lockedName) {
        showStatus(
            "groupStatus",
            "Select a session and enter Thread ID and group name.",
            false
        );
        return;
    }

    try {
        const result = await api("/api/groups", {
            method: "POST",
            body: {
                session_id: sessionId,
                thread_id: threadId,
                locked_name: lockedName,
                min_interval: minInterval,
                max_interval: maxInterval
            }
        });

        selectedGroupId = result.group.id;

        await loadGroups();

        showStatus("groupStatus", "Group added successfully.");

    } catch (error) {
        showStatus("groupStatus", error.message, false);
    }
}


function loadSelectedGroup() {
    const group = groups.find(
        item => item.id === selectedGroupId
    );

    if (!group) return;

    setValue("groupSession", group.session_id);
    setValue("threadId", group.thread_id);
    setValue("lockedName", group.locked_name);
    setValue("minNameInterval", group.min_interval);
    setValue("maxNameInterval", group.max_interval);

    setValue(
        "messages",
        (group.messages || []).join("\n")
    );

    setValue("messageType", group.message_order || "sequential");
    setValue("minDelay", group.min_delay ?? 5);
    setValue("maxDelay", group.max_delay ?? 10);

    setText("currentName", state.current_name || "Not checked");

    renderGroups();
}


async function saveGroup() {
    if (!selectedGroupId) {
        showStatus("groupStatus", "Select a group first.", false);
        return;
    }

    const lockedName = getValue("lockedName");

    if (!lockedName) {
        showStatus("groupStatus", "Enter a locked group name.", false);
        return;
    }

    try {
        await api(
            `/api/groups/${encodeURIComponent(selectedGroupId)}`,
            {
                method: "PUT",
                body: {
                    locked_name: lockedName
                }
            }
        );

        await loadGroups();

        showStatus("groupStatus", "Group settings saved.");

    } catch (error) {
        showStatus("groupStatus", error.message, false);
    }
}


async function deleteGroup(groupId) {
    if (!confirm("Delete this group configuration?")) {
        return;
    }

    try {
        await api(`/api/groups/${encodeURIComponent(groupId)}`, {
            method: "DELETE"
        });

        if (selectedGroupId === groupId) {
            selectedGroupId = "";
        }

        await loadGroups();

        showStatus("groupStatus", "Group deleted.");

    } catch (error) {
        showStatus("groupStatus", error.message, false);
    }
}


function selectGroup(groupId) {
    selectedGroupId = groupId;

    const group = groups.find(item => item.id === groupId);

    if (group) {
        selectedSessionId = group.session_id;
    }

    loadSelectedGroup();
    updateSessionSelectors();
    updateGroupSelectors();
}


/* =========================================
   MESSAGE PLANNER
========================================= */

function getMessages() {
    return getValue("messages")
        .split(/\r?\n/)
        .map(message => message.trim())
        .filter(Boolean);
}


function updateMessagePreview() {
    const messages = getMessages();

    const preview = getElement("messagePreview");

    if (!preview) return;

    preview.innerHTML = messages.length
        ? messages.map((message, index) => `
            <div class="preview-message">
                <span>${index + 1}.</span>
                ${escapeHTML(message)}
            </div>
        `).join("")
        : "No messages entered.";
}


async function savePlanner() {
    if (!selectedGroupId) {
        showStatus("plannerStatus", "Select a group first.", false);
        return;
    }

    const messages = getMessages();

    const minimum = Number(getValue("minDelay") || 5);
    const maximum = Number(getValue("maxDelay") || 10);

    if (minimum < 1 || maximum < minimum) {
        showStatus("plannerStatus", "Invalid delay settings.", false);
        return;
    }

    try {
        await api(
            `/api/groups/${encodeURIComponent(selectedGroupId)}`,
            {
                method: "PUT",
                body: {
                    messages,
                    message_order: getValue("messageType") || "sequential",
                    min_delay: minimum,
                    max_delay: maximum
                }
            }
        );

        await loadGroups();

        showStatus(
            "plannerStatus",
            `${messages.length} messages saved for this group.`
        );

    } catch (error) {
        showStatus("plannerStatus", error.message, false);
    }
}


async function copyMessages() {
    const messages = getMessages();

    if (!messages.length) {
        showStatus("plannerStatus", "No messages to copy.", false);
        return;
    }

    try {
        await navigator.clipboard.writeText(messages.join("\n"));

        showStatus("plannerStatus", "Messages copied.");

    } catch {
        showStatus(
            "plannerStatus",
            "Clipboard access is unavailable.",
            false
        );
    }
}


/* =========================================
   CONFIRMED MESSAGE BATCH
========================================= */

function updateBatchPreview() {
    const messages = getMessages().slice(0, 5);

    const preview = getElement("sendBatchPreview");

    if (!preview) return;

    preview.innerHTML = messages.length
        ? messages.map((message, index) => `
            <div class="preview-message">
                ${index + 1}. ${escapeHTML(message)}
            </div>
        `).join("")
        : "No messages available.";
}


async function sendBatch() {
    if (!selectedGroupId) {
        showStatus("senderStatus", "Select a group first.", false);
        return;
    }

    const messages = getMessages().slice(0, 5);

    if (!messages.length) {
        showStatus("senderStatus", "Enter messages first.", false);
        return;
    }

    const group = groups.find(
        item => item.id === selectedGroupId
    );

    if (!group) {
        showStatus("senderStatus", "Group not found.", false);
        return;
    }

    const confirmed = confirm(
        `Send ${messages.length} message(s) to:\n\n` +
        `${group.locked_name}\n` +
        `Thread ID: ${group.thread_id}\n` +
        `Session: ${group.session_name}\n\n` +
        `Continue?`
    );

    if (!confirmed) return;

    try {
        await savePlanner();

        const result = await api(
            `/api/groups/${encodeURIComponent(selectedGroupId)}/send`,
            {
                method: "POST",
                body: {
                    confirm: true,
                    messages
                }
            }
        );

        showStatus(
            "senderStatus",
            result.message || "Message batch started."
        );

        await refreshState();

    } catch (error) {
        showStatus("senderStatus", error.message, false);
    }
}


async function stopSender() {
    try {
        const result = await api("/api/send/stop", {
            method: "POST",
            body: {}
        });

        showStatus("senderStatus", result.message);

        await refreshState();

    } catch (error) {
        showStatus("senderStatus", error.message, false);
    }
}


/* =========================================
   GROUP NAME MONITOR
========================================= */

async function startMonitor() {
    if (!selectedGroupId) {
        showStatus("monitorStatus", "Select a group first.", false);
        return;
    }

    try {
        const result = await api(
            `/api/groups/${encodeURIComponent(selectedGroupId)}/monitor/start`,
            {
                method: "POST",
                body: {}
            }
        );

        showStatus("monitorStatus", result.message);

        await refreshState();

    } catch (error) {
        showStatus("monitorStatus", error.message, false);
    }
}


async function stopMonitor() {
    try {
        const result = await api("/api/monitor/stop", {
            method: "POST",
            body: {}
        });

        showStatus("monitorStatus", result.message);

        await refreshState();

    } catch (error) {
        showStatus("monitorStatus", error.message, false);
    }
}


/* =========================================
   LOGS
========================================= */

function renderLogs(items) {
    const container = getElement("liveLogs");

    if (!container) return;

    if (!items || !items.length) {
        container.innerHTML = `
            <p class="empty-state">No activity yet.</p>
        `;
        return;
    }

    container.innerHTML = items.map(log => `
        <div class="log-entry">
            <span class="log-time">${escapeHTML(log.time)}</span>
            <span class="log-level">${escapeHTML(log.level)}</span>
            <span class="log-message">${escapeHTML(log.message)}</span>
        </div>
    `).join("");

    container.scrollTop = container.scrollHeight;
}


async function clearLogs() {
    try {
        await api("/api/logs/clear", {
            method: "POST",
            body: {}
        });

        renderLogs([]);

    } catch (error) {
        console.error(error);
    }
}


/* =========================================
   STATE REFRESH
========================================= */

async function refreshState() {
    try {
        const result = await api("/api/state");

        state = {
            ...state,
            ...result
        };

        setText(
            "monitorStatus",
            state.monitor_running ? "Running" : "Stopped"
        );

        setText(
            "senderStatus",
            state.sender_running ? "Sending" : "Stopped"
        );

        setText(
            "accountStatus",
            state.active_session || "No active session"
        );

        setText(
            "currentName",
            state.current_name || "Not checked yet"
        );

        renderLogs(state.logs || []);

    } catch (error) {
        console.warn("State refresh failed:", error.message);
    }
}


/* =========================================
   EVENT DELEGATION
========================================= */

document.addEventListener("click", event => {
    const button = event.target.closest("[data-action]");

    if (!button) return;

    const action = button.dataset.action;
    const id = button.dataset.id;

    if (action === "select-session") {
        selectedSessionId = id;

        updateSessionSelectors();

        const selector = getElement("groupSession");

        if (selector) {
            selector.value = id;
        }
    }

    if (action === "remove-session") {
        removeSession(id);
    }

    if (action === "select-group") {
        selectGroup(id);
    }

    if (action === "delete-group") {
        deleteGroup(id);
    }
});


/* =========================================
   INITIALIZATION
========================================= */

function bind(id, event, callback) {
    const element = getElement(id);

    if (!element) return;

    element.addEventListener(event, callback);
}


async function initializeDashboard() {
    try {
        await loadSessions();
        await loadGroups();
        await refreshState();

        bind("addSessionBtn", "click", addSession);
        bind("addGroupBtn", "click", addGroup);
        bind("saveConfigBtn", "click", saveGroup);

        bind("savePlannerBtn", "click", savePlanner);
        bind("previewBtn", "click", updateMessagePreview);
        bind("copyBtn", "click", copyMessages);

        bind("sendBatchBtn", "click", sendBatch);
        bind("stopSenderBtn", "click", stopSender);

        bind("startBtn", "click", startMonitor);
        bind("stopBtn", "click", stopMonitor);

        bind("clearLogsBtn", "click", clearLogs);

        bind("selectedGroup", "change", event => {
            selectGroup(event.target.value);
        });

        bind("messages", "input", updateMessagePreview);

        bind("messages", "input", updateBatchPreview);

        updateMessagePreview();
        updateBatchPreview();

        if (refreshTimer) {
            clearInterval(refreshTimer);
        }

        refreshTimer = setInterval(async () => {
            await refreshState();
        }, 2500);

        console.log("Group Locker initialized.");

    } catch (error) {
        console.error("Dashboard initialization failed:", error);

        showStatus(
            "sessionStatus",
            error.message,
            false
        );
    }
}


document.addEventListener(
    "DOMContentLoaded",
    initializeDashboard
);
