# Live Slideshow

A small Flask app for collecting event photos from guests and displaying them in a live slideshow or gallery.

Guests can upload photos from a phone, add an optional caption, and see the shared gallery update automatically. A slideshow page is intended for a projector, TV, or second screen.

## Features

- Mobile-friendly photo upload page
- Separate buttons for camera capture and gallery upload where the browser supports it
- Optional captions
- Image resizing/compression with Pillow
- SQLite-backed photo metadata and settings
- Version-aware polling so pages do not rebuild when nothing changed
- Full-screen slideshow display with preloaded images
- Admin page for deleting photos
- Admin controls for slideshow mode and interval
- Per-device upload cooldown to reduce spam

## Setup

Create and activate a virtual environment, then install the dependencies:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Run

```powershell
python app.py
```

By default the app runs on:

```text
http://localhost:5000
```

Because `app.py` uses `host="0.0.0.0"`, other devices on the same network can usually access it using your computer's local IP address:

```text
http://YOUR_LOCAL_IP:5000
```

## Pages

- `/upload` - upload a photo and caption
- `/browse` - view the live gallery
- `/slideshow` - full-screen slideshow/photo wall
- `/admin?password=admin123` - review/delete photos and adjust slideshow settings

## Data Storage

Uploaded photos are stored in:

```text
uploads/
```

Photo metadata is stored in:

```text
slideshow.db
```

The app automatically migrates existing records from `images.json` into SQLite when the database is first created. Slideshow settings are also stored in `slideshow.db`. If no settings exist yet, the app uses these defaults:

```json
{
  "mode": "single",
  "interval": 4000
}
```

## Slideshow Modes

- `single` - shows one image at a time
- `fade` - shows one image at a time with a fade animation
- `grid` - shows multiple photos in a grid
- `wall` - shows the latest photos as a live photo wall

## Notes

This app is designed for simple local/private event use. The admin password is currently hardcoded in `app.py` as `admin123`, so change it before using the app anywhere public.

You can also set the admin password with an environment variable:

```powershell
$env:ADMIN_PASSWORD="your-password"
python app.py
```

The upload cooldown is based on a browser cookie, which helps with casual spam but is not a strong security control.
