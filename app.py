from flask import Flask, render_template, request, redirect, jsonify, send_from_directory
from PIL import Image, ImageOps
import json
import os
import sqlite3
import time
import uuid

app = Flask(__name__)

UPLOAD_FOLDER = "uploads"
DATA_FILE = "images.json"
SETTINGS_FILE = "settings.json"
DATABASE_FILE = "slideshow.db"

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")
UPLOAD_COOLDOWN_SECONDS = 60

ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
DEFAULT_SETTINGS = {"mode": "single", "interval": 4000}

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024


def connect_db():
    db = sqlite3.connect(DATABASE_FILE)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    return db


def init_db():
    with connect_db() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS images (
                id TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                caption TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                device_id TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_images_created_at
            ON images (created_at DESC)
            """
        )
        db.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_images_device_created
            ON images (device_id, created_at DESC)
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS app_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS likes (
                image_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY (image_id, device_id),
                FOREIGN KEY (image_id) REFERENCES images(id) ON DELETE CASCADE
            )
            """
        )
        db.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_likes_image_id
            ON likes (image_id)
            """
        )
        ensure_version(db)
        migrate_legacy_json(db)


def ensure_version(db):
    row = db.execute(
        "SELECT value FROM app_meta WHERE key = 'content_version'"
    ).fetchone()

    if not row:
        db.execute(
            "INSERT INTO app_meta (key, value) VALUES ('content_version', '1')"
        )


def bump_version(db):
    db.execute(
        """
        INSERT INTO app_meta (key, value)
        VALUES ('content_version', '1')
        ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)
        """
    )


def get_version():
    with connect_db() as db:
        row = db.execute(
            "SELECT value FROM app_meta WHERE key = 'content_version'"
        ).fetchone()
        return int(row["value"]) if row else 1


def load_json(path, default):
    if not os.path.exists(path):
        return default

    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def migrate_legacy_json(db):
    existing = db.execute("SELECT COUNT(*) AS count FROM images").fetchone()["count"]

    if existing == 0 and os.path.exists(DATA_FILE):
        for image in load_json(DATA_FILE, []):
            image_id = image.get("id")

            if not image_id:
                continue

            db.execute(
                """
                INSERT OR IGNORE INTO images (id, url, caption, created_at, device_id)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    image_id,
                    image.get("url") or f"/uploads/{image_id}",
                    image.get("caption", ""),
                    float(image.get("created_at", time.time())),
                    image.get("device_id", ""),
                ),
            )

    if not get_setting_row(db, "mode"):
        settings = load_json(SETTINGS_FILE, DEFAULT_SETTINGS)
        save_settings(settings, db=db, update_version=False)


def get_setting_row(db, key):
    return db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()


def normalize_image(row):
    return {
        "id": row["id"],
        "url": row["url"],
        "caption": row["caption"],
        "created_at": row["created_at"],
        "device_id": row["device_id"],
        "like_count": row["like_count"],
        "liked": bool(row["liked"]),
    }


def load_images(device_id=None):
    with connect_db() as db:
        rows = db.execute(
            """
            SELECT
                images.id,
                images.url,
                images.caption,
                images.created_at,
                images.device_id,
                COUNT(all_likes.device_id) AS like_count,
                MAX(CASE WHEN viewer_likes.device_id IS NULL THEN 0 ELSE 1 END) AS liked
            FROM images
            LEFT JOIN likes AS all_likes
                ON all_likes.image_id = images.id
            LEFT JOIN likes AS viewer_likes
                ON viewer_likes.image_id = images.id
                AND viewer_likes.device_id = ?
            GROUP BY images.id
            ORDER BY images.created_at DESC
            """,
            (device_id or "",),
        ).fetchall()
        return [normalize_image(row) for row in rows]


