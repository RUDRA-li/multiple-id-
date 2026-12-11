
"use strict";

/* =========================================
   DRACULA BOT — DASHBOARD JAVASCRIPT
   Guided account/group rotation
   Existing repeat sender and monitor retained
========================================= */

const $ = id => document.getElementById(id);

let accounts = [];
let groups = [];
let lastLogSignature = "";
let refreshBusy = false;
let workflowSnapshot = null;

/* =========================================
   API HELPERS
========================================= */

async function api(url, data) {
  const options = {
    method: data === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json" }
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

function status(id, message) {
  const el = $(id);
  if (el) el.textContent = message;
}

function splitMessages(value) {
  return String(value || "")
    .split(/[\n,]+/)
    .map(x => x.trim())
    .filter(Boolean);
}

function make(tag, attrs = {}, text = "") {
  const el = document.createElement(tag);

  Object.entries(attrs).forEach(([key, value]) => {
    el.setAttribute(key, value);
  });

  if (text !== "") {
    el.textContent = text;
  }

  return el;
}

function selectedGroup() {
  const select = $("planGroup");
  if (!select) return null;

  return groups.find(g => g.id === select.value) || null;
}

function groupAccounts(group) {
  if (Array.isArray(group.accounts) && group.accounts.length) {
    return group.accounts;
  }

  if (group.account) {
    return [group.account];
  }

  return [];
}

function getAccountPlan(group, account) {
  const plans = group.account_plans || {};

  const plan = plans[account];

  if (plan) {
    return {
      messages: Array.isArray(plan.messages)
        ? plan.messages
        : [],
      min_delay: Number(plan.min_delay ?? group.min_delay ?? 6),
      max_delay: Number(plan.max_delay ?? group.max_delay ?? 7)
    };
  }

  return {
    messages: group.messages || [],
    min_delay: Number(group.min_delay ?? 6),
    max_delay: Number(group.max_delay ?? 7)
  };
}

/* =========================================
   WORKFLOW CONTROLS
========================================= */

function ensureWorkflowControls() {
  if ($("guidedWorkflowControls")) return;

  const preview = $("workflowPreview");

  if (!preview) {
    console.warn("workflowPreview element not found.");
    return;
  }

  const section = make("section", {
    id: "guidedWorkflowControls",
    class: "workflow-controls"
  });

  section.style.marginTop = "16px";
  section.style.padding = "16px";
  section.style.border = "1px solid rgba(255,255,255,.16)";
  section.style.borderRadius = "12px";

  const heading = make(
    "h3",
    {},
    "GUIDED ACCOUNT / GROUP ROTATION"
  );

  const description = make(
    "p",
    {},
    "Start the saved rotation order, then approve each account/group batch individually."
  );

  const current = make("div", {
    id: "workflowCurrentStep",
    class: "workflow-current-step"
  }, "Workflow not started.");

  current.style.margin = "12px 0";
  current.style.whiteSpace = "pre-line";

  const buttons = make("div", {
    class: "button-row workflow-buttons"
  });

  const start = make(
    "button",
    {
      id: "workflowStartBtn",
      type: "button",
      class: "btn"
    },
    "PREPARE ROTATION"
  );

  const approve = make(
    "button",
    {
      id: "workflowApproveBtn",
      type: "button",
      class: "btn"
    },
    "APPROVE NEXT BATCH"
  );

  const stop = make(
    "button",
    {
      id: "workflowStopBtn",
      type: "button",
      class: "btn danger"
    },
    "STOP ROTATION"
  );

  buttons.append(start, approve, stop);

  const message = make("p", {
    id: "workflowControlStatus"
  }, "Save your groups and message plans before preparing rotation.");

  section.append(
    heading,
    description,
    current,
    buttons,
    message
  );

  preview.insertAdjacentElement("afterend", section);

  start.addEventListener("click", startWorkflow);
  approve.addEventListener("click", approveWorkflow);
  stop.addEventListener("click", stopWorkflow);
}

function renderWorkflowState(snapshot) {
  workflowSnapshot = snapshot || null;

  ensureWorkflowControls();

  const currentEl = $("workflowCurrentStep");

  if (!currentEl) return;

  if (!snapshot) {
    currentEl.textContent = "Workflow not started.";
    return;
  }

  if (snapshot.batch_running) {
    const step = snapshot.current || {};

    currentEl.textContent =
      "BATCH RUNNING\n" +
      `Group: ${step.group_number || "—"}\n` +
      `Account: @${step.account || "—"}\n` +
      `Messages: ${(step.messages || []).length}\n` +
      `Completed steps: ${snapshot.completed_steps || 0} / ${snapshot.total_steps || 0}`;
  } else if (snapshot.active && snapshot.current) {
    const step = snapshot.current;

    currentEl.textContent =
      "WAITING FOR YOUR APPROVAL\n" +
      `Next group: ${step.group_number}\n` +
      `Group name: ${step.group_name || "—"}\n` +
      `Thread ID: ${step.thread_id || "—"}\n` +
      `Account: @${step.account}\n` +
      `Messages in batch: ${(step.messages || []).length}\n` +
      `Progress: ${snapshot.completed_steps || 0} / ${snapshot.total_steps || 0}`;
  } else {
    currentEl.textContent =
      "WORKFLOW INACTIVE\n" +
      `${snapshot.last_result || "Prepare a rotation to begin."}`;
  }

  status(
    "workflowControlStatus",
    snapshot.last_result || "Ready."
  );

  const start = $("workflowStartBtn");
  const approve = $("workflowApproveBtn");
  const stop = $("workflowStopBtn");

  if (start) {
    start.disabled = Boolean(
      snapshot.active || snapshot.batch_running
    );
  }

  if (approve) {
    approve.disabled = !snapshot.active || snapshot.batch_running;
  }

  if (stop) {
    stop.disabled = !snapshot.active && !snapshot.batch_running;
  }
}

async function startWorkflow() {
  if (!(await saveGroups())) return;

  const button = $("workflowStartBtn");

  if (button) button.disabled = true;

  try {
    const result = await api("/api/workflow/start", {});

    renderWorkflowState(result.workflow);

    status(
      "workflowControlStatus",
      "Rotation prepared. Review the next account/group and approve its batch."
    );

  } catch (err) {
    status("workflowControlStatus", err.message);

  } finally {
    if (button) button.disabled = false;
  }
}

async function approveWorkflow() {
  const button = $("workflowApproveBtn");

  if (button) button.disabled = true;

  try {
    await api("/api/workflow/approve", {});

    status(
      "workflowControlStatus",
      "Batch approved. Check the live logs for progress."
    );

    await refreshState();

  } catch (err) {
    status("workflowControlStatus", err.message);

  } finally {
    if (button) button.disabled = false;
  }
}

async function stopWorkflow() {
  if (!window.confirm("Stop the guided rotation?")) {
    return;
  }

  const button = $("workflowStopBtn");

  if (button) button.disabled = true;

  try {
    await api("/api/workflow/stop", {});

    status(
      "workflowControlStatus",
      "Stop requested."
    );

    await refreshState();

  } catch (err) {
    status("workflowControlStatus", err.message);

  } finally {
    if (button) button.disabled = false;
  }
}

/* =========================================
   ACCOUNTS
========================================= */

function renderAccounts() {
  const connected = $("connectedAccounts");

  if (connected) {
    connected.textContent = accounts.length
      ? `Connected: ${accounts.map(a => "@" + a).join(", ")}`
      : "No connected accounts.";
  }

  const accountStatus = $("accountStatus");

  if (accountStatus) {
    accountStatus.textContent = String(accounts.length);
  }

  refreshAccountOptions();
}

function refreshAccountOptions() {
  document.querySelectorAll(".group-account").forEach(input => {
    const account = input.value;

    if (!accounts.includes(account)) {
      input.checked = false;
    }

    input.disabled = !accounts.includes(input.value);
  });
}

/* =========================================
   GROUP CONFIGURATION
========================================= */

function renderGroups() {
  const root = $("groupRows");

  if (!root) return;

  root.replaceChildren();

  groups.forEach((group, index) => {
    const card = make("div", {
      class: "group-card",
      "data-id": group.id
    });

    const heading = make("div", {
      class: "button-row"
    });

    heading.append(
      make(
        "h3",
        {},
        `GROUP CONFIGURATION ${index + 1}`
      )
    );

    const remove = make(
      "button",
      {
        class: "btn danger remove-group",
        type: "button"
      },
      "REMOVE"
    );

    remove.addEventListener("click", () => {
      groups = groups.filter(g => g.id !== group.id);

      renderGroups();
      refreshPlannerGroups();
      renderWorkflow();
    });

    heading.append(remove);
    card.append(heading);

    card.append(
      make("label", {}, "ASSIGNED INSTAGRAM ACCOUNTS")
    );

    const accountBox = make("div", {
      class: "group-account-list"
    });

    accountBox.style.display = "flex";
    accountBox.style.flexWrap = "wrap";
    accountBox.style.gap = "12px";
    accountBox.style.margin = "8px 0 16px";

    const assigned = groupAccounts(group);

    accounts.forEach(accountName => {
      const label = make("label", {
        class: "account-checkbox-label"
      });

      label.style.display = "inline-flex";
      label.style.alignItems = "center";
      label.style.gap = "6px";

      const checkbox = make("input", {
        type: "checkbox",
        class: "group-account",
        value: accountName
      });

      checkbox.checked = assigned.includes(accountName);

      label.append(
        checkbox,
        document.createTextNode("@" + accountName)
      );

      accountBox.append(label);
    });

    if (!accounts.length) {
      accountBox.append(
        make("p", {}, "Connect an account before assigning it.")
      );
    }

    card.append(accountBox);

    const fields = [
      [
        "GROUP THREAD ID",
        "thread_id",
        "text",
        "Enter group thread ID"
      ],
      [
        "LOCKED GROUP NAME",
        "locked_name",
        "text",
        "Enter expected group name"
      ],
      [
        "NAME CHECK INTERVAL (5–300 SEC)",
        "interval",
        "number",
        "15"
      ]
    ];

    const inputs = {};

    fields.forEach(([label, key, type, placeholder]) => {
      card.append(make("label", {}, label));

      const input = make("input", {
        type,
        class: `group-${key}`,
        placeholder
      });

      input.value = group[key] ?? (
        key === "interval" ? 15 : ""
      );

      if (key === "interval") {
        input.min = "5";
        input.max = "300";
      }

      inputs[key] = input;
      card.append(input);
    });

    const statuses = group.account_statuses || {};

    const statusLines = assigned.map(account => {
      const accountStatus = statuses[account] || {};

      return (
        `@${account}: ` +
        `Monitor ${accountStatus.monitor_running ? "ON" : "OFF"}`
      );
    });

    card.append(
      make(
        "p",
        { class: "group-meta" },
        `Current name: ${group.current_name || "—"} · ` +
        `Monitor: ${group.monitor_running ? "ON" : "OFF"} · ` +
        `Last checked: ${group.last_checked || "—"}`
      )
    );

    if (statusLines.length) {
      card.append(
        make(
          "p",
          { class: "group-account-status" },
          statusLines.join(" | ")
        )
      );
    }

    card._read = () => {
      const latest = groups.find(g => g.id === group.id) || group;

      const selectedAccounts = [
        ...accountBox.querySelectorAll(
          ".group-account:checked"
        )
      ].map(input => input.value);

      const existingPlans = latest.account_plans || {};

      const accountPlans = {};

      selectedAccounts.forEach(account => {
        accountPlans[account] = getAccountPlan(
          latest,
          account
        );
      });

      return {
        id: group.id,
        accounts: selectedAccounts,

        // Legacy-compatible primary account.
        account: selectedAccounts[0] || "",

        thread_id: inputs.thread_id.value.trim(),
        locked_name: inputs.locked_name.value.trim(),
        interval: Number(inputs.interval.value),

        messages: latest.messages || [],
        message_type: latest.message_type || "sequential",
        min_delay: latest.min_delay || 6,
        max_delay: latest.max_delay || 7,

        account_plans: {
          ...existingPlans,
          ...accountPlans
        }
      };
    };

    root.append(card);
  });

  refreshAccountOptions();
  refreshPlannerGroups();
  renderWorkflow();

  const count = $("groupCount");

  if (count) {
    count.textContent = String(groups.length);
  }
}

function readGroupCards() {
  return [
    ...document.querySelectorAll(".group-card")
  ].map(card => card._read());
}

function refreshPlannerGroups() {
  const select = $("planGroup");

  if (!select) return;

  const current = select.value;

  select.replaceChildren();

  if (!groups.length) {
    select.append(
      make(
        "option",
        { value: "" },
        "Save a group configuration first"
      )
    );
  }

  groups.forEach(group => {
    const assigned = groupAccounts(group);

    const label =
      `${assigned.map(a => "@" + a).join(", ") || "Unassigned"}` +
      ` · ${group.thread_id || "New group"}`;

    select.append(
      make(
        "option",
        { value: group.id },
        label
      )
    );
  });

  if (groups.some(g => g.id === current)) {
    select.value = current;
  } else if (groups.length) {
    select.value = groups[0].id;
  }

  loadPlannerForSelected();
}

function addGroup() {
  groups.push({
    id: `local-${Date.now()}-${Math.random().toString(16).slice(2)}`,
    account: accounts[0] || "",
    accounts: accounts.length ? [accounts[0]] : [],
    thread_id: "",
    locked_name: "",
    interval: 15,
    messages: [],
    message_type: "sequential",
    min_delay: 6,
    max_delay: 7,
    account_plans: {},
    account_statuses: {},
    current_name: "—",
    monitor_running: false,
    last_checked: "—"
  });

  renderGroups();
}

async function saveGroups() {
  const data = readGroupCards();

  if (!data.length) {
    status("groupStatus", "Add at least one group.");
    return false;
  }

  for (const group of data) {
    if (
      !group.accounts.length ||
      !group.thread_id ||
      !group.locked_name
    ) {
      status(
        "groupStatus",
        "Every group needs at least one assigned account, a thread ID, and a locked name."
      );

      return false;
    }

    if (
      !Number.isInteger(group.interval) ||
      group.interval < 5 ||
      group.interval > 300
    ) {
      status(
        "groupStatus",
        "Name-check interval must be 5–300 seconds."
      );

      return false;
    }
  }

  try {
    const result = await api("/api/groups", {
      groups: data
    });

    groups = result.groups || [];

    renderGroups();

    status(
      "groupStatus",
      `${groups.length} group configuration(s) saved.`
    );

    return true;

  } catch (err) {
    status("groupStatus", err.message);
    return false;
  }
}

/* =========================================
   MESSAGE PLANNER
========================================= */

function loadPlannerForSelected() {
  const group = selectedGroup();

  if (!group) {
    if ($("messages")) $("messages").value = "";

    status(
      "messagePreview",
      "Choose a group and enter messages."
    );

    return;
  }

  $("messages").value = (group.messages || []).join("\n");
  $("messageType").value = group.message_type || "sequential";
  $("minDelay").value = group.min_delay || 6;
  $("maxDelay").value = group.max_delay || 7;

  previewMessages();
}

function previewMessages() {
  if (!$("messages") || !$("messageType")) return;

  let messages = splitMessages($("messages").value);

  if ($("messageType").value === "random") {
    messages = [...messages];

    for (let i = messages.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));

      [messages[i], messages[j]] =
        [messages[j], messages[i]];
    }
  }

  $("messagePreview").textContent = messages.length
    ? messages.map((message, index) =>
        `${index + 1}. ${message}`
      ).join("\n")
    : "Enter messages to preview.";
}

