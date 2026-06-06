import cv2
import face_recognition
import numpy as np
import time
import base64
import smtplib
import pyttsx3
import threading
import psycopg2
import pickle
from email.message import EmailMessage
from pathlib import Path
from flask import Flask, render_template
from flask_socketio import SocketIO
from datetime import datetime
import os
import pytz

# ==================================================
# CONFIGURATION
# ==================================================
EMAIL_FROM = "csfinal25@gmail.com"
EMAIL_PASSWORD = "ixupugohhhaxihbz"
EMAIL_TO = "csfinal25@gmail.com"
COOLDOWN = 15  # seconds
QR_COOLDOWN = 15  # QR re-scan cooldown

DB_CONFIG = {
    "host": "localhost",
    #"host": "10.220.116.172",
    "user": "postgres",
    "password": "postgres",
    "port": 5432,
    "dbname": "sentinelface"
}

# ==================================================
# FLASK + SOCKETIO
# ==================================================
app = Flask(__name__)
app.config["SECRET_KEY"] = "sentry-secret"
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

# ==================================================
# PATHS
# ==================================================
EVENTS_FOLDER = "uploads"
os.makedirs(EVENTS_FOLDER, exist_ok=True)

# ==================================================
# VOICE ENGINE (INSTANT & NON-BLOCKING)
# ==================================================
voice_lock = threading.Lock()

def _say_async(text):
    """Worker function to handle speech without blocking the main loop."""
    def run():
        with voice_lock:
            try:
                engine = pyttsx3.init()
                engine.setProperty("rate", 160)
                engine.say(text)
                engine.runAndWait()
                engine.stop()
            except Exception as e:
                print(f"⚠️ Voice error: {e}")

    thread = threading.Thread(target=run)
    thread.daemon = True
    thread.start()

def speak(text):
    if not voice_lock.locked():
        _say_async(text)

# ==================================================
# EMAIL ALERT
# ==================================================
def send_email_alert(subject, image_path):
    try:
        msg = EmailMessage()
        msg["From"] = EMAIL_FROM
        msg["To"] = EMAIL_TO
        msg["Subject"] = subject
        msg.set_content("Intruder detected. Image attached.")

        with open(image_path, "rb") as f:
            msg.add_attachment(
                f.read(),
                maintype="image",
                subtype="jpeg",
                filename=Path(image_path).name
            )

        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(EMAIL_FROM, EMAIL_PASSWORD)
            server.send_message(msg)

    except Exception as e:
        print(f"❌ Email error: {e}")

# ==================================================
# DATABASE HELPERS (TEMP QR)
# ==================================================
def validate_temp_token(token):
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cur = conn.cursor()
        cur.execute("""
            SELECT id, expires_at, status, visitor_name
            FROM temp_access
            WHERE token=%s
        """, (token,))
        row = cur.fetchone()
        cur.close()
        conn.close()

        if not row or row[2] != "active" or datetime.now() > row[1]:
            return False, None

        return True, row[3]

    except Exception as e:
        print("QR validation error:", e)
        return False, None

def mark_token_used(token):
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cur = conn.cursor()
        cur.execute("""
            UPDATE temp_access
            SET status='used'
            WHERE token=%s
        """, (token,))
        conn.commit()
        cur.close()
        conn.close()
    except Exception as e:
        print("QR mark used error:", e)

# ==================================================
# LOAD FACE DATA + EMPLOYEE IDS
# ==================================================
known_encodings = []
known_names = []
name_to_id = {}

print("⌛ Loading face data from PostgreSQL...")
try:
    conn = psycopg2.connect(**DB_CONFIG)
    cur = conn.cursor()
    cur.execute("""
        SELECT e.id, e.name, f.encoding
        FROM face_encodings f
        JOIN employees e ON f.employee_id = e.id
        WHERE e.status = 'active'
    """)
    rows = cur.fetchall()
    
    # Store EVERY encoding individually (NO averaging)
    for emp_id, name, encoding_bytes in rows:
        encoding = pickle.loads(encoding_bytes)

        known_encodings.append(encoding)
        known_names.append(name)

        # keep mapping name -> employee id
        if name not in name_to_id:
            name_to_id[name] = emp_id

        
    cur.close()
    conn.close()
    print(f"✅ Loaded {len(known_names)} known persons")
except Exception as e:
    print(f"❌ DB Load Error: {e}")

# ==================================================
# EVENT LOGGER
# ==================================================
def log_event(employee_id, event_type, description, image_path):
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cur = conn.cursor()
        tz = pytz.timezone("Asia/Kolkata")
        event_time = datetime.now(tz)

        with open(image_path, "rb") as f:
            image_bytes = f.read()

        cur.execute("""
            INSERT INTO events (
                employee_id, event_type, description, image_path, event_image, timestamp
            )
            VALUES (%s, %s, %s, %s, %s, %s)
        """, (
            employee_id, event_type, description, os.path.basename(image_path),
            psycopg2.Binary(image_bytes), event_time
        ))
        conn.commit()
        cur.close()
        conn.close()
    except Exception as e:
        print("❌ Event log error:", e)

