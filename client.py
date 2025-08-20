# client.py
import customtkinter as ctk
import tkinter as tk
from tkinter import filedialog, messagebox
from PIL import Image
import socket, threading, json, os, sys, io, base64, time
from pathlib import Path
from datetime import datetime

# Optional deps
AUDIO_OK = True
try:
    import sounddevice as sd
    import soundfile as sf
    import numpy as np
except Exception:
    AUDIO_OK = False

STT_OK = True
try:
    import speech_recognition as sr
    from pydub import AudioSegment
except Exception:
    STT_OK = False

NOTIFY_OK = True
try:
    from plyer import notification
except Exception:
    NOTIFY_OK = False

# ------------- SETTINGS -------------
SERVER_HOST = "10.65.0.165"
SERVER_PORT = 8888
LINE_SEP = "\n"

APP_NAME = "Akfa Chat"
THEME = "system"  # system|light|dark

ROOT = Path(__file__).resolve().parent
DOWNLOAD_DIR = Path.home() / "Downloads"
STICKERS_DIR = ROOT / "stickers"      # place sticker images here

DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
STICKERS_DIR.mkdir(parents=True, exist_ok=True)

# ------------- HELPERS -------------
def fmt_time(sec: float) -> str:
    try:
        sec = int(max(0, sec))
    except Exception:
        sec = 0
    m = sec // 60
    s = sec % 60
    return f"{m:02d}:{s:02d}"

def safe_open(path: str):
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)
        elif sys.platform == "darwin":
            os.system(f'open "{path}"')
        else:
            os.system(f'xdg-open "{path}"')
    except Exception as e:
        messagebox.showerror("Open error", str(e))

def os_notify(title: str, message: str):
    if NOTIFY_OK:
        try:
            notification.notify(title=title, message=message, app_name=APP_NAME, timeout=3)
        except Exception:
            pass

# ------------- UI BUBBLES -------------
class Bubble(ctk.CTkFrame):
    """Simple bubble for text/file/image"""
    def __init__(self, master, align='left', meta='', avatar=None):
        super().__init__(master, corner_radius=14, fg_color="transparent")
        self.align = align
        self.row = ctk.CTkFrame(self, fg_color="transparent")
        self.row.grid(sticky="ew", padx=6, pady=3)
        body_color = "#DCF8C6" if align == "right" else "#FFFFFF"
        self.inner = ctk.CTkFrame(self.row, corner_radius=14, fg_color=body_color)
        side = 1 if align == "right" else 0
        self.inner.grid(row=0, column=side, sticky=("e" if align == "right" else "w"))
        if avatar is not None and align == "left":
            ctk.CTkLabel(self.row, text="", image=avatar).grid(row=0, column=0, padx=(6, 4), pady=6)
        self.content = ctk.CTkFrame(self.inner, fg_color="transparent")
        self.content.grid(row=0, column=0, padx=10, pady=8, sticky="w")
        self.meta_lbl = ctk.CTkLabel(self.inner, text=meta, text_color="gray50", font=("Segoe UI", 10))
        self.meta_lbl.grid(row=1, column=0, sticky="e", padx=10, pady=(0, 6))

