import socket
import threading
import json
import os
import base64
import re
from datetime import datetime

# ====== SETTINGS ======
HOST = '10.65.0.165'      # barcha interfeyslar
PORT = 8888
FILE_STORAGE = 'file_storage'
LINE_SEP = "\n"

# ====== DATA STORAGE ======
clients = []            # list[(conn, addr)]
user_list = []          # [{username, ip}]
profiles = {}           # {username: {first_name, last_name, bio, avatar_b64}}
chat_history = []       # [{type, username, msg_id, ...}]
next_msg_id = 1

# Signaling/Presence
conn_to_user = {}       # {conn: username}
user_to_conn = {}       # {username: conn}
in_call_with = {}       # {username: peer_username}  # bandlikni tekshirish uchun

# ====== SETUP ======
os.makedirs(FILE_STORAGE, exist_ok=True)

# ====== HELPERS ======
def safe_filename(name: str) -> str:
    name = os.path.basename(name)
    return re.sub(r'[^a-zA-Z0-9._-]', '_', name)

def send_json(conn, payload: dict):
    try:
        conn.sendall((json.dumps(payload) + LINE_SEP).encode('utf-8'))
    except:
        pass

def broadcast(message: dict, exclude=None):
    dead = []
    for conn, addr in clients:
        if conn is exclude:
            continue
        try:
            send_json(conn, message)
        except:
            dead.append((conn, addr))
    for c in dead:
        try:
            c[0].close()
        except:
            pass
        if c in clients:
            clients.remove(c)
        # presence tozalash
        if c[0] in conn_to_user:
            u = conn_to_user.pop(c[0])
            user_to_conn.pop(u, None)
            _handle_disconnect_username(u)

def broadcast_user_list():
    broadcast({"type": "userlist", "users": user_list, "profiles": profiles})

def _now():
    return datetime.now().strftime('%H:%M')

def _handle_disconnect_username(username: str):
    # foydalanuvchini ro‘yxatdan olib tashlash va in-call bo‘lsa yakunlash
    global user_list
    user_list[:] = [u for u in user_list if u['username'] != username]
    # agar qo‘ng‘iroqda bo‘lsa, peer’ga xabar beramiz
    peer = in_call_with.pop(username, None)
    if peer:
        # peer ham band ro‘yxatdan chiqsin
        if in_call_with.get(peer) == username:
            in_call_with.pop(peer, None)
        peer_conn = user_to_conn.get(peer)
        if peer_conn:
            send_json(peer_conn, {
                "type": "call_end",
                "reason": "peer_disconnected",
                "by": username,
                "timestamp": _now()
            })
    broadcast({
        "type": "system",
        "message": f"❌ {username} chatni tark etdi",
        "timestamp": _now()
    })
    broadcast_user_list()

# ====== DIRECT SEND ======
def send_to_user(target_username: str, payload: dict) -> bool:
    conn = user_to_conn.get(target_username)
    if not conn:
        return False
    send_json(conn, payload)
    return True

