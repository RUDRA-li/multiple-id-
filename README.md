
# Group Locker

Group Locker is a Flask-based Instagram group management dashboard.

It provides a web interface for managing saved Instagram sessions, configuring group details, monitoring group names, and preparing manually confirmed message batches.

## Features

- Multiple Instagram session management.
- Add and remove saved accounts.
- Configure multiple Instagram groups.
- Assign an Instagram account to each group.
- Configure a locked group name.
- Set minimum and maximum name-check intervals.
- Prepare and preview group messages.
- Sequential or random message ordering.
- Configure message delays.
- Manually confirm message batches before sending.
- Live dashboard status and activity logs.
- Responsive dark-themed dashboard.

## Project Structure

```text
group-locker/
│
├── app.py
├── requirements.txt
├── render.yaml
├── README.md
│
├── templates/
│   └── index.html
│
└── static/
    ├── app.js
    └── style.css
```

## Requirements

- Python 3.11 or newer.
- pip.
- An Instagram account you are authorized to manage.
- A valid Instagram session ID.

## Installation

### 1. Clone the repository

```bash
git clone YOUR_REPOSITORY_URL
cd group-locker
```

### 2. Create a virtual environment

Windows:

```bash
python -m venv venv
venv\Scripts\activate
```

Linux/macOS:

```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Start the application

```bash
python app.py
```

Open:

```text
http://127.0.0.1:5000
```

## Dashboard Setup

### Instagram Sessions

1. Open Group Locker.
2. Enter an account name.
3. Enter the session ID.
4. Select Add & Connect Account.
5. Repeat for additional accounts.

Keep session IDs private. Never publish them in your repository.

### Group Configuration

1. Select an Instagram account.
2. Enter the group's Thread ID.
3. Enter the desired locked group name.
4. Set the minimum and maximum name-check intervals.
5. Save the group configuration.

Repeat for other groups.

### Message Planner

1. Select a group.
2. Enter one message per line.
3. Choose sequential or random ordering.
4. Set the minimum and maximum delays.
5. Save the planner.
6. Review the preview before sending.

Message batches require manual confirmation and are limited to five messages.

## Render Deployment

### 1. Push the project to GitHub

Make sure all required project files are included.

### 2. Create a Render Web Service

1. Sign in to Render.
2. Select New Web Service.
3. Connect your GitHub repository.
4. Select the repository containing Group Locker.
5. Configure the service using `render.yaml`.

### 3. Deployment Commands

Build command:

```bash
pip install -r requirements.txt
```

Start command:

```bash
gunicorn app:app
```

Health check:

```text
/health
```

### 4. Persistent Storage

The provided Render configuration uses:

```text
/var/data/config.json
```

A persistent disk is required to preserve configuration data across deployments. Persistent disks require an eligible paid Render service plan.

## Environment Variables

| Variable | Description |
|---|---|
| `PYTHON_VERSION` | Python runtime version |
| `CONFIG_FILE` | Configuration file location |
| `PYTHONUNBUFFERED` | Enables immediate log output |

## Security

- Never share Instagram session IDs.
- Do not commit `config.json` to a public repository.
- Use private GitHub repositories when appropriate.
- Protect access to the dashboard.
- Use secure storage for persistent session information.
- Disconnect accounts locally when they are no longer needed.

## Important Notes

- Instagram may invalidate session IDs.
- Account login can require additional verification.
- Instagram may impose rate limits or temporary restrictions.
- Use the application only with accounts and groups you are authorized to manage.
- Avoid excessive or unsolicited messages.
- Check the application logs when troubleshooting.

## Troubleshooting

### Login Failed

Check that the session ID is valid and has not expired. Complete any required Instagram security verification.

### Configuration Not Saving

Check the `CONFIG_FILE` environment variable and ensure the application has write access to its parent directory.

### Application Not Starting

Check that dependencies are installed and that the Render start command points to the correct Flask application object.

### Dashboard Not Loading

Check the browser console and Render logs. Confirm that `templates/index.html`, `static/app.js`, and `static/style.css` are present.

## License

Use and modify this project responsibly.
