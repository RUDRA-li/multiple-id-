# DRACULA BOT

Instagram group management dashboard built with Flask.

## Features

- Connect multiple Instagram sessions.
- Configure multiple session/group combinations.
- Monitor each configured group independently.
- Restore a group title when it differs from its configured locked name.
- Configure a separate thread ID and locked name for each group.
- Set independent group-name monitoring intervals.
- Prepare multiple messages separated by commas or new lines.
- Preview messages in sequential or random order.
- Configure minimum and maximum message delays.
- Start and stop the repeat sender for one selected group.
- Guided account/group rotation in configured order.
- Prepare batches of 4–5 messages for manual review.
- Manually confirm each rotation step before advancing.
- Preview the configured account/group workflow.
- View live application logs.
- Neon-style Dracula dashboard interface.

## Project Structure

```text
dracula-bot/
├── app.py
├── requirements.txt
├── render.yaml
├── README.md
├── config.json
├── templates/
│   └── index.html
└── static/
    ├── app.js
    └── style.css
```

## Requirements

- Python 3.10 or newer
- Instagram account sessions that you are authorized to use
- Internet connection

## Installation

Clone or download the project.

Install dependencies:

```bash
pip install -r requirements.txt
```

Start the application:

```bash
python app.py
```

Open the dashboard:

```text
http://127.0.0.1:10000
```

## Instagram Sessions

1. Open the dashboard.
2. Enter your session IDs.
3. Separate multiple session IDs with commas.
4. Click **CONNECT SESSIONS**.
5. Check the connected accounts list.

Session credentials are held in application memory and are not saved in `config.json`.

## Group Configuration

For each group, configure:

- Instagram account
- Group thread ID
- Locked group name
- Group-name monitoring interval
- Message plan

Click **SAVE ALL GROUPS**.

Add a separate configuration row for each account/group combination you want to include.

Each configured session/group pair has its own independent name monitor.

## Message Planner

Select a saved session/group configuration.

Enter messages separated by commas:

```text
Hello everyone!, How are you all?, Good morning!, Have a great day!
```

Or enter one message per line:

```text
Hello everyone!
How are you all?
Good morning!
Have a great day!
```

Choose the message order:

- Sequential
- Random

Configure:

- Minimum delay
- Maximum delay

Click **PREVIEW** to review the message list.

Click **SAVE TO GROUP** to save the message plan.

## Sender Controls

The existing repeat sender operates on one selected session/group at a time.

- **START SENDER** starts the selected group's saved message plan.
- **STOP SENDER** requests the sender to stop.

The sender repeats its configured message list until stopped or an error occurs.

The repeat sender is separate from guided rotation and does not automatically rotate sending across multiple accounts and groups.

Use messaging features responsibly and comply with Instagram's rules and rate limits.

## Guided Account / Group Rotation

The guided rotation feature moves through saved account/group combinations in configured order.

### Rotation workflow

1. Connect the required Instagram accounts.
2. Add a configuration for each account/group combination.
3. Add the messages for each configuration.
4. Click **SAVE ALL GROUPS**.
5. Open **GUIDED ACCOUNT / GROUP ROTATION**.
6. Click **START ROTATION**.
7. Review the prepared message batch.
8. Manually send the messages using the appropriate Instagram account and group.
9. Click **CONFIRM & NEXT** to advance to the next configuration.
10. Click **STOP ROTATION** to stop the workflow.

Each rotation step prepares a batch of 4–5 messages for manual review and sending.

The guided rotation does not automatically broadcast messages across multiple accounts or groups. Confirmation is required before advancing.

Group-name monitoring remains independent of guided rotation.

## Group Name Monitoring

Click **START ALL MONITORS** to start independent monitors for saved group configurations.

When a group title differs from its configured locked name, the monitor attempts to restore the configured name.

Click **STOP ALL MONITORS** to stop all active monitors.

## Workflow Preview

The workflow preview displays the configured account/group order.

Each account/group combination is treated as a separate configuration.

Only valid saved combinations with connected accounts can participate in the rotation workflow.

## Configuration Storage

Group settings and message plans are stored in:

```text
config.json
```

Session IDs are not written to this file.

Back up `config.json` if you want to preserve your group configurations.

## Render Deployment

1. Push the project to a GitHub repository.
2. Create a new Web Service on Render.
3. Connect the repository.
4. Render reads `render.yaml`.
5. Deploy the application.

The configured start command is:

```bash
gunicorn app:app
```

Make sure the Render service uses the correct port binding for its environment.

## Important Notes

- Keep session IDs private.
- Use accounts you own or are authorized to manage.
- Monitor and sender processes run in the application process.
- Restarting the application stops running background processes.
- The free hosting tier may sleep when inactive.
- Persistent storage is needed if configuration files must survive deployments or instance replacement.
- Keep your dependencies updated.
- Do not share session credentials or expose them in public repositories.

## Project Name

**DRACULA BOT**

Instagram Group Management Dashboard.