def load_settings():
    with connect_db() as db:
        rows = db.execute("SELECT key, value FROM settings").fetchall()

    settings = DEFAULT_SETTINGS.copy()

    for row in rows:
        if row["key"] == "interval":
            settings["interval"] = int(row["value"])
        elif row["key"] == "mode":
            settings["mode"] = row["value"]

    return settings


def save_settings(settings, db=None, update_version=True):
    owns_connection = db is None

    if owns_connection:
        db = connect_db()

    try:
        db.execute(
            """
            INSERT INTO settings (key, value)
            VALUES ('mode', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (settings["mode"],),
        )
        db.execute(
            """
            INSERT INTO settings (key, value)
            VALUES ('interval', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (str(settings["interval"]),),
        )

        if update_version:
            bump_version(db)

        if owns_connection:
            db.commit()
    finally:
        if owns_connection:
            db.close()


def allowed_file(filename):
    if "." not in filename:
        return False

    ext = filename.rsplit(".", 1)[-1].lower()
    return ext in ALLOWED_EXTENSIONS


def get_device_id():
    return request.cookies.get("device_id")


def get_or_create_device_id():
    return get_device_id() or str(uuid.uuid4())


def recent_upload_remaining(device_id, now):
    with connect_db() as db:
        row = db.execute(
            """
            SELECT created_at
            FROM images
            WHERE device_id = ? AND created_at > ?
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (device_id, now - UPLOAD_COOLDOWN_SECONDS),
        ).fetchone()

    if not row:
        return 0

    return max(1, int(UPLOAD_COOLDOWN_SECONDS - (now - row["created_at"])))


def process_upload(file, filename):
    temp_path = os.path.join(UPLOAD_FOLDER, f".{filename}.tmp")
    final_path = os.path.join(UPLOAD_FOLDER, filename)
    ext = filename.rsplit(".", 1)[-1].lower()

    file.save(temp_path)

    try:
        with Image.open(temp_path) as image:
            image = ImageOps.exif_transpose(image)
            image.thumbnail((1600, 1600))

            if ext in {"jpg", "jpeg"} and image.mode != "RGB":
                image = image.convert("RGB")
            elif image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGB")

            if ext in {"jpg", "jpeg", "webp"}:
                save_kwargs = {"quality": 85}
            else:
                save_kwargs = {"optimize": True}

            image.save(final_path, **save_kwargs)
    except Exception:
        if os.path.exists(final_path):
            os.remove(final_path)
        raise
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


@app.route("/")
def home():
    return redirect("/upload")


@app.route("/upload")
def upload_page():
    return render_template("upload.html")


@app.route("/upload", methods=["POST"])
def upload_image():
    device_id = get_or_create_device_id()
    now = time.time()
    remaining = recent_upload_remaining(device_id, now)

    if remaining:
        response = jsonify(
            {
                "success": False,
                "message": f"Please wait {remaining} seconds before uploading another photo.",
            }
        )
        response.set_cookie("device_id", device_id, max_age=60 * 60 * 24 * 365)
        return response, 429

    file = request.files.get("image")
    caption = request.form.get("caption", "").strip()[:80]

    if not file or not file.filename:
        return jsonify({"success": False, "message": "No image selected."}), 400

    if not allowed_file(file.filename):
        return (
            jsonify(
                {
                    "success": False,
                    "message": "Please upload a JPG, PNG, or WEBP image.",
                }
            ),
            400,
        )

    ext = file.filename.rsplit(".", 1)[-1].lower()
    filename = f"{uuid.uuid4()}.{ext}"

    try:
        process_upload(file, filename)
    except Exception:
        return (
            jsonify({"success": False, "message": "The image could not be processed."}),
            400,
        )

    with connect_db() as db:
        db.execute(
            """
            INSERT INTO images (id, url, caption, created_at, device_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (filename, f"/uploads/{filename}", caption, now, device_id),
        )
        bump_version(db)

    response = jsonify(
        {
            "success": True,
            "message": "Photo uploaded successfully!",
            "image": {"id": filename, "url": f"/uploads/{filename}", "caption": caption},
        }
    )
    response.set_cookie("device_id", device_id, max_age=60 * 60 * 24 * 365)
    return response


@app.route("/slideshow")
def slideshow():
    return render_template("slideshow.html")


@app.route("/browse")
def browse():
    return render_template("browse.html")


@app.route("/admin")
def admin():
    password = request.args.get("password")

    if password != ADMIN_PASSWORD:
        return "Unauthorized", 401

    return render_template("admin.html", password=password, settings=load_settings())


@app.route("/api/state")
def api_state():
    return jsonify({"version": get_version(), "settings": load_settings()})


@app.route("/api/images")
def api_images():
    return jsonify({"version": get_version(), "images": load_images(get_device_id())})


@app.route("/api/images/<image_id>/like", methods=["POST"])
def toggle_like(image_id):
    device_id = get_or_create_device_id()

    with connect_db() as db:
        image = db.execute("SELECT id FROM images WHERE id = ?", (image_id,)).fetchone()

        if not image:
            response = jsonify({"success": False, "message": "Photo not found."})
            response.set_cookie("device_id", device_id, max_age=60 * 60 * 24 * 365)
            return response, 404

        liked = db.execute(
            """
            SELECT 1
            FROM likes
            WHERE image_id = ? AND device_id = ?
            """,
            (image_id, device_id),
        ).fetchone()

        if liked:
            db.execute(
                "DELETE FROM likes WHERE image_id = ? AND device_id = ?",
                (image_id, device_id),
            )
            is_liked = False
        else:
            db.execute(
                """
                INSERT INTO likes (image_id, device_id, created_at)
                VALUES (?, ?, ?)
                """,
                (image_id, device_id, time.time()),
            )
            is_liked = True

        bump_version(db)
        like_count = db.execute(
            "SELECT COUNT(*) AS count FROM likes WHERE image_id = ?",
            (image_id,),
        ).fetchone()["count"]

    response = jsonify(
        {
            "success": True,
            "liked": is_liked,
            "like_count": like_count,
            "version": get_version(),
        }
    )
    response.set_cookie("device_id", device_id, max_age=60 * 60 * 24 * 365)
    return response


@app.route("/api/settings")
def api_settings():
    return jsonify({"version": get_version(), "settings": load_settings()})


@app.route("/api/settings", methods=["POST"])
def update_settings():
    password = request.form.get("password")

    if password != ADMIN_PASSWORD:
        return jsonify({"success": False, "message": "Unauthorized"}), 401

    mode = request.form.get("mode", "single")

    try:
        interval = int(request.form.get("interval", 4000))
    except ValueError:
        interval = 4000

    if mode not in ["single", "fade", "grid", "wall"]:
        mode = "single"

    interval = min(max(interval, 1000), 60000)
    settings = {"mode": mode, "interval": interval}
    save_settings(settings)

    return jsonify({"success": True, "settings": settings, "version": get_version()})


@app.route("/delete/<image_id>", methods=["POST"])
def delete_image(image_id):
    password = request.form.get("password")

    if password != ADMIN_PASSWORD:
        return jsonify({"success": False, "message": "Unauthorized"}), 401

    with connect_db() as db:
        image_to_delete = db.execute(
            "SELECT id FROM images WHERE id = ?", (image_id,)
        ).fetchone()
        db.execute("DELETE FROM images WHERE id = ?", (image_id,))
        bump_version(db)

    if image_to_delete:
        path = os.path.join(UPLOAD_FOLDER, image_to_delete["id"])

        if os.path.exists(path):
            os.remove(path)

    return jsonify({"success": True, "version": get_version()})


@app.route("/uploads/<filename>")
def uploaded_file(filename):
    return send_from_directory(UPLOAD_FOLDER, filename, max_age=60 * 60 * 24 * 30)


init_db()


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0")
