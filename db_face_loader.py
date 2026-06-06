import psycopg2
import pickle

def load_faces_from_db():
    conn = psycopg2.connect(
        host="localhost",   # or localhost if same machine
        database="sentinelface",
        user="postgres",
        password="postgres",
        port=5432
    )
#192.168.1.4
    cur = conn.cursor()

    cur.execute("""
        SELECT e.name, f.encoding
        FROM face_encodings f
        JOIN employees e ON f.employee_id = e.id
        WHERE e.status = 'active'
    """)

    known_face_encodings = []
    known_face_names = []

    for name, encoding_bytes in cur.fetchall():
        encoding = pickle.loads(encoding_bytes)
        known_face_encodings.append(encoding)
        known_face_names.append(name)

    cur.close()
    conn.close()

    return known_face_encodings, known_face_names