# ====== CLIENT HANDLER ======
def handle_client(conn, addr):
    global next_msg_id, chat_history
    username = None
    buffer = ""

    try:
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                break
            try:
                buffer += chunk.decode('utf-8')
            except UnicodeDecodeError:
                continue

            while LINE_SEP in buffer:
                line, buffer = buffer.split(LINE_SEP, 1)
                if not line.strip():
                    continue
                try:
                    m = json.loads(line)
                except json.JSONDecodeError:
                    continue

                t = m.get('type')

                # ===== JOIN =====
                if t == 'join':
                    username = m.get('username')
                    if not username:
                        send_json(conn, {"type": "error", "message": "Username required"})
                        continue

                    # eski sessiyani tozalash (agar shu userdan avvalgi ulanish bo‘lsa)
                    old_conn = user_to_conn.get(username)
                    if old_conn and old_conn is not conn:
                        try:
                            send_json(old_conn, {"type": "system", "message": "Siz boshqa joydan kirdingiz. Sessiya yopildi."})
                            old_conn.close()
                        except:
                            pass
                        if old_conn in [c for c, _ in clients]:
                            for pair in list(clients):
                                if pair[0] is old_conn:
                                    clients.remove(pair)
                        conn_to_user.pop(old_conn, None)

                    clients.append((conn, addr))
                    conn_to_user[conn] = username
                    user_to_conn[username] = conn

                    # user ro‘yxati (ip yangilash)
                    user_list[:] = [u for u in user_list if u['username'] != username]
                    user_list.append({"username": username, "ip": addr[0]})

                    # System message
                    broadcast({
                        "type": "system",
                        "message": f"✅ {username} chatga qo'shildi",
                        "timestamp": _now()
                    })
                    broadcast_user_list()

                    # tarixni yuborish
                    for msg in chat_history:
                        send_json(conn, msg)

                # ===== TEXT MESSAGE =====
                elif t == 'text':
                    if not username:
                        continue
                    msg_id = next_msg_id
                    next_msg_id += 1

                    reply_info = None
                    if 'reply_to' in m:
                        replied_msg = next((msg for msg in chat_history if msg.get('msg_id') == m['reply_to']), None)
                        if replied_msg:
                            reply_info = {
                                'sender': replied_msg.get('username', 'Unknown'),
                                'text': replied_msg.get('message', '')[:100]
                            }

                    msg = {
                        "type": "text",
                        "msg_id": msg_id,
                        "username": username,
                        "message": m.get('message', ''),
                        "timestamp": _now(),
                        "edited": False
                    }
                    if reply_info:
                        msg['reply_info'] = reply_info

                    chat_history.append(msg)
                    broadcast(msg)

                # ===== EDIT MESSAGE =====
                elif t == 'edit':
                    if not username:
                        continue
                    msg_id = m.get('msg_id')
                    new_text = m.get('message', '')
                    if not new_text:
                        continue
                    target = next((msg for msg in chat_history if msg.get('msg_id') == msg_id), None)
                    if target and target.get('username') == username:
                        target['message'] = new_text
                        target['edited'] = True
                        target['timestamp'] = _now()
                        broadcast({
                            "type": "edit",
                            "msg_id": msg_id,
                            "message": new_text,
                            "timestamp": target['timestamp']
                        })

                # ===== DELETE MESSAGE =====
                elif t == 'delete':
                    if not username:
                        continue
                    msg_id = m.get('msg_id')
                    if msg_id is None:
                        continue
                    # faqat o‘z xabarini o‘chirish
                    target = next((msg for msg in chat_history if msg.get('msg_id') == msg_id), None)
                    if target and target.get('username') == username:
                        chat_history[:] = [msg for msg in chat_history if msg.get('msg_id') != msg_id]
                        broadcast({"type": "delete", "msg_id": msg_id})

                # ===== FILE =====
                elif t == 'file':
                    if not username:
                        continue
                    filename = safe_filename(m.get('filename', 'file'))
                    data_b64 = m.get('file_data', '')
                    if not data_b64:
                        continue
                    file_bytes = base64.b64decode(data_b64)

                    safe_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{filename}"
                    with open(os.path.join(FILE_STORAGE, safe_name), 'wb') as f:
                        f.write(file_bytes)

                    msg_id = next_msg_id
                    next_msg_id += 1

                    msg = {
                        "type": "file",
                        "msg_id": msg_id,
                        "username": username,
                        "filename": safe_name,
                        "file_data": data_b64,
                        "timestamp": _now()
                    }
                    chat_history.append(msg)
                    broadcast(msg)

                # ===== AUDIO =====
                elif t == 'audio':
                    if not username:
                        continue
                    filename = safe_filename(m.get('filename', 'voice.wav'))
                    data_b64 = m.get('data', '')
                    if not data_b64:
                        continue
                    audio_bytes = base64.b64decode(data_b64)

                    safe_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{filename}"
                    with open(os.path.join(FILE_STORAGE, safe_name), 'wb') as f:
                        f.write(audio_bytes)

                    msg_id = next_msg_id
                    next_msg_id += 1

                    msg = {
                        "type": "audio",
                        "msg_id": msg_id,
                        "username": username,
                        "filename": safe_name,
                        "data": data_b64,
                        "timestamp": _now(),
                        "duration": m.get('duration', 0)
                    }
                    chat_history.append(msg)
                    broadcast(msg)

                # ===== STICKER =====
                elif t == 'sticker':
                    if not username:
                        continue
                    msg_id = next_msg_id
                    next_msg_id += 1
                    msg = {
                        "type": "sticker",
                        "msg_id": msg_id,
                        "username": username,
                        "sticker_id": m.get('sticker_id', ''),
                        "timestamp": _now()
                    }
                    chat_history.append(msg)
                    broadcast(msg)

                # ===== PROFILE UPDATE =====
                elif t == 'profile':
                    if not username:
                        continue
                    profiles[username] = {
                        'first_name': m.get('first_name', ''),
                        'last_name': m.get('last_name', ''),
                        'bio': m.get('bio', ''),
                        'avatar_b64': m.get('avatar_b64', '')
                    }
                    broadcast({"type": "profile", "username": username, "profile": profiles[username]})
                    broadcast_user_list()

                # ======= WEBRTC SIGNALING =======
                # t == call_offer:   {type, to, sdp, media: "audio"|"video"}
                elif t == 'call_offer':
                    if not username:
                        continue
                    target = m.get('to')
                    if not target:
                        send_json(conn, {"type": "error", "message": "call_offer.to required"})
                        continue
                    # bandlik tekshiruvi
                    if in_call_with.get(username) or in_call_with.get(target):
                        # kim band bo‘lsa, busy
                        send_to_user(username, {"type": "call_busy", "to": target})
                        send_to_user(target, {"type": "call_busy", "from": username})
                        continue
                    # forward to target
                    ok = send_to_user(target, {
                        "type": "call_offer",
                        "from": username,
                        "sdp": m.get('sdp'),
                        "media": m.get('media', 'video'),
                        "timestamp": _now()
                    })
                    if not ok:
                        send_json(conn, {"type": "call_unavailable", "to": target})

                # t == call_answer:  {type, to, sdp, accept: True|False}
                elif t == 'call_answer':
                    if not username:
                        continue
                    target = m.get('to')
                    if not target:
                        continue
                    accept = bool(m.get('accept', True))
                    # forward answer
                    ok = send_to_user(target, {
                        "type": "call_answer",
                        "from": username,
                        "sdp": m.get('sdp'),
                        "accept": accept,
                        "timestamp": _now()
                    })
                    if ok and accept:
                        # ikkisini band deb belgilaymiz
                        in_call_with[username] = target
                        in_call_with[target] = username

                # t == ice_candidate: {type, to, candidate}
                elif t == 'ice_candidate':
                    if not username:
                        continue
                    target = m.get('to')
                    if not target:
                        continue
                    send_to_user(target, {
                        "type": "ice_candidate",
                        "from": username,
                        "candidate": m.get('candidate')
                    })

                # t == call_end:     {type, to, reason}
                elif t == 'call_end':
                    if not username:
                        continue
                    target = m.get('to')
                    if target:
                        send_to_user(target, {
                            "type": "call_end",
                            "from": username,
                            "reason": m.get('reason', 'hangup'),
                            "timestamp": _now()
                        })
                        # bandlikni yechish
                        if in_call_with.get(username) == target:
                            in_call_with.pop(username, None)
                        if in_call_with.get(target) == username:
                            in_call_with.pop(target, None)

                # t == ring: (ixtiyoriy push/bildirshnoma ko‘rinishi)
                elif t == 'ring':
                    # {type:"ring", to:"Ali", preview:"..."}
                    target = m.get('to')
                    if target:
                        send_to_user(target, {
                            "type": "ring",
                            "from": username,
                            "preview": m.get('preview', ''),
                            "timestamp": _now()
                        })

                # noma’lum tur
                else:
                    # ignora
                    pass

    except Exception as e:
        # istalgan xato — sessiya yopiladi
        # print qilamiz (minimal log)
        print(f"[!] Error: {e}")

    finally:
        # tozalash
        try:
            conn.close()
        except:
            pass
        # clients ro‘yxatidan o‘chirish
        for pair in list(clients):
            if pair[0] is conn:
                clients.remove(pair)
        # presence tozalash
        if conn in conn_to_user:
            u = conn_to_user.pop(conn)
            user_to_conn.pop(u, None)
            _handle_disconnect_username(u)

# ====== SERVER START ======
def start_server():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((HOST, PORT))
    s.listen(50)
    print(f"[SERVER] {HOST}:{PORT} ishga tushdi (chat + WebRTC signaling)...")
    while True:
        c, a = s.accept()
        threading.Thread(target=handle_client, args=(c, a), daemon=True).start()

if __name__ == '__main__':
    start_server()