async function savePlanner() {
  const group = selectedGroup();

  if (!group) {
    status("plannerStatus", "Select a saved group first.");
    return false;
  }

  const messages = splitMessages($("messages").value);

  const min = Number($("minDelay").value);
  const max = Number($("maxDelay").value);

  if (
    !Number.isInteger(min) ||
    !Number.isInteger(max) ||
    min < 1 ||
    max > 3600 ||
    min > max
  ) {
    status(
      "plannerStatus",
      "Preparation gap must be between 1 and 3600 seconds, minimum first."
    );

    return false;
  }

  group.messages = messages;
  group.message_type = $("messageType").value;
  group.min_delay = min;
  group.max_delay = max;

  // The same saved batch plan is assigned to every
  // selected account for this logical group.
  group.account_plans = {};

  groupAccounts(group).forEach(account => {
    group.account_plans[account] = {
      messages: [...messages],
      min_delay: min,
      max_delay: max
    };
  });

  const saved = await saveGroups();

  if (saved) {
    status(
      "plannerStatus",
      `${messages.length} message(s) saved for this group and its assigned accounts.`
    );

    renderWorkflow();

    return true;
  }

  return false;
}

async function copyMessages() {
  const messages = splitMessages($("messages").value);

  if (!messages.length) {
    status("plannerStatus", "No messages to copy.");
    return;
  }

  try {
    await navigator.clipboard.writeText(
      messages.join("\n")
    );

    status("plannerStatus", "Messages copied to clipboard.");

  } catch {
    status(
      "plannerStatus",
      "Clipboard access failed. Check browser permissions."
    );
  }
}

