
# ◎ INSTA BOT — Group Dashboard

Instagram group management dashboard built with Python Flask.

## Features

- Multiple Instagram session IDs
- Save session IDs for reuse
- Multiple group Thread IDs
- Group-name monitoring across sessions and groups
- Restore configured locked group name when it changes
- Message planner with random and sequential modes
- Minimum and maximum message delays
- Continuous message sender
- Live dashboard status and activity logs
- Start and stop controls

## Project Structure

```text
INSTA-BOT/
├── app.py
├── requirements.txt
├── render.yaml
├── README.md
├── config.json
├── session.json
├── templates/
│   └── index.html
└── static/
    ├── app.js
    └── style.css
```

## Local Installation

Install Python 3.11 or newer.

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

## Render Deployment

1. Upload the project to GitHub.
2. Create a Web Service on Render.
3. Connect your GitHub repository.
4. Build command:

```bash
pip install -r requirements.txt
```

5. Start command:

```bash
gunicorn app:app --workers 1 --threads 4 --timeout 120
```

6. Set a strong `SECRET_KEY` environment variable.

## Session Storage

Session IDs should be saved only after successful login.

Never commit `session.json` or other files containing session credentials to GitHub.

Render Free instances use ephemeral storage. Saved sessions may be lost after a restart or redeploy. Persistent storage requires a supported persistent disk or a protected external secret store.

## Security

- Never share your Instagram session IDs.
- Use only accounts and groups you are authorized to manage.
- Do not expose session credentials in logs.
- Keep session storage private.

## Important

Use the dashboard only for authorized account and group management. Follow Instagram's terms and rate limits.

## License

For personal and authorized use.
