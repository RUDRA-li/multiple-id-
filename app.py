import os, json, threading, logging, hmac
from pathlib import Path
from datetime import datetime
from flask import Flask, render_template, request, jsonify, Response
from instagrapi import Client

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024
DATA_FILE = Path(os.environ.get('CONFIG_FILE', 'config.json'))
DASHBOARD_USERNAME = os.environ.get('DASHBOARD_USERNAME', 'admin')
DASHBOARD_PASSWORD = os.environ.get('DASHBOARD_PASSWORD', '')

@app.before_request
def protect_dashboard():
    # Optional HTTP Basic Auth; configure DASHBOARD_PASSWORD on any public deployment.
    if request.path == '/health' or not DASHBOARD_PASSWORD:
        return None
    auth = request.authorization
    valid_user = auth and hmac.compare_digest(auth.username or '', DASHBOARD_USERNAME)
    valid_pass = auth and hmac.compare_digest(auth.password or '', DASHBOARD_PASSWORD)
    if not (valid_user and valid_pass):
        return Response('Authentication required', 401, {'WWW-Authenticate': 'Basic realm="Group Locker"'})
    return None
state_lock = threading.RLock()
clients_lock = threading.RLock()
monitor_lock = threading.Lock()
clients = {}                 # username -> in-memory Client; session IDs are never persisted
active_account = None
monitor_thread = None
monitor_stop = threading.Event()
state = {
    'groups_by_account': {}, 'interval': 15, 'monitor_running': False,
    'current_names': {}, 'planner': {'messages': [], 'message_type': 'sequential', 'min_delay': 6, 'max_delay': 7},
    'logs': []
}

def log(message):
    with state_lock:
        state['logs'].append({'time': datetime.now().strftime('%H:%M:%S'), 'message': str(message)})
        state['logs'] = state['logs'][-200:]

def save_config():
    with state_lock:
        data = {'groups_by_account': state['groups_by_account'], 'interval': state['interval'], 'planner': state['planner']}
    try:
        DATA_FILE.write_text(json.dumps(data, indent=2), encoding='utf-8')
    except Exception as exc:
        log(f'Could not save configuration: {exc}')

def load_config():
    if not DATA_FILE.exists(): return
    try:
        data = json.loads(DATA_FILE.read_text(encoding='utf-8'))
        with state_lock:
            state['groups_by_account'] = data.get('groups_by_account', {}) if isinstance(data.get('groups_by_account', {}), dict) else {}
            state['interval'] = max(10, min(300, int(data.get('interval', 15))))
            state['planner'].update(data.get('planner', {}))
    except Exception as exc:
        logging.warning('Config load failed: %s', exc)

def get_active_client():
    with clients_lock:
        return clients.get(active_account) if active_account else None

def get_active_account():
    with clients_lock:
        return active_account

def stop_monitor():
    global monitor_thread
    monitor_stop.set()
    t = monitor_thread
    if t and t.is_alive() and t is not threading.current_thread(): t.join(timeout=4)
    with state_lock: state['monitor_running'] = False

def monitor_worker():
    log('Multi-group monitor started.')
    try:
        while not monitor_stop.is_set():
            account_name = get_active_account()
            cl = get_active_client()
            with state_lock:
                groups = list(state['groups_by_account'].get(account_name, []))
                interval = max(10, min(300, int(state['interval'])))
            if cl is None:
                log('Monitor stopped: selected account is disconnected.')
                break
            if not groups:
                log('No groups configured; monitor stopped.')
                break
            for group in groups:
                if monitor_stop.is_set(): break
                tid, expected = group['thread_id'], group['locked_name']
                try:
                    with clients_lock:
                        info = cl.direct_thread(tid)
                        current = getattr(info, 'thread_title', None) or ''
                        with state_lock: state['current_names'][tid] = current or '—'
                        if current and current != expected:
                            log(f"[{tid}] Name changed to '{current}'. Restoring configured title.")
                            cl.direct_thread_update_title(tid, expected)
                            log(f"[{tid}] Restored title: '{expected}'.")
                        else:
                            log(f"[{tid}] Checked title: {current or 'unnamed'}")
                except Exception as exc:
                    log(f'[{tid}] Monitor error: {exc}')
            monitor_stop.wait(interval)
    finally:
        with state_lock: state['monitor_running'] = False
        log('Group monitor stopped.')

@app.route('/')
def index(): return render_template('index.html')

@app.get('/health')
def health(): return jsonify(ok=True)