/* =========================================
   WORKFLOW PREVIEW
========================================= */

function renderWorkflow() {
  const preview = $("workflowPreview");

  if (!preview) return;

  if (!groups.length) {
    preview.textContent =
      "Save your group configurations to view the rotation order.";

    return;
  }

  const lines = [];

  groups.forEach((group, index) => {
    const assigned = groupAccounts(group);

    lines.push(
      `GROUP ${index + 1}: ${group.thread_id || "Thread ID pending"}`
    );

    lines.push(
      `Group name: ${group.locked_name || "Name not set"}`
    );

    if (!assigned.length) {
      lines.push("  No accounts assigned.");
    }

    assigned.forEach(account => {
      const plan = getAccountPlan(group, account);

      lines.push(
        `  → @${account}: ${plan.messages.length} planned message(s)`
      );
    });

    lines.push("");
  });

  lines.push(
    "Rotation order: Group 1 accounts → Group 2 accounts → next group."
  );

  lines.push(
    "Each account/group batch requires manual approval."
  );

  lines.push(
    "The group name is checked after each completed batch."
  );

  preview.textContent = lines.join("\n");
}

/* =========================================
   CONNECT SESSIONS
========================================= */

async function connectSessions() {
  const raw = $("sessionIds").value.trim();

  if (!raw) {
    status(
      "loginStatus",
      "Paste one or more comma-separated session IDs."
    );

    return;
  }

  const button = $("loginBtn");

  button.disabled = true;

  status("loginStatus", "Connecting sessions…");

  try {
    const result = await api(
      "/api/sessions/login",
      {
        session_ids: raw
          .split(",")
          .map(x => x.trim())
          .filter(Boolean)
      }
    );

    accounts = [
      ...new Set([
        ...accounts,
        ...(result.connected || [])
      ])
    ];

    $("sessionIds").value = "";

    renderAccounts();
    renderGroups();

    status(
      "loginStatus",
      `${(result.connected || []).length} account(s) connected.` +
      `${(result.failed || []).length ? " Some sessions failed; check logs." : ""}`
    );

    await refreshState();

  } catch (err) {
    status("loginStatus", err.message);

  } finally {
    button.disabled = false;
  }
}

