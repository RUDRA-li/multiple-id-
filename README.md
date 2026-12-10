# Group Locker

Flask dashboard for connecting multiple Instagram accounts, switching the active account, configuring multiple group-title rules, and monitoring those groups.

## Features
- Add multiple Instagram accounts using session IDs; sessions remain in server memory only.
- Switch the active account from the dashboard.
- Configure separate comma-separated group thread IDs and matching locked names for each selected account.
- Monitor each configured group and restore its configured title when it differs.
- Set a monitoring interval from 10 to 300 seconds.
- Prepare, preview, and copy message templates for manual sending.
- Live activity logs.

## Setup

```bash
pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000`.

## Group pairing

Enter IDs and names in the same order. For example:

- IDs: `503820158, 983259085`
- Names: `Welcome Group, Friends Forever`

The first ID is paired with the first name. Each account keeps its own group list. Commas cannot be part of a group name.

## Deployment

Use `gunicorn app:app --workers 1 --threads 4 --timeout 120`. Keep one worker because account sessions and monitor state are held in process memory. Set a strong `SECRET_KEY`, keep the generated `DASHBOARD_PASSWORD` secret, and use HTTPS. The dashboard uses HTTP Basic Authentication whenever `DASHBOARD_PASSWORD` is set; configure it for every public deployment. Reconnect accounts after each server restart; session IDs are not written to disk.

## Important

Use only accounts and groups you are authorized to manage. Group-title monitoring performs title updates through the connected account. Message tools only prepare and copy text; this project does not automatically send repeated or bulk messages.
