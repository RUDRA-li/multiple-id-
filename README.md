
# Group Locker

Group Locker is a Flask-based dashboard for managing Instagram group conversations.

It provides:
- Instagram session login and logout.
- Group Thread ID configuration.
- Locked group-name monitoring.
- Automatic restoration of the configured group name when it changes.
- Message planning with multiple messages.
- Message preview and copy.
- Manually confirmed message batches (up to 5 messages).
- Configurable minimum and maximum delays.
- Live activity logs.
- Start and stop controls.

## Project Structure

```text
Group-Locker/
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

- Python 3.10 or newer
- pip
- An Instagram account
- A valid Instagram session ID

## Installation

### 1. Clone or download the project

Download the project files and open the project folder in your terminal.

### 2. Create a virtual environment

Windows:

```bash
python -m venv venv
venv\Scripts\activate
```

Linux / macOS:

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

Open this address in your browser:

```text
http://127.0.0.1:5000
```

## Instagram Login

1. Open the Group Locker dashboard.
2. Enter your Instagram session ID.
3. Click **Login**.
4. Wait for the login status to confirm.

Keep your session ID private. Anyone with access to a valid session may be able to access your Instagram account.

## Group Name Monitoring

1. Log in to Instagram.
2. Enter the group's Thread ID.
3. Enter the group name you want to maintain.
4. Configure the minimum and maximum checking intervals.
5. Save the configuration.
6. Start monitoring.

The application checks the configured group and attempts to restore the configured name if it has changed.

Instagram may restrict automated actions or temporarily limit an account. Use the feature responsibly.

## Message Planner

1. Enter your messages in the message box.
2. Put each message on a separate line.
3. Select the message order.
4. Set the minimum and maximum delay.
5. Preview your messages.
6. Save the planner.

The planner supports multiple messages and configurable delays.

## Message Sender

1. Make sure you are logged in.
2. Configure the target group's Thread ID.
3. Prepare your messages in the planner.
4. Review the batch preview.
5. Confirm sending to start the batch.

The sender is limited to a maximum of five messages per manually confirmed batch. You can stop the sender using the Stop button.

## Dashboard Controls

| Control | Purpose |
|---|---|
| Login | Connect your Instagram session |
| Logout | Disconnect your session |
| Save Configuration | Save group settings |
| Start Monitoring | Start group-name monitoring |
| Stop Monitoring | Stop group-name monitoring |
| Save Planner | Save message settings |
| Send Batch | Start a confirmed message batch |
| Stop Sender | Stop message sending |
| Clear Logs | Clear dashboard activity logs |

## Deployment on Render

1. Push the project to a GitHub repository.
2. Open [Render](https://render.com/).
3. Create a new Web Service.
4. Connect your GitHub repository.
5. Set the build command:

```bash
pip install -r requirements.txt
```

6. Set the start command:

```bash
gunicorn app:app
```

7. Set the health check path:

```text
/health
```

8. Deploy the service.

### Persistent Storage

The supplied `render.yaml` configures a persistent disk at `/var/data`.

Persistent disks generally require a paid Render service plan. If deploying on a plan without disk support, remove the disk configuration and use a writable local path for `CONFIG_FILE`. Data stored on an ephemeral filesystem may be lost when the service restarts or redeploys.

## Configuration and Data

The application stores its configuration in the location specified by the `CONFIG_FILE` environment variable.

Do not upload session IDs, passwords, or private account credentials to a public repository.

## Troubleshooting

### Login Failed
- Check that your session ID is valid.
- Try logging in again with a fresh session.
- Check whether Instagram has restricted the session.

### Group Not Found
- Verify the Thread ID.
- Make sure the logged-in account has access to the group.

### Group Name Not Updating
- Check the group Thread ID.
- Confirm that the account has permission to change the group title.
- Check the live logs for errors.

### Messages Not Sending
- Verify that the group Thread ID is correct.
- Confirm that the account can send messages in the group.
- Check the live logs.
- Avoid sending repeated messages too quickly.

### Application Not Starting
- Make sure dependencies are installed.
- Check the Python version.
- Review the terminal output for errors.

## Security Notes

- Never share your Instagram session ID.
- Do not commit private configuration files to GitHub.
- Use the dashboard only with accounts and groups you are authorized to manage.
- Respect Instagram's rules and rate limits.

## Disclaimer

Group Locker is an independent project and is not affiliated with, endorsed by, or officially connected to Instagram or Meta.

Use it responsibly and at your own risk.