async function logoutAll() {
  if (!window.confirm(
    "Disconnect all connected accounts and stop their monitors?"
  )) {
    return;
  }

  try {
    await api("/api/sessions/logout", {});

    accounts = [];

    renderAccounts();

    groups.forEach(group => {
      group.monitor_running = false;
    });

    renderGroups();

    status("loginStatus", "All accounts disconnected.");

    await refreshState();

  } catch (err) {
    status("loginStatus", err.message);
  }
}

/* =========================================
   EXISTING REPEAT SENDER
========================================= */

async function startSender() {
  const group = selectedGroup();

  if (!group) {
    status(
      "senderStatus",
      "Select a saved group first."
    );

    return;
  }

  if (!(await savePlanner())) return;

  try {
    await api("/api/send/start", {
      group_id: group.id
    });

    status(
      "senderStatus",
      "Repeat sender running for the selected group. Press STOP to end it."
    );

    await refreshState();

  } catch (err) {
    status("senderStatus", err.message);
  }
}

async function stopSender() {
  try {
    await api("/api/send/stop", {});

    status(
      "senderStatus",
      "Sender stop requested."
    );

    await refreshState();

  } catch (err) {
    status("senderStatus", err.message);
  }
}

/* =========================================
   GROUP MONITORS
========================================= */

