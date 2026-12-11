
"use strict";

/* Dracula Bot - Dashboard Controller */

const $ = (selector) => document.querySelector(selector);

const state = {
    accounts: [],
    groups: [],
    logs: [],
    rotation: null,
    senderRunning: false,
    monitorRunning: false
};

let polling = false;

async function api(url, options = {}) {
    const response = await fetch(url, {
        headers: {
            "Content-Type": "application/json",
            ...(options.headers || {})
        },
        ...options
    });

    let result;

    try {
        result = await response.json();
    } catch {
        throw new Error("Server returned an invalid response.");
    }

    if (!response.ok || result.ok === false) {
        throw new Error(result.error || `Request failed (${response.status})`);
    }

    return result;
}

function notify(message, type = "info") {
    if (typeof window.showToast === "function") {
        window.showToast(message, type);
        return;
    }

    console.log(`[${type.toUpperCase()}] ${message}`);

    const target = $("#toast");

    if (target) {
        target.textContent = message;
        target.className = `toast show ${type}`;

        clearTimeout(target._hideTimer);

        target._hideTimer = setTimeout(() => {
            target.classList.remove("show");
        }, 3500);
    }
}

function parseList(value) {
    return String(value || "")
        .split(/[\n,]+/)
        .map(item => item.trim())
        .filter(Boolean);
}

function escapeHTML(value) {
    return String(value ?? "").replace(/[&<>"']/g, char => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;"
    })[char]);
}

function getGroupFormValues() {
    const account = $("#group-account")?.value?.trim() || "";
    const threadId = $("#thread-id")?.value?.trim() || "";
    const lockedName = $("#locked-name")?.value?.trim() || "";

    const interval = Number($("#monitor-interval")?.value || 15);
    const minDelay = Number($("#min-delay")?.value || 6);
    const maxDelay = Number($("#max-delay")?.value || 7);

    const messages = parseList($("#messages")?.value || "");

    const messageType = $("#message-mode")?.value || "sequential";

    return {
        account,
        thread_id: threadId,
        locked_name: lockedName,
        interval,
        min_delay: minDelay,
        max_delay: maxDelay,
        messages,
        message_type: messageType
    };
}

function setStatus(selector, text, active = false) {
    const element = $(selector);

    if (!element) return;

    element.textContent = text;
    element.classList.toggle("active", Boolean(active));
}

function renderAccounts() {
    const select = $("#group-account");

    if (!select) return;

    const previous = select.value;

    select.innerHTML = `
        <option value="">Select Instagram account</option>
        ${state.accounts.map(account => `
            <option value="${escapeHTML(account)}">
                @${escapeHTML(account)}
            </option>
        `).join("")}
    `;

    if (state.accounts.includes(previous)) {
        select.value = previous;
    }
}

function renderGroups() {
    const container = $("#groups-list");

    if (!container) return;

    if (!state.groups.length) {
        container.innerHTML = `
            <div class="empty-state">
                <p>No groups configured yet.</p>
                <span>Add an account and group to get started.</span>
            </div>
        `;
        return;
    }

    container.innerHTML = state.groups.map((group, index) => `
        <article class="group-card" data-group-id="${escapeHTML(group.id)}">
            <div class="group-card-header">
                <div>
                    <span class="group-number">GROUP ${index + 1}</span>
                    <h3>${escapeHTML(group.locked_name)}</h3>
                    <p>@${escapeHTML(group.account)}</p>
                </div>

                <span class="status-dot ${group.monitor_running ? "active" : ""}">
                    ${group.monitor_running ? "Monitoring" : "Idle"}
                </span>
            </div>

            <div class="group-details">
                <p><strong>Thread ID:</strong> ${escapeHTML(group.thread_id)}</p>
                <p><strong>Current name:</strong> ${escapeHTML(group.current_name)}</p>
                <p><strong>Messages:</strong> ${(group.messages || []).length}</p>
                <p><strong>Checked:</strong> ${escapeHTML(group.last_checked)}</p>
            </div>

            <div class="group-actions">
                <button type="button" data-edit-group="${escapeHTML(group.id)}">
                    Edit
                </button>
                <button type="button" data-remove-group="${escapeHTML(group.id)}">
                    Remove
                </button>
            </div>
        </article>
    `).join("");
}

