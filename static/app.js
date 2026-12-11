
"use strict";

const $ = id => document.getElementById(id);

let accounts = [];
let groups = [];
let lastLogSignature = "";
let refreshBusy = false;

async function api(url, data) {
  const options = {
    method: data === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json" }
  };

  if (data !== undefined) options.body = JSON.stringify(data);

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
  return value.split(/[\n,]+/).map(x => x.trim()).filter(Boolean);
}

function selectedGroup() {
  return groups.find(g => g.id === $("planGroup").value);
}

function make(tag, attrs = {}, text = "") {
  const el = document.createElement(tag);

  Object.entries(attrs).forEach(([k, v]) => {
    el.setAttribute(k, v);
  });

  if (text) el.textContent = text;

  return el;
}

function renderAccounts() {
  $("connectedAccounts").textContent = accounts.length
    ? `Connected: ${accounts.map(a => "@" + a).join(", ")}`
    : "No connected accounts.";

  $("accountStatus").textContent = String(accounts.length);

  refreshAccountOptions();
}

function refreshAccountOptions() {
  document.querySelectorAll(".group-account").forEach(select => {
    const current = select.value;
    select.replaceChildren();

    if (!accounts.length) {
      select.append(
        make("option", { value: "" }, "Connect an account first")
      );
    }

    accounts.forEach(account => {
      select.append(
        make("option", { value: account }, "@" + account)
      );
    });

    if (accounts.includes(current)) {
      select.value = current;
    }
  });
}

function renderGroups() {
  const root = $("groupRows");
  root.replaceChildren();

  groups.forEach((group, index) => {
    const card = make("div", {
      class: "group-card",
      "data-id": group.id
    });

    const heading = make("div", { class: "button-row" });

    heading.append(
      make("h3", {}, `GROUP CONFIGURATION ${index + 1}`)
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
      make("label", {}, "ASSIGNED INSTAGRAM ACCOUNT")
    );

    const account = make("select", {
      class: "group-account"
    });

    if (!accounts.length) {
      account.append(
        make("option", { value: "" }, "Connect an account first")
      );
    }

    accounts.forEach(a => {
      account.append(
        make("option", { value: a }, "@" + a)
      );
    });

    account.value = group.account || (accounts[0] || "");
    card.append(account);

    const fields = [
      ["GROUP THREAD ID", "thread_id", "text", "Enter group thread ID"],
      ["LOCKED GROUP NAME", "locked_name", "text", "Enter expected group name"],
      ["NAME CHECK INTERVAL (5–300 SEC)", "interval", "number", "15"]
    ];

    const inputs = {};

    fields.forEach(([label, key, type, placeholder]) => {
      card.append(make("label", {}, label));

      const input = make("input", {
        type,
        class: `group-${key}`,
        placeholder
      });

      input.value = group[key] ?? (key === "interval" ? 15 : "");

      if (key === "interval") {
        input.min = "5";
        input.max = "300";
      }

      inputs[key] = input;
      card.append(input);
    });

    const meta = make(
      "p",
      { class: "group-meta" },
      `Current name: ${group.current_name || "—"} · Monitor: ${group.monitor_running ? "ON" : "OFF"} · Last checked: ${group.last_checked || "—"}`
    );

    card.append(meta);

    card._read = () => {
      const latest = groups.find(g => g.id === group.id) || group;

      return {
        id: group.id,
        account: account.value,
        thread_id: inputs.thread_id.value.trim(),
        locked_name: inputs.locked_name.value.trim(),
        interval: Number(inputs.interval.value),
        messages: latest.messages || [],
        message_type: latest.message_type || "sequential",
        min_delay: latest.min_delay || 6,
        max_delay: latest.max_delay || 7
      };
    };

    root.append(card);
  });

  refreshAccountOptions();
  refreshPlannerGroups();
  renderWorkflow();

  $("groupCount").textContent = String(groups.length);
}

function readGroupCards() {
  return [...document.querySelectorAll(".group-card")]
    .map(card => card._read());
}