async function startMonitors() {
  if (!(await saveGroups())) return;

  try {
    const result = await api(
      "/api/monitor/start",
      {}
    );

    status(
      "monitorControlStatus",
      `${result.started} monitor(s) started.`
    );

    await refreshState();

  } catch (err) {
    status("monitorControlStatus", err.message);
  }
}

async function stopMonitors() {
  try {
    await api("/api/monitor/stop", {});

    status(
      "monitorControlStatus",
      "All monitors stopped."
    );

    await refreshState();

  } catch (err) {
    status("monitorControlStatus", err.message);
  }
}

/* =========================================
   LIVE LOGS
========================================= */

function renderLogs(entries) {
  const root = $("liveLogs");

  if (!root) return;

  root.replaceChildren();

  if (!entries?.length) {
    root.append(
      make("p", {}, "Waiting for activity...")
    );

    return;
  }

  entries.forEach(entry => {
    const line = make(
      "p",
      {
        class: `log-entry ${entry.level || "INFO"}`
      },
      `[${entry.time || "--:--:--"}] ${entry.message || ""}`
    );

    root.append(line);
  });

  root.scrollTop = root.scrollHeight;
}

async function clearLogs() {
  try {
    await api("/api/logs/clear", {});

    lastLogSignature = "";

    renderLogs([]);

  } catch (err) {
    console.error(err);
  }
}