class AudioBubble(Bubble):
    """Round play/pause + progress + time"""
    def __init__(self, master, audio_path, total_sec, on_transcribe=None, **kw):
        super().__init__(master, **kw)
        self.audio_path = audio_path
        self.total = float(total_sec or 0)
        self.on_transcribe = on_transcribe
        self.playing = False
        self.stream = None
        self.cursor = 0
        self.fs = None
        self.data = None

        # UI
        row = ctk.CTkFrame(self.content, fg_color="transparent")
        row.pack(fill="x")
        self.play_btn = ctk.CTkButton(row, width=42, height=42, corner_radius=21,
                                      text="▶", command=self.toggle, fg_color="#19764A")
        self.play_btn.pack(side="left", padx=(0, 8))
        self.prog = ctk.CTkProgressBar(row, width=280)
        self.prog.set(0)
        self.prog.pack(side="left", padx=6, pady=4)
        self.t_lbl = ctk.CTkLabel(row, text=f"00:00 / {fmt_time(self.total)}", font=("Segoe UI", 11))
        self.t_lbl.pack(side="left", padx=8)
        if STT_OK:
            self.txt_btn = ctk.CTkButton(self.content, text="Text", width=64,
                                         command=lambda: self.on_transcribe and self.on_transcribe(self.audio_path))
            self.txt_btn.pack(anchor="w", pady=(6, 0))
        self._after_id = None

    def toggle(self):
        if not AUDIO_OK:
            messagebox.showinfo("Audio", "Audio kutubxonalari o'rnatilmagan (sounddevice/soundfile).")
            return
        if self.playing:
            self.stop()
        else:
            self.play()

    def _tick_ui(self):
        if not self.playing:
            return
        elapsed = self.cursor / self.fs if self.fs else 0
        self.t_lbl.configure(text=f"{fmt_time(elapsed)} / {fmt_time(self.total)}")
        frac = 0 if self.total <= 0 else min(1.0, elapsed / self.total)
        self.prog.set(frac)
        self._after_id = self.after(150, self._tick_ui)

    def play(self):
        try:
            data, self.fs = sf.read(self.audio_path, dtype="float32", always_2d=True)
            self.data = data
            self.cursor = 0
        except Exception as e:
            messagebox.showerror("Audio", f"Read error: {e}")
            return

        def cb(outdata, frames, time_info, status):
            if status:
                pass
            remain = self.data.shape[0] - self.cursor
            ch = self.data.shape[1]
            n = min(frames, remain)
            if n > 0:
                outdata[:n, :ch] = self.data[self.cursor:self.cursor+n]
                if ch < outdata.shape[1]:
                    outdata[:n, ch:] = 0
                self.cursor += n
            if n < frames:
                outdata[n:] = 0
                raise sd.CallbackStop

        try:
            self.stream = sd.OutputStream(samplerate=self.fs, channels=self.data.shape[1], callback=cb)
            self.stream.start()
            self.playing = True
            self.play_btn.configure(text="⏸")
            self._tick_ui()
            def waiter():
                self.stream.wait()
                self.stop()
            threading.Thread(target=waiter, daemon=True).start()
        except Exception as e:
            messagebox.showerror("Audio", f"Play error: {e}")
            self.stop()

    def stop(self):
        if self.stream:
            try:
                self.stream.stop(); self.stream.close()
            except Exception:
                pass
        self.stream = None
        self.playing = False
        self.play_btn.configure(text="▶")
        if self._after_id:
            try: self.after_cancel(self._after_id)
            except Exception: pass
        if self.total:
            elapsed = self.cursor / self.fs if self.fs else 0
            self.prog.set(min(1.0, elapsed / self.total if self.total else 0))
            self.t_lbl.configure(text=f"{fmt_time(elapsed)} / {fmt_time(self.total)}")