function refreshPlannerGroups() {
  const select = $("planGroup");
  const current = select.value;

  select.replaceChildren();

  if (!groups.length) {
    select.append(
      make("option", { value: "" }, "Save a group configuration first")
    );
  }

  groups.forEach(g => {
    const label = `${g.account || "Unassigned"} · ${g.thread_id || "New group"}`;

    select.append(
      make("option", { value: g.id }, label)
    );
  });

  if (groups.some(g => g.id === current)) {
    select.value = current;
  } else if (groups.length) {
    select.value = groups[0].id;
  }

  loadPlannerForSelected();
}

function loadPlannerForSelected() {
  const group = selectedGroup();

  if (!group) {
    $("messages").value = "";
    $("messagePreview").textContent =
      "Choose a group and enter messages.";
    return;
  }

  $("messages").value = (group.messages || []).join("\n");
  $("messageType").value = group.message_type || "sequential";
  $("minDelay").value = group.min_delay || 6;
  $("maxDelay").value = group.max_delay || 7;

  previewMessages();
}

function renderWorkflow() {
  if (!groups.length) {
    $("workflowPreview").textContent =
      "Save your session/group rows to view the order.";
    return;
  }

  const lines = [];

  groups.forEach((g, i) => {
    const messages = (g.messages || []).length;

    lines.push(
      `${i + 1}. ${g.account || "Unassigned account"} → ${g.thread_id || "Thread ID pending"} | ${messages} planned message(s) | ${g.locked_name || "Name not set"}`
    );
  });

  lines.push(
    "\nCycle order: configuration 1 → 2 → 3 → … → back to 1."
  );

  lines.push(
    "Monitoring runs independently for each row. The repeat sender operates on one selected group at a time."
  );

  $("workflowPreview").textContent = lines.join("\n");
}

// -------------------------------------
// CONNECT SESSIONS
// -------------------------------------

async function connectSessions() {
  const raw = $("sessionIds").value.trim();

  if (!raw) {
    status("loginStatus", "Paste one or more comma-separated session IDs.");
    return;
  }

  const button = $("loginBtn");
  button.disabled = true;

  status("loginStatus", "Connecting sessions…");

  try {
    const result = await api("/api/sessions/login", {
      session_ids: raw.split(",").map(x => x.trim()).filter(Boolean)
    });

    accounts = [
      ...new Set([...accounts, ...(result.connected || [])])
    ];

    $("sessionIds").value = "";

    renderAccounts();
    renderGroups();

    status(
      "loginStatus",
      `${(result.connected || []).length} account(s) connected.${(result.failed || []).length ? " Some sessions failed; check logs." : ""}`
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
  )) return;

  try {
    await api("/api/sessions/logout", {});

    accounts = [];

    renderAccounts();

    groups.forEach(g => {
      g.monitor_running = false;
    });

    renderGroups();

    status("loginStatus", "All accounts disconnected.");

    await refreshState();

  } catch (err) {
    status("loginStatus", err.message);
  }
}

// -------------------------------------
// ADD AND SAVE GROUPS
// -------------------------------------