/* =========================================
   DASHBOARD STATE REFRESH
========================================= */

async function refreshState() {
  if (refreshBusy) return;

  refreshBusy = true;

  try {
    const result = await api("/api/state");

    accounts = result.accounts || [];

    if (Array.isArray(result.groups)) {
      groups = result.groups;
    }

    renderAccounts();

    const active = (result.groups || [])
      .filter(group => group.monitor_running)
      .length;

    if ($("monitorStatus")) {
      $("monitorStatus").textContent =
        active ? "ON" : "OFF";
    }

    if ($("runningCount")) {
      $("runningCount").textContent = String(active);
    }

    status(
      "senderStatus",
      result.sender_running
        ? "Sender running for the selected group. Press STOP to end it."
        : "Sender idle."
    );

    if ($("groupCount")) {
      $("groupCount").textContent =
        String((result.groups || []).length);
    }

    const signature = JSON.stringify(result.logs || []);

    if (signature !== lastLogSignature) {
      renderLogs(result.logs || []);
      lastLogSignature = signature;
    }

    const workflow = result.workflow || null;

    if (workflow) {
      renderWorkflowState(workflow);
    }

    renderGroups();

  } catch (err) {
    console.error("Refresh failed:", err);

  } finally {
    refreshBusy = false;
  }
}

/* =========================================
   INITIALIZE DASHBOARD
========================================= */

function init() {
  ensureWorkflowControls();

  $("loginBtn")?.addEventListener(
    "click",
    connectSessions
  );

  $("logoutBtn")?.addEventListener(
    "click",
    logoutAll
  );

  $("addGroupBtn")?.addEventListener(
    "click",
    addGroup
  );

  $("saveGroupsBtn")?.addEventListener(
    "click",
    saveGroups
  );

  $("planGroup")?.addEventListener(
    "change",
    loadPlannerForSelected
  );

  $("messages")?.addEventListener(
    "input",
    previewMessages
  );

  $("messageType")?.addEventListener(
    "change",
    previewMessages
  );

  $("previewBtn")?.addEventListener(
    "click",
    previewMessages
  );

  $("copyBtn")?.addEventListener(
    "click",
    copyMessages
  );

  $("savePlannerBtn")?.addEventListener(
    "click",
    savePlanner
  );

  $("sendStartBtn")?.addEventListener(
    "click",
    startSender
  );

  $("sendStopBtn")?.addEventListener(
    "click",
    stopSender
  );

  $("startBtn")?.addEventListener(
    "click",
    startMonitors
  );

  $("stopBtn")?.addEventListener(
    "click",
    stopMonitors
  );

  $("clearLogsBtn")?.addEventListener(
    "click",
    clearLogs
  );

  refreshState().then(async () => {
    try {
      const result = await api("/api/groups");

      groups = result.groups || [];

      renderGroups();

      if (result.workflow) {
        renderWorkflowState(result.workflow);
      }

    } catch (err) {
      console.error("Group loading failed:", err);
    }
  });

  // Keep the existing dashboard refresh behavior.
  setInterval(refreshState, 2500);
}

document.addEventListener(
  "DOMContentLoaded",
  init
);