function renderLogs() {
    const container = $("#logs-list");

    if (!container) return;

    container.innerHTML = state.logs.map(entry => `
        <div class="log-entry ${escapeHTML(entry.level || "INFO").toLowerCase()}">
            <span class="log-time">${escapeHTML(entry.time)}</span>
            <span class="log-level">${escapeHTML(entry.level)}</span>
            <span class="log-message">${escapeHTML(entry.message)}</span>
        </div>
    `).join("");

    container.scrollTop = container.scrollHeight;
}

function renderRotation() {
    const panel = $("#rotation-panel");

    if (!panel) return;

    const rotation = state.rotation;

    if (!rotation || !rotation.running || !rotation.current) {
        panel.innerHTML = `
            <div class="rotation-idle">
                <h3>Account & Group Rotation</h3>
                <p>Start the rotation to prepare your first message batch.</p>
                <button type="button" id="rotation-start">
                    Start Rotation
                </button>
            </div>
        `;

        $("#rotation-start")?.addEventListener("click", startRotation);
        return;
    }

    const step = rotation.current;

    panel.innerHTML = `
        <div class="rotation-active">
            <div class="rotation-heading">
                <div>
                    <span class="rotation-label">CURRENT ROTATION STEP</span>
                    <h3>Step ${step.position} of ${step.total}</h3>
                </div>
                <span class="rotation-badge">AWAITING APPROVAL</span>
            </div>

            <div class="rotation-account">
                <p><strong>Account:</strong> @${escapeHTML(step.account)}</p>
                <p><strong>Group:</strong> ${escapeHTML(step.locked_name)}</p>
                <p><strong>Thread ID:</strong> ${escapeHTML(step.thread_id)}</p>
                <p><strong>Batch size:</strong> ${step.message_count} messages</p>
            </div>

            <div class="rotation-messages">
                <h4>Prepared messages</h4>
                <ol>
                    ${(step.messages || []).map(message => `
                        <li>${escapeHTML(message)}</li>
                    `).join("")}
                </ol>
            </div>

            <p class="rotation-note">
                Review and handle this batch manually. Mark it complete
                only after you have finished the step.
            </p>

            <div class="rotation-actions">
                <button type="button" id="rotation-next">
                    Confirm & Next Account / Group
                </button>

                <button type="button" id="rotation-stop" class="danger">
                    Stop Rotation
                </button>
            </div>
        </div>
    `;

    $("#rotation-next")?.addEventListener("click", advanceRotation);
    $("#rotation-stop")?.addEventListener("click", stopRotation);
}

async function refreshState() {
    if (polling) return;

    polling = true;

    try {
        const result = await api("/api/state");

        state.accounts = result.accounts || [];
        state.groups = result.groups || [];
        state.logs = result.logs || [];
        state.senderRunning = Boolean(result.sender_running);
        state.monitorRunning = Boolean(result.monitor_running);
        state.rotation = result.rotation || null;

        renderAccounts();
        renderGroups();
        renderLogs();

        setStatus(
            "#sender-status",
            state.senderRunning ? "Sender running" : "Sender stopped",
            state.senderRunning
        );

        setStatus(
            "#monitor-status",
            state.monitorRunning ? "Monitoring" : "Monitor stopped",
            state.monitorRunning
        );

        // Fetch current prepared rotation step separately.
        if (state.rotation?.running) {
            const current = await api("/api/rotation/current");
            state.rotation.current = current.step;
        } else {
            state.rotation.current = null;
        }

        renderRotation();

    } catch (error) {
        console.error("Dashboard refresh error:", error);
    } finally {
        polling = false;
    }
}

/* -------------------------------------------------------
   LOGIN
------------------------------------------------------- */

