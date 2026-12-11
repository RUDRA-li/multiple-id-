
"use strict";

// -------------------------------------
// DRACULA BOT ACCOUNT/GROUP ROTATION UI
// -------------------------------------

let rotationState = null;

function createRotationPanel() {
  if ($("rotationPanel")) return;

  const panel = make("section", {
    id: "rotationPanel",
    class: "group-card"
  });

  panel.append(
    make("h2", {}, "AUTOMATIC ACCOUNT & GROUP ROTATION")
  );

  panel.append(
    make(
      "p",
      { class: "group-meta" },
      "Automatically select accounts and thread IDs in configured order."
    )
  );

  panel.append(
    make("label", {}, "ACCOUNT/GROUP SWITCH DELAY (SECONDS)")
  );

  const delay = make("input", {
    id: "rotationDelay",
    type: "number",
    min: "1",
    max: "3600"
  });

  delay.value = "5";
  panel.append(delay);

  const buttons = make("div", {
    class: "button-row"
  });

  const start = make(
    "button",
    {
      id: "rotationStartBtn",
      class: "btn primary",
      type: "button"
    },
    "START ROTATION"
  );

  const stop = make(
    "button",
    {
      id: "rotationStopBtn",
      class: "btn danger",
      type: "button"
    },
    "STOP ROTATION"
  );

  const approve = make(
    "button",
    {
      id: "rotationApproveBtn",
      class: "btn success",
      type: "button"
    },
    "APPROVE & NEXT"
  );

  buttons.append(start, stop, approve);
  panel.append(buttons);

  const statusBox = make("div", {
    id: "rotationStatus",
    class: "group-meta"
  }, "Rotation idle.");

  panel.append(statusBox);

  const progress = make("div", {
    id: "rotationProgress",
    class: "group-meta"
  }, "No active rotation.");

  panel.append(progress);

  const batchTitle = make(
    "h3",
    {},
    "PREPARED MESSAGE BATCH"
  );

  panel.append(batchTitle);

  const batch = make("pre", {
    id: "rotationBatch",
    class: "message-preview"
  }, "No batch prepared.");

  panel.append(batch);

  const workflow = $("workflowPreview");

  if (workflow && workflow.parentElement) {
    workflow.parentElement.insertBefore(
      panel,
      workflow
    );
  } else {
    $("groupRows").after(panel);
  }

  start.addEventListener("click", startRotation);
  stop.addEventListener("click", stopRotation);
  approve.addEventListener("click", approveRotation);
}

async function startRotation() {
  const delay = Number($("rotationDelay").value);

  if (
    !Number.isInteger(delay) ||
    delay < 1 ||
    delay > 3600
  ) {
    status(
      "rotationStatus",
      "Switch delay must be between 1 and 3600 seconds."
    );
    return;
  }

  if (!(await saveGroups())) return;

  try {
    const result = await api("/api/rotation/start", {
      switch_delay: delay
    });

    status(
      "rotationStatus",
      `Rotation started. ${result.combinations} account/group combinations loaded.`
    );

    await refreshState();

  } catch (err) {
    status("rotationStatus", err.message);
  }
}

async function stopRotation() {
  try {
    await api("/api/rotation/stop", {});

    status(
      "rotationStatus",
      "Rotation stop requested."
    );

    await refreshState();

  } catch (err) {
    status("rotationStatus", err.message);
  }
}

async function approveRotation() {
  try {
    await api("/api/rotation/approve", {});

    status(
      "rotationStatus",
      "Prepared batch approved. Moving to the next account/group."
    );

    await refreshState();

  } catch (err) {
    status("rotationStatus", err.message);
  }
}

function renderRotation(data) {
  rotationState = data || null;

  if (!data) {
    status("rotationStatus", "Rotation idle.");
    status("rotationProgress", "No active rotation.");
    status("rotationBatch", "No batch prepared.");
    return;
  }

  const active = data.active || {};
  const running = Boolean(data.running);
  const waiting = Boolean(data.waiting);

  status(
    "rotationStatus",
    running
      ? waiting
        ? "Waiting for batch approval."
        : "Switching account/group..."
      : "Rotation idle."
  );

  if (active.account) {
    status(
      "rotationProgress",
      [
        `ACTIVE ACCOUNT: @${active.account}`,
        `THREAD ID: ${active.thread_id}`,
        `LOCKED NAME: ${active.locked_name}`,
        `CYCLE: ${active.cycle}`,
        `POSITION: ${active.position}/${active.total}`,
        `PROGRESS: ${data.progress || "Running"}`
      ].join("\n")
    );
  } else {
    status(
      "rotationProgress",
      "No active account/group selected."
    );
  }

  const messages = data.batch || [];

  status(
    "rotationBatch",
    messages.length
      ? messages.map((message, index) =>
          `${index + 1}. ${message}`
        ).join("\n")
      : "No messages prepared for this configuration."
  );

  const approveButton = $("rotationApproveBtn");

  if (approveButton) {
    approveButton.disabled = !running || !waiting;
  }

  const startButton = $("rotationStartBtn");

  if (startButton) {
    startButton.disabled = running;
  }

  const stopButton = $("rotationStopBtn");

  if (stopButton) {
    stopButton.disabled = !running;
  }
}

// -------------------------------------
// WRAP EXISTING REFRESH WITHOUT REMOVING IT
// -------------------------------------

const originalRefreshState = refreshState;

refreshState = async function () {
  await originalRefreshState();

  try {
    const result = await api("/api/state");
    renderRotation(result.rotation);
  } catch (err) {
    console.error("Rotation refresh failed:", err);
  }
};

// -------------------------------------
// INITIALIZE ROTATION PANEL
// -------------------------------------

const originalInit = init;

init = function () {
  originalInit();
  createRotationPanel();

  // Load rotation state after the dashboard initializes.
  refreshState();
};
