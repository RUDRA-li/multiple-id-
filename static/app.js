
/*
 * GROUP LOCKER
 * File: static/app.js
 */

(() => {
  "use strict";

  const API = {
    login: "/api/login",
    logout: "/api/logout",
    sessions: "/api/sessions",
    groups: "/api/groups",
    state: "/api/state",
    planner: "/api/planner",
    config: "/api/config",
    start: "/api/start",
    stop: "/api/stop",
    monitorStop: "/api/monitor/stop",
    senderStop: "/api/send/stop",
    clearLogs: "/api/logs/clear"
  };

  const $ = id => document.getElementById(id);

  let sessions = [];
  let groups = [];
  let selectedGroupId = "";
  let selectedSessionId = "";
  let latestState = null;
  let polling = false;
  let initialized = false;

  const normalize = value =>
    String(value ?? "").trim();

  // ----------------------------------------------------------
  // API HELPERS
  // ----------------------------------------------------------

  async function api(url, method = "GET", body) {
    const options = {
      method,
      cache: "no-store",
      headers: {
        Accept: "application/json"
      }
    };

    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }

    const response = await fetch(url, options);
    const raw = await response.text();

    let data;

    try {
      data = raw ? JSON.parse(raw) : {};
    } catch {
      throw new Error(
        `Server returned an invalid response (${response.status}).`
      );
    }

    if (!response.ok || data.ok === false) {
      throw new Error(
        data.error || `Request failed (${response.status}).`
      );
    }

    return data;
  }

  function showStatus(id, message, error = false) {
    const element = $(id);

    if (!element) return;

    element.textContent = message;
    element.classList.toggle("error", error);
    element.classList.toggle("success", !error);
  }

  function setBusy(button, busy, busyText = "PLEASE WAIT...") {
    if (!button) return;

    if (busy) {
      if (!button.dataset.originalText) {
        button.dataset.originalText = button.textContent;
      }

      button.disabled = true;
      button.textContent = busyText;
    } else {
      button.disabled = false;

      if (button.dataset.originalText) {
        button.textContent = button.dataset.originalText;
        delete button.dataset.originalText;
      }
    }
  }

  function escapeHTML(value) {
    return String(value ?? "").replace(
      /[&<>"']/g,
      char => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#039;"
      })[char]
    );
  }

  function selectedGroup() {
    return groups.find(
      group => group.id === selectedGroupId
    ) || null;
  }

  function selectedSession() {
    return sessions.find(
      session => session.id === selectedSessionId
    ) || null;
  }

  // ----------------------------------------------------------
  // SESSION MANAGEMENT
  // ----------------------------------------------------------

  async function loadSessions() {
    const result = await api(API.sessions);

    sessions = Array.isArray(result.sessions)
      ? result.sessions
      : [];

    renderSessions();
    updateSessionSelectors();
  }

  function renderSessions() {
    const container = $("sessionList");

    if (!container) return;

    if (!sessions.length) {
      container.textContent = "No Instagram accounts added yet.";
      return;
    }

    container.replaceChildren();

    sessions.forEach(session => {
      const card = document.createElement("div");
      card.className = "session-card";

      const details = document.createElement("div");

      const name = document.createElement("strong");
      name.textContent = session.name;

      const status = document.createElement("span");
      status.textContent = session.connected
        ? "CONNECTED"
        : "SAVED";

      status.className = session.connected
        ? "status-connected"
        : "status-disconnected";

      details.append(name, status);

      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "Remove";
      remove.className = "danger";

      remove.addEventListener("click", () => {
        removeSession(session.id, remove);
      });

      card.append(details, remove);
      container.appendChild(card);
    });
  }

  function updateSessionSelectors() {
    const selectors = [
      $("groupSession")
    ].filter(Boolean);

    selectors.forEach(select => {
      const previous = select.value;

      select.replaceChildren();

      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "Select Instagram account";

      select.appendChild(placeholder);

      sessions.forEach(session => {
        const option = document.createElement("option");
        option.value = session.id;
        option.textContent = session.name;

        select.appendChild(option);
      });

      if (sessions.some(item => item.id === previous)) {
        select.value = previous;
      } else if (selectedSessionId) {
        select.value = selectedSessionId;
      }
    });
  }

  async function addSession() {
    const name = normalize($("sessionName")?.value);
    const sessionid = normalize($("sessionId")?.value);
    const button = $("addSessionBtn");

    if (!sessionid) {
      showStatus(
        "sessionStatus",
        "Enter your Instagram session ID.",
        true
      );
      return;
    }

    setBusy(button, true, "CONNECTING...");

    try {
      const result = await api(API.sessions, "POST", {
        name,
        sessionid
      });

      if ($("sessionId")) {
        $("sessionId").value = "";
      }

      if ($("sessionName")) {
        $("sessionName").value = "";
      }

      selectedSessionId = result.session.id;

      await loadSessions();

      showStatus(
        "sessionStatus",
        "Instagram account connected successfully."
      );

      await refreshState();

    } catch (error) {
      showStatus(
        "sessionStatus",
        error.message,
        true
      );
    } finally {
      setBusy(button, false);
    }
  }

  async function removeSession(id, button) {
    if (!confirm("Remove this saved Instagram account?")) {
      return;
    }

    setBusy(button, true, "REMOVING...");

    try {
      await api(
        `${API.sessions}/${encodeURIComponent(id)}`,
        "DELETE"
      );

      if (selectedSessionId === id) {
        selectedSessionId = "";
      }

      await loadSessions();
      await loadGroups();
      await refreshState();

      showStatus(
        "sessionStatus",
        "Account removed."
      );

    } catch (error) {
      showStatus(
        "sessionStatus",
        error.message,
        true
      );
    } finally {
      setBusy(button, false);
    }
  }

  async function loginLegacy() {
    const sessionid = normalize($("sessionId")?.value);
    const button = $("loginBtn");

    if (!sessionid) {
      showStatus(
        "sessionStatus",
        "Enter your Instagram session ID.",
        true
      );
      return;
    }

    setBusy(button, true, "CONNECTING...");

    try {
      const result = await api(API.login, "POST", {
        sessionid
      });

      if ($("sessionId")) {
        $("sessionId").value = "";
      }

      selectedSessionId = result.session_id || "";

      await loadSessions();
      await refreshState();

      showStatus(
        "sessionStatus",
        `Connected as @${result.account || "Instagram account"}.`
      );

    } catch (error) {
      showStatus(
        "sessionStatus",
        error.message,
        true
      );
    } finally {
      setBusy(button, false);
    }
  }

  async function logout() {
    const session = selectedSession();

    const button = $("logoutBtn");

    setBusy(button, true, "DISCONNECTING...");

    try {
      await api(API.logout, "POST", {
        session_id: session?.id || ""
      });

      await loadSessions();
      await refreshState();

      showStatus(
        "sessionStatus",
        "Local connection disconnected. Instagram session was not logged out."
      );

    } catch (error) {
      showStatus(
        "sessionStatus",
        error.message,
        true
      );
    } finally {
      setBusy(button, false);
    }
  }

  // ----------------------------------------------------------
  // GROUP MANAGEMENT
  // ----------------------------------------------------------

  async function loadGroups() {
    const result = await api(API.groups);

    groups = Array.isArray(result.groups)
      ? result.groups
      : [];

    if (!groups.some(group => group.id === selectedGroupId)) {
      selectedGroupId = groups[0]?.id || "";
    }

    renderGroups();
    updateGroupSelector();
    loadSelectedGroup();
  }

  function renderGroups() {
    const container = $("groupList");

    if (!container) return;

    if (!groups.length) {
      container.textContent = "No groups configured yet.";
      return;
    }

    container.replaceChildren();

    groups.forEach(group => {
      const card = document.createElement("div");

      card.className = "group-card";

      if (group.id === selectedGroupId) {
        card.classList.add("selected");
      }

      const info = document.createElement("div");

      const name = document.createElement("strong");
      name.textContent = group.name;

      const thread = document.createElement("span");
      thread.textContent = `Thread ID: ${group.thread_id}`;

      info.append(name, thread);

      const select = document.createElement("button");
      select.type = "button";
      select.textContent = "Select";

      select.addEventListener("click", () => {
        selectedGroupId = group.id;
        selectedSessionId = group.session_id;

        renderGroups();
        updateGroupSelector();
        updateSessionSelectors();
        loadSelectedGroup();
      });

      card.append(info, select);
      container.appendChild(card);
    });
  }

  function updateGroupSelector() {
    const select = $("selectedGroup");

    if (!select) return;

    const previous = selectedGroupId;

    select.replaceChildren();

    groups.forEach(group => {
      const option = document.createElement("option");
      option.value = group.id;
      option.textContent = group.name;

      select.appendChild(option);
    });

    if (groups.some(group => group.id === previous)) {
      select.value = previous;
    }
  }

  function loadSelectedGroup() {
    const group = selectedGroup();

    if (!group) {
      [
        "threadId",
        "lockedName",
        "minNameInterval",
        "maxNameInterval",
        "messages",
        "minDelay",
        "maxDelay"
      ].forEach(id => {
        if ($(id)) $(id).value = "";
      });

      if ($("currentName")) {
        $("currentName").textContent = "—";
      }

      return;
    }

    selectedSessionId = group.session_id;

    if ($("selectedGroup")) {
      $("selectedGroup").value = group.id;
    }

    if ($("groupSession")) {
      $("groupSession").value = group.session_id;
    }

    if ($("threadId")) {
      $("threadId").value = group.thread_id;
    }

    if ($("lockedName")) {
      $("lockedName").value = group.locked_name;
    }

    if ($("minNameInterval")) {
      $("minNameInterval").value = group.min_interval;
    }

    if ($("maxNameInterval")) {
      $("maxNameInterval").value = group.max_interval;
    }

    if ($("messages")) {
      $("messages").value = (group.messages || []).join("\n");
    }

    if ($("messageType")) {
      $("messageType").value = group.message_type || "sequential";
    }

    if ($("minDelay")) {
      $("minDelay").value = group.min_delay;
    }

    if ($("maxDelay")) {
      $("maxDelay").value = group.max_delay;
    }

    if ($("currentName")) {
      $("currentName").textContent =
        latestState?.current_name || "—";
    }

    updatePreview();
  }

  async function addGroup() {
    const body = getGroupForm();

    if (!body) return;

    const button = $("addGroupBtn");

    setBusy(button, true, "ADDING...");

    try {
      const result = await api(API.groups, "POST", {
        ...body,
        name: normalize($("groupName")?.value) || "New Group"
      });

      selectedGroupId = result.group.id;
      selectedSessionId = result.group.session_id;

      await loadGroups();

      showStatus(
        "groupStatus",
        "Group added successfully."
      );

    } catch (error) {
      showStatus(
        "groupStatus",
        error.message,
        true
      );
    } finally {
      setBusy(button, false);
    }
  }

  function getGroupForm() {
    const session_id = normalize($("groupSession")?.value);
    const thread_id = normalize($("threadId")?.value);
    const locked_name = normalize($("lockedName")?.value);

    const min_interval = Number(
      $("minNameInterval")?.value || 15
    );

    const max_interval = Number(
      $("maxNameInterval")?.value || min_interval
    );

    if (!session_id) {
      showStatus("groupStatus", "Select an Instagram account.", true);
      return null;
    }

    if (!/^\d+$/.test(thread_id)) {
      showStatus("groupStatus", "Enter a valid Thread ID.", true);
      return null;
    }

    if (!locked_name) {
      showStatus("groupStatus", "Enter the locked group name.", true);
      return null;
    }

    if (
      !Number.isInteger(min_interval) ||
      !Number.isInteger(max_interval) ||
      min_interval < 1 ||
      max_interval < min_interval ||
      max_interval > 300
    ) {
      showStatus(
        "groupStatus",
        "Name intervals must be between 1 and 300 seconds.",
        true
      );
      return null;
    }

    return {
      session_id,
      thread_id,
      locked_name,
      min_interval,
      max_interval
    };
  }

  async function saveGroup() {
    const group = selectedGroup();

    if (!group) {
      showStatus("groupStatus", "Select a group first.", true);
      return false;
    }

    const body = getGroupForm();

    if (!body) return false;

    const button = $("saveConfigBtn");

    setBusy(button, true, "SAVING...");

    try {
      const result = await api(
        `${API.groups}/${encodeURIComponent(group.id)}`,
        "PUT",
        body
      );

      groups = groups.map(item =>
        item.id === group.id ? result.group : item
      );

      selectedSessionId = result.group.session_id;

      renderGroups();
      updateGroupSelector();

      showStatus(
        "groupStatus",
        "Group configuration saved."
      );

      return true;

    } catch (error) {
      showStatus(
        "groupStatus",
        error.message,
        true
      );

      return false;

    } finally {
      setBusy(button, false);
    }
  }

  async function deleteGroup() {
    const group = selectedGroup();

    if (!group) return;

    if (!confirm(`Delete group "${group.name}"?`)) {
      return;
    }

    try {
      await api(
        `${API.groups}/${encodeURIComponent(group.id)}`,
        "DELETE"
      );

      selectedGroupId = "";

      await loadGroups();
      await refreshState();

      showStatus("groupStatus", "Group deleted.");

    } catch (error) {
      showStatus(
        "groupStatus",
        error.message,
        true
      );
    }
  }

  // ----------------------------------------------------------
  // MESSAGE PLANNER
  // ----------------------------------------------------------

  function getMessages() {
    return normalize($("messages")?.value)
      .split(/\r?\n/)
      .map(message => message.trim())
      .filter(Boolean);
  }

  function updatePreview() {
    const preview = $("messagePreview");

    if (!preview) return;

    const messages = getMessages();

    preview.replaceChildren();

    if (!messages.length) {
      preview.textContent = "No messages added.";
      return;
    }

    messages.forEach((message, index) => {
      const line = document.createElement("div");

      line.textContent = `${index + 1}. ${message}`;

      preview.appendChild(line);
    });
  }

  async function savePlanner() {
    const group = selectedGroup();

    if (!group) {
      showStatus("plannerStatus", "Select a group first.", true);
      return false;
    }

    const messages = getMessages();

    if (messages.length > 100) {
      showStatus(
        "plannerStatus",
        "Maximum 100 saved messages.",
        true
      );
      return false;
    }

    const message_type =
      $("messageType")?.value === "random"
        ? "random"
        : "sequential";

    const min_delay = Number(
      $("minDelay")?.value || 5
    );

    const max_delay = Number(
      $("maxDelay")?.value || min_delay
    );

    if (
      !Number.isInteger(min_delay) ||
      !Number.isInteger(max_delay) ||
      min_delay < 1 ||
      max_delay < min_delay ||
      max_delay > 3600
    ) {
      showStatus(
        "plannerStatus",
        "Message delays must be between 1 and 3600 seconds.",
        true
      );
      return false;
    }

    try {
      const result = await api(
        `${API.groups}/${encodeURIComponent(group.id)}`,
        "PUT",
        {
          messages,
          message_type,
          min_delay,
          max_delay
        }
      );

      groups = groups.map(item =>
        item.id === group.id ? result.group : item
      );

      showStatus(
        "plannerStatus",
        "Message planner saved successfully."
      );

      updatePreview();

      return true;

    } catch (error) {
      showStatus(
        "plannerStatus",
        error.message,
        true
      );

      return false;
    }
  }

  async function copyPreview() {
    const messages = getMessages();

    if (!messages.length) {
      showStatus(
        "plannerStatus",
        "There are no messages to copy.",
        true
      );
      return;
    }

    try {
      await navigator.clipboard.writeText(
        messages.join("\n")
      );

      showStatus(
        "plannerStatus",
        "Messages copied."
      );

    } catch {
      showStatus(
        "plannerStatus",
        "Clipboard access is unavailable in this browser.",
        true
      );
    }
  }

  // ----------------------------------------------------------
  // MANUALLY CONFIRMED MESSAGE BATCH
  // ----------------------------------------------------------

  async function sendBatch() {
    const group = selectedGroup();

    if (!group) {
      showStatus("senderStatus", "Select a group first.", true);
      return;
    }

    const saved = await savePlanner();

    if (!saved) return;

    let messages = getMessages();

    if (!messages.length) {
      showStatus("senderStatus", "Add messages first.", true);
      return;
    }

    if (messages.length > 5) {
      showStatus(
        "senderStatus",
        "A confirmed batch can contain at most five messages.",
        true
      );
      return;
    }

    if (
      !confirm(
        `Confirm sending ${messages.length} message(s) to "${group.name}"?`
      )
    ) {
      return;
    }

    const button = $("sendBatchBtn");

    setBusy(button, true, "SENDING...");

    try {
      const result = await api(
        `${API.groups}/${encodeURIComponent(group.id)}/send`,
        "POST",
        {
          confirm: true,
          session_id: group.session_id,
          messages
        }
      );

      showStatus(
        "senderStatus",
        result.message || "Batch completed."
      );

      await refreshState();

    } catch (error) {
      showStatus(
        "senderStatus",
        error.message,
        true
      );
    } finally {
      setBusy(button, false);
    }
  }

  async function stopSender() {
    try {
      await api(API.senderStop, "POST", {});

      showStatus(
        "senderStatus",
        "Stop requested."
      );

      await refreshState();

    } catch (error) {
      showStatus(
        "senderStatus",
        error.message,
        true
      );
    }
  }

  // ----------------------------------------------------------
  // GROUP NAME MONITOR
  // ----------------------------------------------------------

  async function startMonitor() {
    const group = selectedGroup();

    if (!group) {
      showStatus("monitorMessage", "Select a group first.", true);
      return;
    }

    const saved = await saveGroup();

    if (!saved) return;

    const button = $("startBtn");

    setBusy(button, true, "STARTING...");

    try {
      const result = await api(
        `${API.groups}/${encodeURIComponent(group.id)}/monitor/start`,
        "POST",
        {}
      );

      showStatus(
        "monitorMessage",
        result.message || "Monitor started."
      );

      await refreshState();

    } catch (error) {
      showStatus(
        "monitorMessage",
        error.message,
        true
      );
    } finally {
      setBusy(button, false);
    }
  }

  async function stopMonitor() {
    const button = $("stopBtn");

    setBusy(button, true, "STOPPING...");

    try {
      const result = await api(
        API.monitorStop,
        "POST",
        {}
      );

      showStatus(
        "monitorMessage",
        result.message || "Stop requested."
      );

      await refreshState();

    } catch (error) {
      showStatus(
        "monitorMessage",
        error.message,
        true
      );
    } finally {
      setBusy(button, false);
    }
  }

  // ----------------------------------------------------------
  // LIVE LOGS
  // ----------------------------------------------------------

  function renderLogs(logs) {
    const container = $("liveLogs");

    if (!container) return;

    const entries = Array.isArray(logs)
      ? logs.slice(-100)
      : [];

    container.replaceChildren();

    if (!entries.length) {
      container.textContent = "No activity yet.";
      return;
    }

    entries.forEach(entry => {
      const line = document.createElement("div");

      const time = document.createElement("span");
      time.textContent = `[${entry.time || "--:--:--"}] `;

      const level = document.createElement("strong");
      level.textContent = `${entry.level || "INFO"}: `;

      const message = document.createElement("span");
      message.textContent = entry.message || "";

      line.append(time, level, message);
      container.appendChild(line);
    });

    container.scrollTop = container.scrollHeight;
  }

  async function clearLogs() {
    try {
      await api(API.clearLogs, "POST", {});
      renderLogs([]);
    } catch (error) {
      console.error(error);
    }
  }

  // ----------------------------------------------------------
  // DASHBOARD STATUS
  // ----------------------------------------------------------

  async function refreshState() {
    if (polling) return;

    polling = true;

    try {
      const result = await api(API.state);

      latestState = result;

      if (Array.isArray(result.sessions)) {
        sessions = result.sessions;
        renderSessions();
        updateSessionSelectors();
      }

      if (Array.isArray(result.groups)) {
        groups = result.groups;

        if (!groups.some(group => group.id === selectedGroupId)) {
          selectedGroupId = groups[0]?.id || "";
        }

        renderGroups();
        updateGroupSelector();
      }

      const connected = Boolean(result.connected);
      const running = Boolean(result.running);
      const sending = Boolean(result.sending);

      const account = $("accountStatus");

      if (account) {
        account.textContent =
          result.account || "Not connected";
      }

      const loginStatus = $("loginStatus");

      if (loginStatus) {
        loginStatus.textContent = connected
          ? "CONNECTED"
          : "DISCONNECTED";
      }

      if ($("monitorStatus")) {
        $("monitorStatus").textContent = running
          ? "RUNNING"
          : "STOPPED";
      }

      if ($("senderStatus") && !sending) {
        $("senderStatus").textContent =
          "No active message batch.";
      } else if ($("senderStatus") && sending) {
        $("senderStatus").textContent =
          "Message batch is running.";
      }

      if ($("currentName")) {
        $("currentName").textContent =
          result.current_name || "—";
      }

      if ($("startBtn")) {
        $("startBtn").disabled = running || sending;
      }

      if ($("stopBtn")) {
        $("stopBtn").disabled = !running;
      }

      if ($("sendBatchBtn")) {
        $("sendBatchBtn").disabled = running || sending;
      }

      if ($("stopSenderBtn")) {
        $("stopSenderBtn").disabled = !sending;
      }

      renderLogs(result.logs || []);

      if (!initialized) {
        initialized = true;

        if (selectedGroupId) {
          loadSelectedGroup();
        }
      }

    } catch (error) {
      console.error("State refresh failed:", error);
    } finally {
      polling = false;
    }
  }

  // ----------------------------------------------------------
  // EVENT HANDLERS
  // ----------------------------------------------------------

  function bindEvents() {
    $("addSessionBtn")?.addEventListener(
      "click",
      addSession
    );

    $("loginBtn")?.addEventListener(
      "click",
      loginLegacy
    );

    $("logoutBtn")?.addEventListener(
      "click",
      logout
    );

    $("addGroupBtn")?.addEventListener(
      "click",
      addGroup
    );

    $("saveConfigBtn")?.addEventListener(
      "click",
      saveGroup
    );

    $("selectedGroup")?.addEventListener(
      "change",
      event => {
        selectedGroupId = event.target.value;

        const group = selectedGroup();

        selectedSessionId = group?.session_id || "";

        renderGroups();
        loadSelectedGroup();
      }
    );

    $("groupSession")?.addEventListener(
      "change",
      event => {
        selectedSessionId = event.target.value;
      }
    );

    $("deleteGroupBtn")?.addEventListener(
      "click",
      deleteGroup
    );

    $("previewBtn")?.addEventListener(
      "click",
      updatePreview
    );

    $("copyBtn")?.addEventListener(
      "click",
      copyPreview
    );

    $("messages")?.addEventListener(
      "input",
      updatePreview
    );

    $("savePlannerBtn")?.addEventListener(
      "click",
      savePlanner
    );

    $("sendBatchBtn")?.addEventListener(
      "click",
      sendBatch
    );

    $("stopSenderBtn")?.addEventListener(
      "click",
      stopSender
    );

    $("startBtn")?.addEventListener(
      "click",
      startMonitor
    );

    $("stopBtn")?.addEventListener(
      "click",
      stopMonitor
    );

    $("clearLogsBtn")?.addEventListener(
      "click",
      clearLogs
    );
  }

  // ----------------------------------------------------------
  // INITIALIZATION
  // ----------------------------------------------------------

  async function initialize() {
    bindEvents();

    try {
      await loadSessions();
      await loadGroups();
      await refreshState();

      showStatus(
        "sessionStatus",
        "Group Locker dashboard loaded."
      );

    } catch (error) {
      showStatus(
        "sessionStatus",
        "Dashboard error: " + error.message,
        true
      );
    }

    window.setInterval(() => {
      if (!document.hidden) {
        refreshState();
      }
    }, 4000);
  }

  if (document.readyState === "loading") {
    document.addEventListener(
      "DOMContentLoaded",
      initialize,
      { once: true }
    );
  } else {
    initialize();
  }

})();