# ==================================================
# CAMERA DETECTION LOOP
# ==================================================
def detection_loop():

    PHONE_CAMERA_URL = "http://10.220.116.79:8080/video"
    RECONNECT_DELAY = 3
    READ_TIMEOUT = 5

    STARTUP_DELAY = 5   # seconds to ignore detection
    startup_time = time.time()

    def open_camera():
        print("📱 Connecting to phone camera...")
        cap = cv2.VideoCapture(PHONE_CAMERA_URL, cv2.CAP_FFMPEG)

        if not cap.isOpened():
            print("⚠️ Phone camera not available. Switching to laptop camera...")
            cap = cv2.VideoCapture(0)

        return cap

    video = open_camera()
    last_frame_time = time.time()

    last_seen = {}
    last_qr_seen = {}
    detector = cv2.QRCodeDetector()

    if not video.isOpened():
        print("❌ Cannot access any camera!")
        return

    while True:

        ret, frame = video.read()

        # reconnect if frame fails
        if not ret or frame is None:
            if time.time() - last_frame_time > READ_TIMEOUT:
                print("⚠️ Camera connection lost. Reconnecting...")
                video.release()
                time.sleep(RECONNECT_DELAY)
                video = open_camera()
                last_frame_time = time.time()

            socketio.sleep(0.05)
            continue

        last_frame_time = time.time()

        # -------------------------------------------------
        # ✅ CAMERA WARMUP — SKIP DETECTION FIRST FEW SECONDS
        # -------------------------------------------------
        if time.time() - startup_time < STARTUP_DELAY:
            # still stream video, but do NOT detect anything
            _, buffer = cv2.imencode(".jpg", frame)
            frame_base64 = base64.b64encode(buffer).decode("utf-8")
            socketio.emit("video_frame", {"image": frame_base64})

            socketio.sleep(0.01)
            continue
        # -------------------------------------------------

        # 1. STREAM FRAME TO UI
        _, buffer = cv2.imencode(".jpg", frame)
        frame_base64 = base64.b64encode(buffer).decode("utf-8")
        socketio.emit("video_frame", {"image": frame_base64})

        now = time.time()

        # ===== QR detection (unchanged)
        retval, decoded_infos, points, _ = detector.detectAndDecodeMulti(frame)
        if retval:
            for qr_data in decoded_infos:
                if qr_data and qr_data.startswith("TEMP_ACCESS:"):
                    token = qr_data.split(":")[1]
                    if token in last_qr_seen and now - last_qr_seen[token] < QR_COOLDOWN:
                        continue

                    valid, visitor_name = validate_temp_token(token)
                    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    img_path = f"{EVENTS_FOLDER}/visitor_{timestamp}.jpg"
                    cv2.imwrite(img_path, frame)

                    if valid:
                        socketio.emit('door_trigger', {'status': 'known', 'user': visitor_name})
                        speak(f"Welcome {visitor_name}")
                        log_event(None, "temporary_access", f"Visitor {visitor_name} entered", img_path)
                        mark_token_used(token)
                        last_qr_seen[token] = now
                    else:
                        socketio.emit('door_trigger', {'status': 'unknown'})
                        speak("Invalid QR")
                    continue

        # ===== FACE detection (unchanged)
        small = cv2.resize(frame, (0, 0), fx=0.4, fy=0.4)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)

        locations = face_recognition.face_locations(rgb, model="hog")
        encodings = face_recognition.face_encodings(rgb, locations, model="large", num_jitters=2)

        for face_encoding in encodings:
            name = "Unknown"

            if known_encodings:
                distances = face_recognition.face_distance(known_encodings, face_encoding)
                idx = np.argmin(distances)
                best_dist = distances[idx]

                if best_dist < 0.48:
                    name = known_names[idx]

            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

            if name != "Unknown":
                if name not in last_seen or now - last_seen[name] > COOLDOWN:
                    img_path = f"{EVENTS_FOLDER}/{name}_{timestamp}.jpg"
                    cv2.imwrite(img_path, frame)

                    # Trigger door and welcome voice
                    socketio.emit('door_trigger', {'status': 'known', 'user': name})
                    speak(f"Welcome {name}")

                    # Log entry asynchronously
                    threading.Thread(
                        target=log_event,
                        args=(name_to_id[name], "entry", f"{name} entered", img_path)
                    ).start()

                    # ✅ NEW: tell frontend to redirect to a specific HTML page
                    socketio.emit('redirect_page', {'url': 'workspace'})

                    last_seen[name] = now



            else:
                if "Unknown" not in last_seen or now - last_seen["Unknown"] > COOLDOWN:
                    img_path = f"{EVENTS_FOLDER}/intruder_{timestamp}.jpg"
                    cv2.imwrite(img_path, frame)

                    socketio.emit('door_trigger', {'status': 'unknown'})
                    speak("Warning. Intruder.")

                    threading.Thread(
                        target=log_event,
                        args=(None, "intruder", "Unknown person detected", img_path)
                    ).start()

                    threading.Thread(
                        target=send_email_alert,
                        args=("🚨 INTRUDER ALERT", img_path)
                    ).start()

                    last_seen["Unknown"] = now

        socketio.sleep(0.01)

# ==================================================
# ROUTES
# ==================================================
@app.route("/")
def index():
    return render_template("index.html")

@app.route('/workspace')
def workspace():
    return render_template('workspace.html')

# ==================================================
# MAIN
# ==================================================
if __name__ == "__main__":
    socketio.start_background_task(detection_loop)
    socketio.run(app, host="0.0.0.0", port=5000)