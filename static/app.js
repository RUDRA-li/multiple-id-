
/*
 * GROUP LOCKER - static/app.js
 * Original dashboard compatibility + multiple sessions and groups.
 */

(() => {
  "use strict";

  const API = {
    login: "/api/login",
    logout: "/api/logout",
    sessions: "/api/sessions",
    groups: "/api/groups",
    state: "/api/state",
    monitorStop: "/api/monitor/stop",
    senderStop: "/api/send/stop"
  };

  const $ = id => document.getElementById(id);

  let sessions = [];
  let groups = [];
  let selectedSessionId = "";
  let selectedGroupId = "";
  let latestState = null;
  let polling = false;

  const clean = value => String(value ?? "").trim();

  async function api(url, method = "GET", body) {
    const options = {
      method,
      cache: "no-store",
      headers: { Accept: "application/json" }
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
        `Invalid server response (${response.status}).`
      );
    }

    if (!response.ok || data.ok === false) {
      throw new Error(
        data.error || `Request failed (${response.status}).`
      );
    }

    return data;
  }

  function status(message, error = false) {
    const el = $("loginmsg");
    if (!el) return;

    el.textContent = message;
    el.classList.toggle("error", error);
    el.classList.toggle("success", !error);
  }

  function sendStatus(message, error = false) {
    const el = $("sendStatus");
    if (!el) return;

    el.textContent = message;
    el.classList.toggle("error", error);
    el.classList.toggle("success", !error);
  }

  function setBusy(button, busy, label) {
    if (!button) return;

    if (busy) {
      if (!button.dataset.originalText) {
        button.dataset.originalText = button.textContent;
      }

      button.disabled = true;

      if (label) button.textContent = label;
    } else {
      button.disabled = false;

      if (button.dataset.originalText) {
        button.textContent = button.dataset.originalText;
        delete button.dataset.originalText;
      }
    }
  }

  function make(tag, attrs = {}, text = "") {
    const node = document.createElement(tag);

    Object.entries(attrs).forEach(([key, value]) => {
      if (key === "className") {
        node.className = value;
      } else if (key === "style") {
        Object.assign(node.style, value);
      } else {
        node.setAttribute(key, value);
      }
    });

    if (text) node.textContent = text;

    return node;
  }

  function styleSelect(select) {
    select.style.cssText =
      "width:100%;border:1px solid #542487;" +
      "background:#241238;color:white;" +
      "border-radius:13px;padding:14px 16px;" +
      "font-size:14px;margin-top:8px;";
  }

  // Add multiple-account and group controls without replacing
  // the original dashboard design.

  function addCompatibilityControls() {
    const loginPanel = $("session")?.closest(".panel");
    const groupPanel = $("thread")?.closest(".panel");

    if (!loginPanel || !groupPanel) {
      throw new Error(
        "Original Group Locker panel elements were not found."
      );
    }

    if (!$("accountPicker")) {
      const label = make(
        "label",
        { for: "accountPicker" },
        "SAVED INSTAGRAM ACCOUNTS"
      );

      const picker = make("select", {
        id: "accountPicker"
      });

      styleSelect(picker);

      const addName = make("input", {
        id: "sessionName",
        type: "text",
        maxlength: "80",
        placeholder: "Account label (optional)"
      });

      addName.style.marginTop = "10px";

      const accountList = make("div", {
        id: "sessionList",
        style: {
          marginTop: "10px",
          color: "#cbb9df",
          fontSize: "12px"
        }
      });

      const sessionLabel =
        loginPanel.querySelector('label[for="session"]');

      sessionLabel?.after(
        label,
        picker,
        addName,
        accountList
      );
    }

    if (!$("groupPicker")) {
      const label = make(
        "label",
        { for: "groupPicker" },
        "SAVED GROUPS"
      );

      const picker = make("select", {
        id: "groupPicker"
      });

      styleSelect(picker);

      const saveButton = make(
        "button",
        {
          id: "saveGroup",
          type: "button",
          class: "green"
        },
        "SAVE / ADD GROUP"
      );

      saveButton.style.marginTop = "12px";

      const deleteButton = make(
        "button",
        {
          id: "deleteGroup",
          type: "button",
          class: "red"
        },
        "DELETE SELECTED GROUP"
      );

      deleteButton.style.marginTop = "12px";

      const threadLabel =
        groupPanel.querySelector('label[for="thread"]');

      threadLabel?.before(label, picker);

      const groupActions = make("div", {
        style: {
          display: "grid",
          gridTemplateColumns: "1fr 1fr",
          gap: "10px",
          marginTop: "12px"
        }
      });

      groupActions.append(saveButton, deleteButton);
      groupPanel.appendChild(groupActions);
    }

    if (!$("messagePanel")) {
      const section = make("section", {
        id: "messagePanel"
      });

      section.appendChild(
        make("h3", {}, "05  MESSAGE SENDER")
      );

      const panel = make("div", {
        class: "panel"
      });

      panel.appendChild(
        make(
          "div",
          { class: "notice" },
          "Send only a manually confirmed batch to the selected group. Each batch is limited to five messages."
        )
      );

      panel.appendChild(
        make(
          "label",
          { for: "messages" },
          "MESSAGES (ONE PER LINE)"
        )
      );

      const messages = make("textarea", {
        id: "messages",
        rows: "5",
        placeholder:
          "Hello everyone!\nHow are you all?"
      });

      messages.style.cssText =
        "width:100%;border:1px solid #542487;" +
        "background:#241238;color:white;" +
        "border-radius:13px;padding:14px 16px;" +
        "font:14px Arial;resize:vertical;";

      panel.appendChild(messages);

      const delays = make("div", {
        style: {
          display: "grid",
          gridTemplateColumns: "1fr 1fr",
          gap: "10px"
        }
      });

      const minWrap = make("div");

      minWrap.appendChild(
        make(
          "label",
          { for: "minDelay" },
          "MIN DELAY (SECONDS)"
        )
      );

      minWrap.appendChild(
        make("input", {
          id: "minDelay",
          type: "number",
          min: "1",
          max: "3600",
          value: "5"
        })
      );

      const maxWrap = make("div");

      maxWrap.appendChild(
        make(
          "label",
          { for: "maxDelay" },
          "MAX DELAY (SECONDS)"
        )
      );

      maxWrap.appendChild(
        make("input", {
          id: "maxDelay",
          type: "number",
          min: "1",
          max: "3600",
          value: "10"
        })
      );

      delays.append(minWrap, maxWrap);
      panel.appendChild(delays);

      const actions = make("div", {
        class: "actions"
      });

      actions.append(
        make(
          "button",
          {
            id: "sendBatch",
            type: "button",
            class: "green"
          },
          "SEND CONFIRMED BATCH"
        ),
        make(
          "button",
          {
            id: "stopSending",
            type: "button",
            class: "red"
          },
          "STOP SENDING"
        )
      );

      panel.appendChild(actions);

      panel.appendChild(
        make("div", {
          id: "sendStatus",
          class: "hint",
          role: "status"
        })
      );

      section.appendChild(panel);

      const statusSection =
        $("status")?.closest("section");

      statusSection?.before(section);
    }
  }

  function currentGroup() {
    return groups.find(
      group => group.id === selectedGroupId
    ) || null;
  }

  function currentSession() {
    return sessions.find(
      session => session.id === selectedSessionId
    ) || null;
  }

  // ---------------- SESSIONS ----------------

  async function loadSessions() {
    const data = await api(API.sessions);

    sessions = Array.isArray(data.sessions)
      ? data.sessions
      : [];

    if (!sessions.some(
      session => session.id === selectedSessionId
    )) {
      selectedSessionId = sessions[0]?.id || "";
    }

    renderSessions();
  }

  function renderSessions() {
    const picker = $("accountPicker");
    const list = $("sessionList");

    if (picker) {
      const old = selectedSessionId;

      picker.replaceChildren(
        make("option", {
          value: ""
        }, "Select account")
      );

      sessions.forEach(session => {
        picker.appendChild(
          make(
            "option",
            { value: session.id },
            `${session.name}${session.connected
              ? " · CONNECTED"
              : " · SAVED"}`
          )
        );
      });

      picker.value = sessions.some(
        session => session.id === old
      )
        ? old
        : (sessions[0]?.id || "");
    }

    if (list) {
      list.replaceChildren();

      if (!sessions.length) {
        list.textContent = "No saved accounts yet.";
      }

      sessions.forEach(session => {
        const row = make("div", {
          style: {
            display: "flex",
            justifyContent: "space-between",
            gap: "8px",
            padding: "6px 0",
            borderBottom: "1px solid #38204f"
          }
        });

        row.appendChild(
          make(
            "span",
            {},
            `${session.name} — ${
              session.connected ? "CONNECTED" : "SAVED"
            }`
          )
        );

        const remove = make(
          "button",
          {
            type: "button",
            style: { padding: "5px 9px" }
          },
          "Remove"
        );

        remove.addEventListener(
          "click",
          () => removeSession(session.id)
        );

        row.appendChild(remove);
        list.appendChild(row);
      });
    }
  }

  async function login() {
    const token = clean($("session")?.value);

    if (!token) {
      return status(
        "Paste your Instagram session ID first.",
        true
      );
    }

    const button = $("login");

    setBusy(button, true, "CONNECTING...");

    try {
      const result = await api(
        API.login,
        "POST",
        {
          sessionid: token,
          name: clean($("sessionName")?.value) || undefined
        }
      );

      selectedSessionId = result.session_id || "";

      $("session").value = "";

      if ($("sessionName")) {
        $("sessionName").value = "";
      }

      await loadSessions();
      await loadGroups();
      await refreshState();

      status(
        `Connected as @${result.account || "Instagram account"}. Account saved.`
      );

    } catch (error) {
      status(error.message, true);

    } finally {
      setBusy(button, false);
    }
  }

  async function logout() {
    const session = currentSession();

    try {
      await api(
        API.logout,
        "POST",
        { session_id: session?.id || "" }
      );

      await loadSessions();
      await refreshState();

      status(
        "Local connection disconnected. Saved session remains available."
      );

    } catch (error) {
      status(error.message, true);
    }
  }

  async function removeSession(id) {
    if (!confirm(
      "Remove this saved account? Groups assigned to it will need another account."
    )) return;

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

      status("Account removed.");

    } catch (error) {
      status(error.message, true);
    }
  }

  // ---------------- GROUPS ----------------

  async function loadGroups() {
    const data = await api(API.groups);

    groups = Array.isArray(data.groups)
      ? data.groups
      : [];

    if (!groups.some(
      group => group.id === selectedGroupId
    )) {
      selectedGroupId = groups[0]?.id || "";
    }

    renderGroups();
    fillGroupForm();
  }

  function renderGroups() {
    const picker = $("groupPicker");

    if (!picker) return;

    picker.replaceChildren(
      make(
        "option",
        { value: "" },
        "Add a new group"
      )
    );

    groups.forEach(group => {
      picker.appendChild(
        make(
          "option",
          { value: group.id },
          `${group.name} · ${group.thread_id}`
        )
      );
    });

    picker.value = selectedGroupId;
  }

  function fillGroupForm() {
    const group = currentGroup();

    if (!group) {
      if ($("thread")) $("thread").value = "";
      if ($("name")) $("name").value = "GROUP LOCKED";
      if ($("interval")) $("interval").value = "15";
      if ($("current")) $("current").value = "—";

      return;
    }

    selectedSessionId =
      group.session_id || selectedSessionId;

    $("thread").value = group.thread_id || "";
    $("name").value =
      group.locked_name || "GROUP LOCKED";

    $("interval").value =
      group.min_interval || 15;

    if ($("current")) {
      $("current").value =
        latestState?.current_name || "—";
    }

    if ($("accountPicker")) {
      $("accountPicker").value = selectedSessionId;
    }

    renderSessions();
  }

  async function saveGroup() {
    const sessionId =
      selectedSessionId ||
      $("accountPicker")?.value ||
      "";

    const threadId = clean($("thread")?.value);
    const lockedName = clean($("name")?.value);

    const interval = Number(
      $("interval")?.value || 15
    );

    if (!sessionId) {
      status(
        "Log in and select an Instagram account first.",
        true
      );
      return false;
    }

    if (!/^\d+$/.test(threadId)) {
      status("Enter a valid numeric Group Thread ID.", true);
      return false;
    }

    if (!lockedName) {
      status("Enter the locked group name.", true);
      return false;
    }

    if (
      !Number.isInteger(interval) ||
      interval < 1 ||
      interval > 300
    ) {
      status(
        "Check interval must be 1-300 seconds.",
        true
      );
      return false;
    }

    const body = {
      name:
        currentGroup()?.name ||
        `Group ${groups.length + 1}`,

      session_id: sessionId,
      thread_id: threadId,
      locked_name: lockedName,
      min_interval: interval,
      max_interval: interval
    };

    try {
      let result;

      if (currentGroup()) {
        result = await api(
          `${API.groups}/${encodeURIComponent(selectedGroupId)}`,
          "PUT",
          body
        );

        groups = groups.map(group =>
          group.id === selectedGroupId
            ? result.group
            : group
        );

      } else {
        result = await api(
          API.groups,
          "POST",
          body
        );

        selectedGroupId = result.group.id;
      }

      await loadGroups();

      status("Group configuration saved.");

      return true;

    } catch (error) {
      status(error.message, true);
      return false;
    }
  }

  async function deleteGroup() {
    const group = currentGroup();

    if (!group) {
      return status("Select a group to delete.", true);
    }

    if (!confirm(`Delete group ${group.name}?`)) {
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

      status("Group deleted.");

    } catch (error) {
      status(error.message, true);
    }
  }

  // ---------------- GROUP NAME MONITOR ----------------

  async function startMonitor() {
    if (!(await saveGroup())) return;

    const group = currentGroup();

    if (!group) {
      return status("Save a group first.", true);
    }

    setBusy($("start"), true, "STARTING...");

    try {
      const result = await api(
        `${API.groups}/${encodeURIComponent(group.id)}/monitor/start`,
        "POST",
        {}
      );

      status(
        result.message || "Group name monitor started."
      );

      await refreshState();

    } catch (error) {
      status(error.message, true);

    } finally {
      setBusy($("start"), false);
    }
  }

  async function stopMonitor() {
    try {
      const result = await api(
        API.monitorStop,
        "POST",
        {}
      );

      status(
        result.message || "Monitor stop requested."
      );

      await refreshState();

    } catch (error) {
      status(error.message, true);
    }
  }

  // ---------------- MANUAL MESSAGE BATCH ----------------

  async function sendBatch() {
    const group = currentGroup();

    if (!group) {
      return sendStatus(
        "Save/select a group first.",
        true
      );
    }

    const messages = clean(
      $("messages")?.value
    )
      .split(/\r?\n/)
      .map(message => message.trim())
      .filter(Boolean);

    const minDelay = Number(
      $("minDelay")?.value || 5
    );

    const maxDelay = Number(
      $("maxDelay")?.value || minDelay
    );

    if (!messages.length) {
      return sendStatus(
        "Enter at least one message.",
        true
      );
    }

    if (messages.length > 5) {
      return sendStatus(
        "A confirmed batch is limited to five messages.",
        true
      );
    }

    if (
      !Number.isInteger(minDelay) ||
      !Number.isInteger(maxDelay) ||
      minDelay < 1 ||
      maxDelay < minDelay ||
      maxDelay > 3600
    ) {
      return sendStatus(
        "Delays must be between 1 and 3600 seconds.",
        true
      );
    }

    if (!confirm(
      `Send ${messages.length} message(s) to ${group.name}?`
    )) {
      return;
    }

    try {
      await api(
        `${API.groups}/${encodeURIComponent(group.id)}`,
        "PUT",
        {
          messages,
          min_delay: minDelay,
          max_delay: maxDelay
        }
      );

      setBusy(
        $("sendBatch"),
        true,
        "SENDING..."
      );

      const result = await api(
        `${API.groups}/${encodeURIComponent(group.id)}/send`,
        "POST",
        {
          confirm: true,
          session_id: group.session_id,
          messages
        }
      );

      sendStatus(
        result.message ||
        `Sent ${result.sent} of ${result.total} messages.`
      );

    } catch (error) {
      sendStatus(error.message, true);

    } finally {
      setBusy($("sendBatch"), false);
      await refreshState();
    }
  }

  async function stopSending() {
    try {
      await api(
        API.senderStop,
        "POST",
        {}
      );

      sendStatus("Stop requested.");

      await refreshState();

    } catch (error) {
      sendStatus(error.message, true);
    }
  }

  // ---------------- STATUS AND LOGS ----------------

  function renderLogs(logs) {
    const box = $("logs");

    if (!box) return;

    if (!Array.isArray(logs) || !logs.length) {
      box.textContent = "Waiting for activity...";
      return;
    }

    box.textContent = logs
      .slice(-100)
      .map(item =>
        `[${item.time || "--:--:--"}] ` +
        `${item.level || "INFO"}: ` +
        `${item.message || ""}`
      )
      .join("\n");

    box.scrollTop = box.scrollHeight;
  }

  async function refreshState() {
    if (polling) return;

    polling = true;

    try {
      const data = await api(API.state);

      latestState = data;

      if (Array.isArray(data.sessions)) {
        sessions = data.sessions;

        if (!sessions.some(
          session => session.id === selectedSessionId
        )) {
          selectedSessionId = sessions[0]?.id || "";
        }

        renderSessions();
      }

      if (Array.isArray(data.groups)) {
        groups = data.groups;

        if (!groups.some(
          group => group.id === selectedGroupId
        )) {
          selectedGroupId = groups[0]?.id || "";
        }

        renderGroups();
      }

      if ($("account")) {
        $("account").textContent =
          data.account || "Not connected";
      }

      if ($("status")) {
        $("status").textContent =
          data.running
            ? "RUNNING"
            : (data.connected ? "CONNECTED" : "OFF");
      }

      if ($("current") && data.current_name) {
        $("current").value = data.current_name;
      }

      if ($("start")) {
        $("start").disabled =
          Boolean(data.running || data.sending);
      }

      if ($("stop")) {
        $("stop").disabled = !data.running;
      }

      renderLogs(data.logs || []);

    } catch (error) {
      console.error(
        "Group Locker state refresh failed:",
        error
      );

    } finally {
      polling = false;
    }
  }

  // ---------------- EVENT BINDINGS ----------------

  function bind() {
    $("login")?.addEventListener(
      "click",
      login
    );

    $("logout")?.addEventListener(
      "click",
      logout
    );

    $("start")?.addEventListener(
      "click",
      startMonitor
    );

    $("stop")?.addEventListener(
      "click",
      stopMonitor
    );

    $("saveGroup")?.addEventListener(
      "click",
      saveGroup
    );

    $("deleteGroup")?.addEventListener(
      "click",
      deleteGroup
    );

    $("accountPicker")?.addEventListener(
      "change",
      event => {
        selectedSessionId = event.target.value;

        if (
          currentGroup() &&
          currentGroup().session_id !== selectedSessionId
        ) {
          status(
            "Selected account changed. Save the group to assign it to this account."
          );
        }
      }
    );

    $("groupPicker")?.addEventListener(
      "change",
      event => {
        selectedGroupId = event.target.value;
        fillGroupForm();
      }
    );

    $("sendBatch")?.addEventListener(
      "click",
      sendBatch
    );

    $("stopSending")?.addEventListener(
      "click",
      stopSending
    );
  }

  // ---------------- INITIALIZATION ----------------

  async function initialize() {
    try {
      addCompatibilityControls();
      bind();

      await loadSessions();
      await loadGroups();
      await refreshState();

      status("Group Locker dashboard connected.");

    } catch (error) {
      status(
        `Dashboard error: ${error.message}`,
        true
      );

      console.error(error);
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