@app.post('/api/login')
def api_login():
    global active_account
    data = request.get_json(silent=True) or {}
    session_id = str(data.get('sessionid', '')).strip()
    if not session_id: return jsonify(ok=False, error='Enter your session ID.'), 400
    try:
        cl = Client()
        cl.login_by_sessionid(session_id)
        username = cl.username or f'Account {len(clients)+1}'
        stop_monitor()
        with clients_lock:
            clients[username] = cl
            active_account = username
        log(f'Connected account @{username}; selected as active account.')
        return jsonify(ok=True, account=username, accounts=list(clients.keys()))
    except Exception as exc:
        log(f'Account connection failed: {exc}')
        return jsonify(ok=False, error=str(exc)), 400

@app.post('/api/account/select')
def select_account():
    global active_account
    username = str((request.get_json(silent=True) or {}).get('account', '')).strip()
    with clients_lock:
        if username not in clients: return jsonify(ok=False, error='Account is not connected.'), 404
    stop_monitor()
    with clients_lock:
        active_account = username
    log(f'Switched active account to @{username}.')
    return jsonify(ok=True)

@app.post('/api/logout')
def logout():
    global active_account
    data = request.get_json(silent=True) or {}
    username = str(data.get('account') or active_account or '')
    stop_monitor()
    with clients_lock:
        clients.pop(username, None)
        if active_account == username: active_account = next(iter(clients), None)
    log(f'Disconnected @{username}.' if username else 'No account was connected.')
    return jsonify(ok=True, active_account=active_account)

@app.get('/api/config')
def get_config():
    account_name = get_active_account()
    with state_lock:
        return jsonify(ok=True, groups=state['groups_by_account'].get(account_name, []), interval=state['interval'], planner=state['planner'])

@app.post('/api/config')
def set_config():
    data = request.get_json(silent=True) or {}
    ids = [x.strip() for x in str(data.get('thread_ids', '')).split(',') if x.strip()]
    names = [x.strip() for x in str(data.get('locked_names', '')).split(',') if x.strip()]
    try:
        interval = int(data.get('interval', 15))
        if not 10 <= interval <= 300: raise ValueError('Check interval must be 10–300 seconds.')
        if len(ids) != len(names): raise ValueError(f'Enter the same number of group IDs and names ({len(ids)} IDs, {len(names)} names).')
        if len(set(ids)) != len(ids): raise ValueError('Group thread IDs must not contain duplicates.')
        groups = [{'thread_id': tid, 'locked_name': name} for tid, name in zip(ids, names)]
        account_name = get_active_account()
        if not account_name: return jsonify(ok=False, error='Connect and select an account before saving groups.'), 400
        with state_lock:
            state['groups_by_account'][account_name] = groups
            state['interval'] = interval
        stop_monitor(); save_config(); log(f'Saved {len(groups)} group(s).')
        return jsonify(ok=True, count=len(groups))
    except Exception as exc: return jsonify(ok=False, error=str(exc)), 400

@app.post('/api/planner')
def save_planner():
    data = request.get_json(silent=True) or {}
    messages = [x.strip() for x in str(data.get('messages', '')).replace(',', '\n').splitlines() if x.strip()]
    mode = data.get('message_type', 'sequential')
    try:
        low, high = int(data.get('min_delay', 6)), int(data.get('max_delay', 7))
        if mode not in ('sequential', 'random'): raise ValueError('Invalid message order.')
        if not 1 <= low <= high <= 3600: raise ValueError('Delay range must be 1–3600 seconds.')
        with state_lock: state['planner'] = {'messages': messages, 'message_type': mode, 'min_delay': low, 'max_delay': high}
        save_config(); log(f'Saved {len(messages)} message template(s).')
        return jsonify(ok=True, count=len(messages))
    except Exception as exc: return jsonify(ok=False, error=str(exc)), 400

@app.post('/api/start')
def start_monitor():
    global monitor_thread
    if not get_active_client(): return jsonify(ok=False, error='Connect and select an account first.'), 400
    with state_lock:
        if not state['groups_by_account'].get(get_active_account()): return jsonify(ok=False, error='Save at least one group for the selected account first.'), 400
    with monitor_lock:
        if monitor_thread and monitor_thread.is_alive(): return jsonify(ok=False, error='Monitor is already running.'), 409
        monitor_stop.clear()
        with state_lock: state['monitor_running'] = True
        monitor_thread = threading.Thread(target=monitor_worker, daemon=True)
        monitor_thread.start()
    return jsonify(ok=True)

@app.post('/api/stop')
def api_stop(): stop_monitor(); return jsonify(ok=True)

@app.get('/api/state')
def api_state():
    with clients_lock: accounts = list(clients.keys()); selected = active_account
    with state_lock:
        return jsonify(ok=True, accounts=accounts, active_account=selected, monitor_running=state['monitor_running'], current_names=state['current_names'], logs=list(state['logs']))

@app.post('/api/logs/clear')
def clear_logs():
    with state_lock: state['logs'] = []
    return jsonify(ok=True)

load_config()
if __name__ == '__main__': app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=False)
