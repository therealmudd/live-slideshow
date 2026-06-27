from flask import (
    Flask,
    render_template,
    request,
    redirect,
    jsonify,
    send_from_directory,
)
from werkzeug.utils import secure_filename
from PIL import Image
import os
import uuid
import json
import time

app = Flask(__name__)

UPLOAD_FOLDER = "uploads"
DATA_FILE = "images.json"
SETTINGS_FILE = "settings.json"

ADMIN_PASSWORD = "admin123"
UPLOAD_COOLDOWN_SECONDS = 60

ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}

os.makedirs(UPLOAD_FOLDER, exist_ok=True)


def load_json(path, default):
    if not os.path.exists(path):
        return default

    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def load_images():
    return load_json(DATA_FILE, [])


def save_images(images):
    save_json(DATA_FILE, images)


def load_settings():
    return load_json(SETTINGS_FILE, {"mode": "single", "interval": 4000})


def save_settings(settings):
    save_json(SETTINGS_FILE, settings)


def allowed_file(filename):
    if "." not in filename:
        return False

    ext = filename.rsplit(".", 1)[-1].lower()
    return ext in ALLOWED_EXTENSIONS


def get_device_id():
    return request.cookies.get("device_id")


@app.route("/")
def home():
    return redirect("/upload")


@app.route("/upload")
def upload_page():
    return render_template("upload.html")


@app.route("/upload", methods=["POST"])
def upload_image():
    device_id = get_device_id()

    if not device_id:
        device_id = str(uuid.uuid4())

    now = time.time()
    images = load_images()

    recent_uploads = [
        img
        for img in images
        if img.get("device_id") == device_id
        and now - img.get("created_at", 0) < UPLOAD_COOLDOWN_SECONDS
    ]

    if recent_uploads:
        remaining = int(
            UPLOAD_COOLDOWN_SECONDS - (now - recent_uploads[-1]["created_at"])
        )

        response = jsonify(
            {
                "success": False,
                "message": f"Please wait {remaining} seconds before uploading another photo.",
            }
        )
        response.set_cookie("device_id", device_id, max_age=60 * 60 * 24 * 365)
        return response, 429

    file = request.files.get("image")
    caption = request.form.get("caption", "").strip()

    if not file:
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
    path = os.path.join(UPLOAD_FOLDER, filename)

    file.save(path)

    try:
        img = Image.open(path)
        img.thumbnail((1600, 1600))
        img.save(path, quality=85)
    except Exception:
        os.remove(path)
        return (
            jsonify({"success": False, "message": "The image could not be processed."}),
            400,
        )

    new_image = {
        "id": filename,
        "url": f"/uploads/{filename}",
        "caption": caption,
        "created_at": now,
        "device_id": device_id,
    }

    images.append(new_image)
    save_images(images)

    response = jsonify({"success": True, "message": "Photo uploaded successfully!"})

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


@app.route("/api/images")
def api_images():
    images = load_images()
    images = sorted(images, key=lambda img: img.get("created_at", 0), reverse=True)
    return jsonify(images)


@app.route("/api/settings")
def api_settings():
    return jsonify(load_settings())


@app.route("/api/settings", methods=["POST"])
def update_settings():
    password = request.form.get("password")

    if password != ADMIN_PASSWORD:
        return jsonify({"success": False, "message": "Unauthorized"}), 401

    mode = request.form.get("mode", "single")
    interval = int(request.form.get("interval", 4000))

    if mode not in ["single", "fade", "grid", "wall"]:
        mode = "single"

    if interval < 1000:
        interval = 1000

    settings = {"mode": mode, "interval": interval}

    save_settings(settings)

    return jsonify({"success": True, "settings": settings})


@app.route("/delete/<image_id>", methods=["POST"])
def delete_image(image_id):
    password = request.form.get("password")

    if password != ADMIN_PASSWORD:
        return jsonify({"success": False, "message": "Unauthorized"}), 401

    images = load_images()
    image_to_delete = next((img for img in images if img["id"] == image_id), None)

    images = [img for img in images if img["id"] != image_id]
    save_images(images)

    if image_to_delete:
        path = os.path.join(UPLOAD_FOLDER, image_to_delete["id"])

        if os.path.exists(path):
            os.remove(path)

    return jsonify({"success": True})


@app.route("/uploads/<filename>")
def uploaded_file(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0")