class ChatClient(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode(THEME)
        ctk.set_default_color_theme("blue")
        self.title(APP_NAME)
        self.geometry("1280x780")

        # state
        self.sock = None
        self.connected = False
        self.buffer = ""
        self.username = None
        self.profiles = {}      # username -> profile
        self.avatars = {}       # username -> CTkImage
        self.messages = []      # (msg_id, widget)
        self.next_msg_id = 1
        self.reply_info = None
        self.in_call_with = set()

        # audio record
        self.rec_stream = None
        self.rec_fs = 44100
        self.rec_frames = []

        # build UI
        self._build_top()
        self._build_body()
        self._build_bottom()
        self._build_emoji_stickers()

    # ---------- Calls (placeholders / signaling) ----------
    def start_voice_call(self):
        self._start_call("audio")

    def start_video_call(self):
        self._start_call("video")

    def _start_call(self, media_type: str):
        if not self.connected:
            messagebox.showerror("Error", "Serverga ulangan emassiz")
            return
        selected = self._get_selected_user()
        if not selected:
            messagebox.showerror("Error", "Foydalanuvchini tanlang")
            return
        target = selected["username"]
        if target == self.username:
            messagebox.showerror("Error", "O'zingizga qo'ng'iroq qila olmaysiz")
            return
        if target in self.in_call_with:
            messagebox.showinfo("Call", "Foydalanuvchi band")
            return
        # send signaling offer placeholder
        self._send({
            "type": "call_offer",
            "to": target,
            "sdp": "dummy_sdp",
            "media": media_type
        })
        self._show_call_popup(target, media_type, state="outgoing")

    def _get_selected_user(self):
        # returns first user in list for now (you can change to real selection)
        children = self.users_frame.winfo_children()
        for child in children:
            # label text format: "username  |  ip"
            for w in child.winfo_children():
                if isinstance(w, ctk.CTkLabel):
                    text = w.cget("text")
                    if " | " in text:
                        username = text.split(" | ")[0].strip()
                        return {"username": username}
        return None

    def _show_call_popup(self, peer: str, media: str, state: str = "incoming"):
        popup = ctk.CTkToplevel(self)
        popup.title("Qo'ng'iroq")
        popup.geometry("300x200")
        popup.transient(self)
        popup.grab_set()
        if state == "incoming":
            ctk.CTkLabel(popup, text=f"{peer} sizga qo'ng'iroq qilyapti", font=("Segoe UI", 14)).pack(pady=20)
            ctk.CTkButton(popup, text="Javob berish", fg_color="green",
                          command=lambda: self._accept_call(popup, peer, media)).pack(pady=6)
            ctk.CTkButton(popup, text="Bekor qilish", fg_color="red", command=popup.destroy).pack(pady=6)
        else:
            ctk.CTkLabel(popup, text=f"{peer}ga {media} qo'ng'iroq jo'natilmoqda...", font=("Segoe UI", 14)).pack(pady=20)
            ctk.CTkButton(popup, text="Bekor qilish", command=lambda: self._cancel_call(popup, peer)).pack(pady=6)

    def _accept_call(self, popup, peer: str, media: str):
        popup.destroy()
        self._send({
            "type": "call_answer",
            "to": peer,
            "sdp": "dummy_sdp_answer",
            "accept": True
        })
        messagebox.showinfo("Call", "Qo'ng'iroq boshlandi (signaling orqali).")

    def _cancel_call(self, popup, peer: str):
        popup.destroy()
        self._send({"type": "call_end", "to": peer, "reason": "cancelled"})

    # ---------- TOP ----------
    def _build_top(self):
        top = ctk.CTkFrame(self)
        top.pack(fill="x", padx=10, pady=(10, 4))
        ctk.CTkLabel(top, text="💬 Akfa Medline", font=("Segoe UI", 20, "bold")).pack(side="left", padx=8)
        self.name_entry = ctk.CTkEntry(top, placeholder_text="Username", width=200)
        self.name_entry.pack(side="left", padx=6)
        ctk.CTkButton(top, text="Connect", command=self.connect).pack(side="left", padx=6)
        ctk.CTkButton(top, text="My Profile", command=self.edit_profile).pack(side="left", padx=6)
        self.theme = ctk.CTkSegmentedButton(top, values=["System", "Light", "Dark"], command=self._set_theme)
        self.theme.set("System"); self.theme.pack(side="right", padx=6)

    def _set_theme(self, v):
        ctk.set_appearance_mode(v.lower())

    # ---------- BODY ----------
    def _build_body(self):
        body = ctk.CTkFrame(self); body.pack(fill="both", expand=True, padx=10, pady=6)
        left = ctk.CTkFrame(body, width=270); left.pack(side="left", fill="y", padx=(0,8), pady=8)
        ctk.CTkLabel(left, text="Users", font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=8, pady=6)
        self.users_frame = ctk.CTkScrollableFrame(left, width=250, height=620); self.users_frame.pack(fill="y", padx=6, pady=(0,6))
        center = ctk.CTkFrame(body); center.pack(side="left", fill="both", expand=True, pady=8)
        self.msg_area = ctk.CTkScrollableFrame(center); self.msg_area.pack(fill="both", expand=True, padx=8, pady=(6,6))
        self.reply_frame = None

    # ---------- BOTTOM ----------
    def _build_bottom(self):
        bottom = ctk.CTkFrame(self); bottom.pack(fill="x", padx=10, pady=(0,10)); bottom.grid_columnconfigure(0, weight=1)
        self.msg_entry = ctk.CTkEntry(bottom, placeholder_text="Type a message…"); self.msg_entry.grid(row=0, column=0, sticky="ew", padx=(8,6), pady=6)
        self.msg_entry.bind("<Return>", self.send_message)
        ctk.CTkButton(bottom, text="Send", command=self.send_message, width=90).grid(row=0, column=1, padx=4)
        ctk.CTkButton(bottom, text="File", command=self.send_file, width=90).grid(row=0, column=2, padx=4)
        ctk.CTkButton(bottom, text="Emoji/Stickers", command=self.toggle_emoji, width=130).grid(row=0, column=3, padx=4)
        self.rec_btn = ctk.CTkButton(bottom, text=("Record" if AUDIO_OK else "(no audio)"),
                                     state=("normal" if AUDIO_OK else "disabled"),
                                     command=self.toggle_record, width=110)
        self.rec_btn.grid(row=0, column=4, padx=4)
        self.call_btn = ctk.CTkButton(bottom, text="📞 Call", command=self.start_voice_call); self.vid_btn  = ctk.CTkButton(bottom, text="🎥 Video", command=self.start_video_call)
        self.call_btn.grid(row=0, column=5, padx=4); self.vid_btn.grid(row=0, column=6, padx=4)

    # ---------- EMOJI / STICKERS ----------
    def _build_emoji_stickers(self):
        self.emoji_panel = ctk.CTkFrame(self)
        tabs = ctk.CTkTabview(self.emoji_panel, width=600, height=220); tabs.pack(fill="both", expand=True, padx=6, pady=6)
        t1 = tabs.add("Emoji"); ewrap = ctk.CTkScrollableFrame(t1); ewrap.pack(fill="both", expand=True, padx=6, pady=6)
        emojis = ['😀','😁','😂','🤣','😊','😍','😎','🤝','👍','🙏','🔥','🎉','💯','📎','📷','🎙️','🥳','🤩','😇','😜']
        row = ctk.CTkFrame(ewrap); row.pack(padx=4, pady=4, fill="x")
        for i, e in enumerate(emojis, 1):
            ctk.CTkButton(row, width=40, text=e, command=lambda x=e: self.insert_emoji(x)).pack(side="left", padx=4, pady=4)
            if i % 12 == 0:
                row = ctk.CTkFrame(ewrap); row.pack(padx=4, pady=4, fill="x")
        t2 = tabs.add("Stickers"); swrap = ctk.CTkScrollableFrame(t2); swrap.pack(fill="both", expand=True, padx=6, pady=6)
        self._stickers = []
        for p in STICKERS_DIR.glob("*.*"):
            if p.suffix.lower() not in [".png", ".webp", ".jpg", ".jpeg"]:
                continue
            try:
                img = Image.open(p).convert("RGBA"); img.thumbnail((120,120))
                cimg = ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
                btn = ctk.CTkButton(swrap, text="", image=cimg, width=img.width+16, height=img.height+16,
                                    corner_radius=18, fg_color="#e9eef8", command=lambda path=str(p): self.send_sticker(path))
                btn.pack(side="left", padx=8, pady=8)
                self._stickers.append((p, cimg))
            except Exception:
                continue
        self.emoji_panel.pack_forget()

    # ========== Networking ==========
    def connect(self):
        if self.connected:
            return
        name = self.name_entry.get().strip()
        if not name:
            messagebox.showerror("Error", "Username kiriting")
            return
        self.username = name
        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.connect((SERVER_HOST, SERVER_PORT))
            self.connected = True
            self._send({"type": "join", "username": self.username})
            threading.Thread(target=self.reader_loop, daemon=True).start()
            self.add_system("✅ Connected")
        except Exception as e:
            messagebox.showerror("Connection", str(e))

    def _send(self, payload):
        if not self.connected:
            return
        try:
            self.sock.sendall((json.dumps(payload) + LINE_SEP).encode("utf-8"))
        except Exception as e:
            messagebox.showerror("Send error", str(e))

    def reader_loop(self):
        try:
            while self.connected:
                data = self.sock.recv(65536)
                if not data:
                    break
                try:
                    self.buffer += data.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                while LINE_SEP in self.buffer:
                    line, self.buffer = self.buffer.split(LINE_SEP, 1)
                    if not line.strip():
                        continue
                    try:
                        m = json.loads(line)
                        self.handle_message(m)
                    except json.JSONDecodeError:
                        continue
        finally:
            self.connected = False
            self.add_system("⚠️ Disconnected")

    # ========== Incoming handlers ==========
    def handle_message(self, m):
        t = m.get("type")
        if t == "userlist":
            self.profiles = m.get("profiles", {})
            self.render_userlist(m.get("users", []))
        elif t == "profile":
            self.profiles[m.get("username")] = m.get("profile", {})
            self.render_userlist([{"username": u, "ip": ""} for u in self.profiles.keys()])
        elif t == "text":
            self.add_text(m.get("username"), m.get("message",""), m.get("timestamp",""),
                          msg_id=m.get("msg_id"), is_edited=m.get("edited", False),
                          reply_info=m.get("reply_info"))
            if m.get("username") != self.username:
                os_notify("Yangi xabar", f"{m.get('username')}: {m.get('message','')}")
        elif t == "file":
            self.add_file(m)
            if m.get("username") != self.username:
                os_notify("Fayl", f"{m.get('username')} fayl yubordi")
        elif t == "audio":
            self.add_audio(m)
            if m.get("username") != self.username:
                os_notify("Audio", f"{m.get('username')} ovozli xabar")
        elif t == "edit":
            self.update_message_text(m["msg_id"], m["message"], edited=True)
        elif t == "delete":
            self.delete_message_ui(m["msg_id"])
        elif t == "call_offer":
            # incoming call (simple popup)
            caller = m.get("from")
            media = m.get("media", "audio")
            self._show_call_popup(caller, media, state="incoming")
        elif t == "call_answer":
            # accepted/declined
            if m.get("accept"):
                messagebox.showinfo("Call", f"{m.get('from')} qabul qildi. (signaling ishlaydi)")
            else:
                messagebox.showinfo("Call", f"{m.get('from')} rad etdi.")
        elif t == "ice_candidate":
            # placeholder for WebRTC ICE candidate
            pass
        elif t == "call_end":
            messagebox.showinfo("Call", f"Call ended: {m.get('reason','hangup')}")
        elif t == "system":
            self.add_system(m.get("message",""))
        elif t == "error":
            messagebox.showerror("Server", m.get("message"))

    # ========== Avatars ==========
    def avatar_for(self, username, size=(32,32)):
        if username in self.avatars:
            return self.avatars[username]
        p = self.profiles.get(username)
        if p and p.get("avatar_b64"):
            try:
                b = base64.b64decode(p["avatar_b64"])
                img = Image.open(io.BytesIO(b)).resize(size)
                cimg = ctk.CTkImage(light_image=img, dark_image=img, size=size)
                self.avatars[username] = cimg
                return cimg
            except Exception:
                pass
        return None

    # ========== UI add ==========
    def add_system(self, text):
        b = Bubble(self.msg_area, align="left", meta="System")
        ctk.CTkLabel(b.content, text=text, font=("Segoe UI", 13)).pack(anchor="w")
        b.pack(fill="x", anchor="w")
        try: self.msg_area._parent_canvas.yview_moveto(1)
        except Exception: pass

    def add_text(self, username, text, ts, msg_id=None, is_edited=False, reply_info=None):
        if msg_id is None:
            msg_id = self.next_msg_id; self.next_msg_id += 1
        align = "right" if username == self.username else "left"
        meta = f"{username} • {ts}"
        av = self.avatar_for(username)
        b = Bubble(self.msg_area, align=align, meta=meta, avatar=av)
        if reply_info:
            r = ctk.CTkFrame(b.content, fg_color="#eef4ff", corner_radius=8); r.pack(fill="x", padx=(0,0), pady=(0,6))
            ctk.CTkLabel(r, text=f"↩️ {reply_info.get('sender','')}", text_color="blue", font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=6, pady=(4,0))
            rep = (reply_info.get("text","") or "Voice message")
            if len(rep) > 60: rep = rep[:60] + "…"
            ctk.CTkLabel(r, text=rep, text_color="gray30", font=("Segoe UI", 10)).pack(anchor="w", padx=6, pady=(0,6))
        txt = ctk.CTkLabel(b.content, text=text, justify="left", wraplength=520, font=("Segoe UI", 13)); txt.pack(anchor="w")
        if is_edited: ctk.CTkLabel(b.content, text="• edited", text_color="gray50", font=("Segoe UI", 10)).pack(anchor="w")

        pop = tk.Menu(self, tearoff=False)
        if username == self.username:
            pop.add_command(label="✏️ Edit", command=lambda mid=msg_id, old=text: self.edit_message(mid, old))
            pop.add_command(label="🗑 Delete", command=lambda mid=msg_id: self.delete_message(mid))
        pop.add_command(label="↩️ Reply", command=lambda mid=msg_id: self.reply_to_message(mid, username, text))
        def show_popup(e):
            try: pop.tk_popup(e.x_root, e.y_root)
            finally: pop.grab_release()
        b.inner.bind("<Button-3>", show_popup); txt.bind("<Button-3>", show_popup)
        b.pack(fill="x", anchor=("e" if align=="right" else "w"))
        self.messages.append((msg_id, b))
        try: self.msg_area._parent_canvas.yview_moveto(1)
        except Exception: pass

    def add_file(self, m):
        username = m.get("username"); ts = m.get("timestamp",""); name = m.get("filename","file")
        data_b64 = m.get("file_data","")
        path = str(DOWNLOAD_DIR / name)
        try:
            with open(path, "wb") as f:
                f.write(base64.b64decode(data_b64))
        except Exception as e:
            self.add_system(f"File save error: {e}"); return
        align = "right" if username == self.username else "left"
        meta = f"{username} • {ts}"
        av = self.avatar_for(username)
        msg_id = m.get("msg_id", self.next_msg_id)
        try: self.next_msg_id = max(self.next_msg_id, int(msg_id)+1 if msg_id else self.next_msg_id)
        except Exception: pass
        b = Bubble(self.msg_area, align=align, meta=meta, avatar=av)
        is_img = name.lower().endswith((".png",".jpg",".jpeg",".gif",".bmp",".webp"))
        if is_img:
            try:
                img = Image.open(path); img.thumbnail((420,420))
                cimg = ctk.CTkImage(light_image=img, dark_image=img, size=img.size)
                lbl = ctk.CTkLabel(b.content, image=cimg, text=""); lbl.image = cimg; lbl.pack(anchor="w", padx=2, pady=2)
                lbl.bind("<Button-1>", lambda e, p=path: safe_open(p))
            except Exception:
                ctk.CTkLabel(b.content, text=name, font=("Segoe UI", 13, "bold")).pack(anchor="w")
        else:
            ctk.CTkLabel(b.content, text=f"📎 {name}", font=("Segoe UI", 13, "bold")).pack(anchor="w")
            ctk.CTkButton(b.content, text="Open", command=lambda p=path: safe_open(p), width=90).pack(anchor="w", pady=(6,0))
        pop = tk.Menu(self, tearoff=False)
        if username == self.username:
            pop.add_command(label="🗑 Delete", command=lambda mid=msg_id: self.delete_message(mid))
        pop.add_command(label="↩️ Reply", command=lambda mid=msg_id: self.reply_to_message(mid, username, name))
        b.inner.bind("<Button-3>", lambda e: (pop.tk_popup(e.x_root, e.y_root), pop.grab_release()))
        b.pack(fill="x", anchor=("e" if align=="right" else "w"))
        self.messages.append((msg_id, b))
        try: self.msg_area._parent_canvas.yview_moveto(1)
        except Exception: pass

    def add_audio(self, m):
        username = m.get("username"); ts = m.get("timestamp",""); name = m.get("filename","voice.wav")
        data_b64 = m.get("data","")
        path = str(DOWNLOAD_DIR / name)
        try:
            with open(path, "wb") as f:
                f.write(base64.b64decode(data_b64))
        except Exception as e:
            self.add_system(f"Audio save error: {e}"); return
        total = 0.0
        try:
            if AUDIO_OK:
                with sf.SoundFile(path) as f:
                    total = float(len(f) / f.samplerate)
        except Exception:
            pass
        align = "right" if username == self.username else "left"
        meta = f"{username} • {ts}"
        av = self.avatar_for(username)
        msg_id = m.get("msg_id", self.next_msg_id)
        try: self.next_msg_id = max(self.next_msg_id, int(msg_id)+1 if msg_id else self.next_msg_id)
        except Exception: pass
        b = AudioBubble(self.msg_area, audio_path=path, total_sec=total,
                        on_transcribe=self.transcribe_audio,
                        align=align, meta=meta, avatar=av)
        pop = tk.Menu(self, tearoff=False)
        if username == self.username:
            pop.add_command(label="🗑 Delete", command=lambda mid=msg_id: self.delete_message(mid))
        pop.add_command(label="↩️ Reply", command=lambda mid=msg_id: self.reply_to_message(mid, username, "Voice message"))
        b.inner.bind("<Button-3>", lambda e: (pop.tk_popup(e.x_root, e.y_root), pop.grab_release()))
        b.pack(fill="x", anchor=("e" if align=="right" else "w"))
        self.messages.append((msg_id, b))
        try: self.msg_area._parent_canvas.yview_moveto(1)
        except Exception: pass

    # ========== Input / send ==========
    def insert_emoji(self, e):
        self.msg_entry.insert("end", e)

    def toggle_emoji(self):
        if self.emoji_panel.winfo_ismapped():
            self.emoji_panel.pack_forget()
        else:
            self.emoji_panel.pack(fill="x", padx=10, pady=(0,8))

    def send_message(self, event=None):
        text = self.msg_entry.get().strip()
        if not text or not self.connected:
            return
        payload = {"type": "text", "message": text, "timestamp": self._now()}
        if self.reply_info:
            payload["reply_to"] = self.reply_info["msg_id"]
            payload["reply_info"] = {"sender": self.reply_info["sender"], "text": self.reply_info["text"]}
            self.clear_reply()
        self._send(payload)
        self.msg_entry.delete(0, "end")

    def clear_reply(self):
        if self.reply_frame:
            self.reply_frame.destroy(); self.reply_frame = None
        self.reply_info = None

    def send_file(self):
        if not self.connected:
            return
        path = filedialog.askopenfilename()
        if not path:
            return
        with open(path, "rb") as f:
            data_b64 = base64.b64encode(f.read()).decode("utf-8")
        self._send({"type": "file", "filename": os.path.basename(path), "file_data": data_b64, "timestamp": self._now()})

    # ========== Recording / STT ==========
    def toggle_record(self):
        if not AUDIO_OK:
            messagebox.showinfo("Audio", "sounddevice/soundfile kerak.")
            return
        if self.rec_stream is None:
            self.rec_btn.configure(text="■ Stop")
            self.rec_frames = []
            self.rec_stream = sd.InputStream(samplerate=self.rec_fs, channels=1, dtype="float32")
            self.rec_stream.start()
            def reader():
                while self.rec_stream:
                    try:
                        data, _ = self.rec_stream.read(1024)
                        self.rec_frames.append(data.copy())
                    except Exception:
                        break
            threading.Thread(target=reader, daemon=True).start()
        else:
            self.rec_btn.configure(text="Record")
            try:
                self.rec_stream.stop(); self.rec_stream.close()
            except Exception: pass
            self.rec_stream = None
            if not self.rec_frames:
                return
            audio = np.concatenate(self.rec_frames, axis=0)
            buf = io.BytesIO()
            sf.write(buf, audio, self.rec_fs, format="WAV")
            data_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
            self._send({"type":"audio","filename":"voice_note.wav","data":data_b64,"timestamp":self._now()})

    def transcribe_audio(self, path):
        if not STT_OK:
            messagebox.showinfo("STT", "speech_recognition/pydub kerak.")
            return
        try:
            wav = path
            if not path.lower().endswith(".wav"):
                audio = AudioSegment.from_file(path)
                wav = str(DOWNLOAD_DIR / "tmp_stt.wav"); audio.export(wav, format="wav")
            r = sr.Recognizer()
            with sr.AudioFile(wav) as src:
                audio = r.record(src)
                text = r.recognize_google(audio, language="uz-UZ")
            messagebox.showinfo("Transcription", text)
        except Exception as e:
            messagebox.showerror("STT Error", str(e))

    # ========== Reply / Edit / Delete ==========
    def edit_message(self, msg_id, old_text):
        new_text = ctk.CTkInputDialog(text="Edit message:", title="Edit").get_input()
        if new_text and new_text.strip():
            self._send({"type":"edit","msg_id":msg_id,"message":new_text.strip(),"timestamp":self._now()})

    def delete_message(self, msg_id):
        if messagebox.askyesno("Delete", "Delete this message?"):
            self._send({"type":"delete","msg_id":msg_id})

    def reply_to_message(self, msg_id, sender, text):
        if self.reply_frame:
            self.reply_frame.destroy()
        self.reply_frame = ctk.CTkFrame(self.msg_area, fg_color="transparent"); self.reply_frame.pack(fill="x", padx=10, pady=(4,0))
        prev = text if len(text) <= 40 else text[:40] + "…"
        ctk.CTkLabel(self.reply_frame, text=f"↩️ Replying to {sender}: {prev}", text_color="gray40", font=("Segoe UI", 12)).pack(anchor="w")
        self.reply_info = {"msg_id": msg_id, "sender": sender, "text": text}

    def update_message_text(self, msg_id, new_text, edited=False):
        for i, (mid, widget) in enumerate(self.messages):
            if mid == msg_id:
                usr = None
                try:
                    meta = widget.meta_lbl.cget("text")
                    usr = (meta.split("•")[0]).strip()
                except Exception:
                    pass
                try: widget.destroy()
                except Exception: pass
                align = "right" if usr == self.username else "left"
                b = Bubble(self.msg_area, align=align, meta=f"{usr}", avatar=self.avatar_for(usr))
                ctk.CTkLabel(b.content, text=new_text, justify="left", wraplength=520, font=("Segoe UI", 13)).pack(anchor="w")
                ctk.CTkLabel(b.content, text="• edited", text_color="gray50", font=("Segoe UI", 10)).pack(anchor="w")
                b.pack(fill="x", anchor=("e" if align=="right" else "w"))
                self.messages[i] = (msg_id, b)
                break

    def delete_message_ui(self, msg_id):
        for mid, w in list(self.messages):
            if mid == msg_id:
                try: w.destroy()
                except Exception: pass
                self.messages = [(i, ww) for i, ww in self.messages if i != msg_id]
                break

    def render_userlist(self, users):
        for w in self.users_frame.winfo_children():
            w.destroy()
        for u in users:
            name = u["username"]
            row = ctk.CTkFrame(self.users_frame, fg_color="transparent"); row.pack(fill="x", padx=6, pady=3)
            av = self.avatar_for(name, size=(28,28))
            if av:
                ctk.CTkLabel(row, image=av, text="").pack(side="left", padx=(6,4))
            ctk.CTkLabel(row, text=f"{name}  |  {u.get('ip','')}", font=("Segoe UI", 12)).pack(side="left", padx=4)

    # ========== Stickers ==========
    def send_sticker(self, path):
        try:
            with open(path, "rb") as f:
                data_b64 = base64.b64encode(f.read()).decode("utf-8")
            self._send({"type":"file","filename":os.path.basename(path),"file_data":data_b64,"timestamp": self._now()})
            self.emoji_panel.pack_forget()
        except Exception as e:
            messagebox.showerror("Sticker", str(e))

    # ========== Profile ==========
    def edit_profile(self):
        if not self.connected:
            messagebox.showinfo("Profile", "Avval serverga ulang.")
            return
        top = ctk.CTkToplevel(self); top.title("My Profile")
        ctk.CTkLabel(top, text="First name").grid(row=0, column=0, sticky="e", padx=8, pady=6)
        ctk.CTkLabel(top, text="Last name").grid(row=1, column=0, sticky="e", padx=8, pady=6)
        ctk.CTkLabel(top, text="Bio").grid(row=2, column=0, sticky="ne", padx=8, pady=6)
        e_fn = ctk.CTkEntry(top); e_ln = ctk.CTkEntry(top); e_bio = ctk.CTkTextbox(top, width=260, height=80)
        e_fn.grid(row=0, column=1, padx=8, pady=6, sticky="w"); e_ln.grid(row=1, column=1, padx=8, pady=6, sticky="w"); e_bio.grid(row=2, column=1, padx=8, pady=6, sticky="w")
        av_holder = {"b64": ""}
        def pick_avatar():
            path = filedialog.askopenfilename(filetypes=[('Images','*.png;*.jpg;*.jpeg;*.webp;*.gif')])
            if not path: return
            with open(path, "rb") as f:
                av_holder["b64"] = base64.b64encode(f.read()).decode("utf-8")
            ctk.CTkLabel(top, text=os.path.basename(path)).grid(row=3, column=1, sticky="w", padx=8, pady=6)
        ctk.CTkButton(top, text="Choose avatar", command=pick_avatar).grid(row=3, column=0, sticky="e", padx=8, pady=6)
        def save():
            self._send({"type":"profile","first_name":e_fn.get().strip(),"last_name":e_ln.get().strip(),"bio":e_bio.get("1.0","end").strip(),"avatar_b64":av_holder["b64"]})
            top.destroy()
        ctk.CTkButton(top, text="Save", command=save).grid(row=4, column=1, sticky="e", padx=8, pady=10)
        top.grab_set()

    # ========== Misc ==========
    def _now(self):
        return datetime.now().strftime("%H:%M")

if __name__ == "__main__":
    app = ChatClient()
    app.mainloop()
