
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
- View live application logs.
- Neon-style dashboard interface.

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

Open:

```text
http://127.0.0.1:10000
```

## Instagram Sessions

1. Open the dashboard.
2. Enter your session IDs.
3. Separate multiple session IDs with commas.
4. Click CONNECT SESSIONS.
5. Check the connected accounts list.

Session credentials are held in application memory and are not saved in config.json.

## Group Configuration

For each group, configure:

- Instagram account
- Group thread ID
- Locked group name
- Group-name monitoring interval

Click SAVE ALL GROUPS.

Each session/group configuration has its own independent name monitor.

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

Choose the message order and configure the minimum and maximum delay.

Click SAVE TO GROUP to save the message plan.

## Sender Controls

The repeat sender operates on one selected session/group at a time.

- START SENDER starts the selected group's saved message plan.
- STOP SENDER requests the sender to stop.

The sender repeats its message list until stopped or an error occurs. It does not automatically rotate sending across multiple accounts.

Use messaging features responsibly and comply with Instagram's rules and rate limits.

## Group Name Monitoring

Click START ALL MONITORS to start the independent monitors for saved group configurations.

When a group title differs from its locked name, the monitor attempts to restore the configured name.

Click STOP ALL MONITORS to stop all active monitors.

## Configuration Storage

Group settings and message plans are stored in:

```text
config.json
```

Session IDs are not written to this file.

Back up config.json if you want to preserve your group configurations.

## Render Deployment

1. Push the project to a GitHub repository.
2. Create a new Web Service on Render.
3. Connect the repository.
4. Render reads render.yaml.
5. Deploy the application.

The configured start command is:

```bash
gunicorn app:app
```

## Important Notes

- Keep session IDs private.
- Use accounts you own or are authorized to manage.
- Monitor and sender processes run in the application process.
- Restarting the application stops running background processes.
- The free hosting tier may sleep when inactive.
- Persistent storage is needed if configuration files must survive deployments or instance replacement.

## Project Name

DRACULA BOT