async function loginAccounts() {
    const input = $("#session-ids");

    const sessionIds = parseList(input?.value || "");

    if (!sessionIds.length) {
        notify("Enter at least one Instagram session ID.", "error");
        return;
    }

    try {
        const result = await api("/api/sessions/login", {
            method: "POST",
            body: JSON.stringify({
                session_ids: sessionIds
            })
        });

        notify(
            `${(result.connected || []).length} account(s) connected.`,
            "success"
        );

        if (result.failed?.length) {
            notify(
                `${result.failed.length} session(s) could not connect.`,
                "warning"
            );
        }

        await refreshState();

    } catch (error) {
        notify(error.message, "error");
    }
}

/* -------------------------------------------------------
   GROUP CONFIGURATION
------------------------------------------------------- */

async function saveGroups() {
    const current = getGroupFormValues();

    if (!current.account || !current.thread_id || !current.locked_name) {
        notify("Fill in account, thread ID and locked name.", "error");
        return false;
    }

    if (!current.messages.length) {
        notify("Enter at least one message.", "error");
        return false;
    }

    const existing = state.groups.find(
        group => group.thread_id === current.thread_id &&
                 group.account === current.account
    );

    const updated = [...state.groups];

    if (existing) {
        const index = updated.findIndex(
            group => group.id === existing.id
        );

        updated[index] = {
            ...existing,
            ...current
        };
    } else {
        updated.push(current);
    }

    try {
        await api("/api/groups", {
            method: "POST",
            body: JSON.stringify({
                groups: updated
            })
        });

        notify("Group configuration saved.", "success");

        await refreshState();
        return true;

    } catch (error) {
        notify(error.message, "error");
        return false;
    }
}

function editGroup(groupId) {
    const group = state.groups.find(item => item.id === groupId);

    if (!group) return;

    if ($("#group-account")) $("#group-account").value = group.account;
    if ($("#thread-id")) $("#thread-id").value = group.thread_id;
    if ($("#locked-name")) $("#locked-name").value = group.locked_name;
    if ($("#monitor-interval")) $("#monitor-interval").value = group.interval;
    if ($("#min-delay")) $("#min-delay").value = group.min_delay;
    if ($("#max-delay")) $("#max-delay").value = group.max_delay;
    if ($("#messages")) $("#messages").value = (group.messages || []).join("\n");
    if ($("#message-mode")) $("#message-mode").value = group.message_type;

    notify("Group loaded into the editor.", "info");
}

async function removeGroup(groupId) {
    if (!confirm("Remove this group configuration?")) return;

    const updated = state.groups.filter(group => group.id !== groupId);

    try {
        await api("/api/groups", {
            method: "POST",
            body: JSON.stringify({
                groups: updated
            })
        });

        notify("Group configuration removed.", "success");
        await refreshState();

    } catch (error) {
        notify(error.message, "error");
    }
}

/* -------------------------------------------------------
   SINGLE-GROUP SENDER
------------------------------------------------------- */

async function startSender() {
    const saved = await saveGroups();

    if (!saved) return;

    const current = getGroupFormValues();

    const group = state.groups.find(item =>
        item.account === current.account &&
        item.thread_id === current.thread_id
    );

    if (!group) {
        notify("Save the selected group first.", "error");
        return;
    }

    try {
        await api("/api/send/start", {
            method: "POST",
            body: JSON.stringify({
                group_id: group.id
            })
        });

        notify("Single-group sender started.", "success");
        await refreshState();

    } catch (error) {
        notify(error.message, "error");
    }
}

async function stopSender() {
    try {
        await api("/api/send/stop", {
            method: "POST",
            body: JSON.stringify({})
        });

        notify("Sender stop requested.", "info");
        await refreshState();

    } catch (error) {
        notify(error.message, "error");
    }
}

/* -------------------------------------------------------
   GROUP NAME MONITORING
------------------------------------------------------- */

async function startMonitor() {
    try {
        await api("/api/monitor/start", {
            method: "POST",
            body: JSON.stringify({})
        });

        notify("Group monitors started.", "success");
        await refreshState();

    } catch (error) {
        notify(error.message, "error");
    }
}