function addGroup() {
  groups.push({
    id: `local-${Date.now()}-${Math.random().toString(16).slice(2)}`,
    account: accounts[0] || "",
    thread_id: "",
    locked_name: "",
    interval: 15,
    messages: [],
    message_type: "sequential",
    min_delay: 6,
    max_delay: 7,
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

  for (const g of data) {
    if (!g.account || !g.thread_id || !g.locked_name) {
      status(
        "groupStatus",
        "Every group needs an account, thread ID, and locked name."
      );
      return false;
    }

    if (
      !Number.isInteger(g.interval) ||
      g.interval < 5 ||
      g.interval > 300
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
      `${groups.length} session/group configuration(s) saved.`
    );

    return true;

  } catch (err) {
    status("groupStatus", err.message);
    return false;
  }
}

// -------------------------------------
// MESSAGE PREVIEW AND PLANNER
// -------------------------------------

function previewMessages() {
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
    ? messages.map((m, i) => `${i + 1}. ${m}`).join("\n")
    : "Enter messages to preview.";
}

async function savePlanner() {
  const group = selectedGroup();

  if (!group) {
    status("plannerStatus", "Select a saved group first.");
    return;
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
    return;
  }

  group.messages = messages;
  group.message_type = $("messageType").value;
  group.min_delay = min;
  group.max_delay = max;

  const saved = await saveGroups();

  if (saved) {
    status(
      "plannerStatus",
      `${messages.length} message(s) saved to this group.`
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
    await navigator.clipboard.writeText(messages.join("\n"));

    status("plannerStatus", "Messages copied to clipboard.");

  } catch {
    status(
      "plannerStatus",
      "Clipboard access failed. Check browser permissions."
    );
  }
}

// -------------------------------------
// REPEAT SENDER
// -------------------------------------

async function startSender() {
  const group = selectedGroup();

  if (!group) {
    status(
      "senderStatus",
      "Select a saved session/group first."
    );
    return;
  }

  if (!(await savePlanner())) return;

  try {
    await saveGroups();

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

    status("senderStatus", "Sender stop requested.");

    await refreshState();

  } catch (err) {
    status("senderStatus", err.message);
  }
}

// -------------------------------------
// GROUP MONITORS
// -------------------------------------

async function startMonitors() {
  if (!(await saveGroups())) return;

  try {
    const result = await api("/api/monitor/start", {});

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

// -------------------------------------
// LIVE LOGS
// -------------------------------------

function renderLogs(entries) {
  const root = $("liveLogs");
  root.replaceChildren();

  if (!entries?.length) {
    root.append(make("p", {}, "Waiting for activity..."));
    return;
  }

  entries.forEach(entry => {
    const line = make(
      "p",
      { class: `log-entry ${entry.level || "INFO"}` },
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

// -------------------------------------
// REFRESH DASHBOARD STATE
// -------------------------------------

async function refreshState() {
  if (refreshBusy) return;

  refreshBusy = true;

  try {
    const result = await api("/api/state");

    accounts = result.accounts || [];

    if (
      !groups.length ||
      groups.every(g => String(g.id).startsWith("local-"))
    ) {
      groups = result.groups || [];

    } else if (result.groups) {
      groups = result.groups;
    }

    renderAccounts();

    const active = (result.groups || [])
      .filter(g => g.monitor_running).length;

    $("monitorStatus").textContent = active ? "ON" : "OFF";
    $("runningCount").textContent = String(active);

    status(
      "senderStatus",
      result.sender_running
        ? "Sender running for the selected group. Press STOP to end it."
        : "Sender idle."
    );

    $("groupCount").textContent =
      String((result.groups || []).length);

    const signature = JSON.stringify(result.logs || []);

    if (signature !== lastLogSignature) {
      renderLogs(result.logs || []);
      lastLogSignature = signature;
    }

    const currentIds = new Set(
      (result.groups || []).map(g => g.id)
    );

    if (
      groups.length !== currentIds.size ||
      groups.some(g => !currentIds.has(g.id))
    ) {
      renderGroups();
    }

  } catch (err) {
    console.error("Refresh failed:", err);

  } finally {
    refreshBusy = false;
  }
}

// -------------------------------------
// INITIALIZE DASHBOARD
// -------------------------------------

function init() {
  $("loginBtn").addEventListener("click", connectSessions);
  $("logoutBtn").addEventListener("click", logoutAll);

  $("addGroupBtn").addEventListener("click", addGroup);
  $("saveGroupsBtn").addEventListener("click", saveGroups);

  $("planGroup").addEventListener(
    "change",
    loadPlannerForSelected
  );

  $("messages").addEventListener(
    "input",
    previewMessages
  );

  $("messageType").addEventListener(
    "change",
    previewMessages
  );

  $("previewBtn").addEventListener(
    "click",
    previewMessages
  );

  $("copyBtn").addEventListener(
    "click",
    copyMessages
  );

  $("savePlannerBtn").addEventListener(
    "click",
    savePlanner
  );

  $("sendStartBtn").addEventListener(
    "click",
    startSender
  );

  $("sendStopBtn").addEventListener(
    "click",
    stopSender
  );

  $("startBtn").addEventListener(
    "click",
    startMonitors
  );

  $("stopBtn").addEventListener(
    "click",
    stopMonitors
  );

  $("clearLogsBtn").addEventListener(
    "click",
    clearLogs
  );

  refreshState().then(async () => {
    try {
      const result = await api("/api/groups");

      groups = result.groups || [];

      renderGroups();

    } catch (err) {
      console.error(err);
    }
  });

  setInterval(refreshState, 2500);
}

document.addEventListener("DOMContentLoaded", init);