async function stopMonitor() {
    try {
        await api("/api/monitor/stop", {
            method: "POST",
            body: JSON.stringify({})
        });

        notify("Group monitors stopped.", "info");
        await refreshState();

    } catch (error) {
        notify(error.message, "error");
    }
}

/* -------------------------------------------------------
   GUIDED ROTATION
------------------------------------------------------- */

async function startRotation() {
    try {
        const result = await api("/api/rotation/start", {
            method: "POST",
            body: JSON.stringify({})
        });

        state.rotation = {
            running: true,
            current: result.step
        };

        renderRotation();

        notify(
            "First account/group batch is ready for review.",
            "success"
        );

        await refreshState();

    } catch (error) {
        notify(error.message, "error");
    }
}

async function advanceRotation() {
    const current = state.rotation?.current;

    if (!current) {
        notify("There is no active rotation step.", "error");
        return;
    }

    const confirmed = confirm(
        `Have you completed the prepared batch for @${current.account} ` +
        `in group ${current.thread_id}?`
    );

    if (!confirmed) return;

    try {
        const result = await api("/api/rotation/next", {
            method: "POST",
            body: JSON.stringify({
                completed_group_id: current.group_id
            })
        });

        if (result.completed) {
            state.rotation = {
                running: false,
                current: null
            };

            notify("All rotation steps completed.", "success");

        } else {
            state.rotation = {
                running: true,
                current: result.step
            };

            notify(
                `Now reviewing @${result.step.account} / ` +
                `${result.step.thread_id}.`,
                "success"
            );
        }

        renderRotation();
        await refreshState();

    } catch (error) {
        notify(error.message, "error");
    }
}

async function stopRotation() {
    try {
        await api("/api/rotation/stop", {
            method: "POST",
            body: JSON.stringify({})
        });

        state.rotation = {
            running: false,
            current: null
        };

        renderRotation();

        notify("Rotation stopped.", "info");
        await refreshState();

    } catch (error) {
        notify(error.message, "error");
    }
}

/* -------------------------------------------------------
   LOGS
------------------------------------------------------- */

async function clearLogs() {
    try {
        await api("/api/logs/clear", {
            method: "POST",
            body: JSON.stringify({})
        });

        state.logs = [];
        renderLogs();

        notify("Logs cleared.", "success");

    } catch (error) {
        notify(error.message, "error");
    }
}

/* -------------------------------------------------------
   EVENT BINDINGS
------------------------------------------------------- */

function bind(id, event, callback) {
    const element = $(id);

    if (element) {
        element.addEventListener(event, callback);
    }
}

function bindEvents() {
    bind("#login-btn", "click", loginAccounts);
    bind("#save-group-btn", "click", saveGroups);

    bind("#start-sender-btn", "click", startSender);
    bind("#stop-sender-btn", "click", stopSender);

    bind("#start-monitor-btn", "click", startMonitor);
    bind("#stop-monitor-btn", "click", stopMonitor);

    bind("#clear-logs-btn", "click", clearLogs);

    bind("#groups-list", "click", event => {
        const edit = event.target.closest("[data-edit-group]");
        const remove = event.target.closest("[data-remove-group]");

        if (edit) {
            editGroup(edit.dataset.editGroup);
        }

        if (remove) {
            removeGroup(remove.dataset.removeGroup);
        }
    });

    bind("#messages", "input", event => {
        const preview = $("#message-preview");

        if (!preview) return;

        const messages = parseList(event.target.value);

        preview.innerHTML = messages.length
            ? messages.map((message, index) => `
                <div class="preview-message">
                    <span>${index + 1}</span>
                    ${escapeHTML(message)}
                </div>
            `).join("")
            : "<p>No messages entered.</p>";
    });
}

/* -------------------------------------------------------
   INITIALIZATION
------------------------------------------------------- */

document.addEventListener("DOMContentLoaded", () => {
    bindEvents();

    refreshState();

    setInterval(refreshState, 3000);

    console.log("Dracula Bot dashboard initialized.");
});
