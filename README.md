# CampusTrace

CampusTrace is a Flask-based lost-and-found web portal for college campuses. Students can report lost or found items, browse verified listings, submit ownership claims, and use Gemini Vision AI to auto-fill item details from uploaded photos, while administrators verify reports and manage claims.

## Features

- **User Authentication & Roles**: Student registration and login with Werkzeug password hashing, session management, role-based access (`student` and `admin`), and login activity logging (`login_logs`).
- **Lost & Found Listings**: Browse approved lost and found items, view item details, and track submitted reports under **My Reports**.
- **AI-Assisted Item Reporting**: Upload an item image (`POST /analyze-image`) to automatically populate the item's title, category, incident date (with JPEG EXIF date fallback), and description using Google's Gemini Vision API (`gemini-3.5-flash-lite`).
- **Ownership Claims**: Submit claims with verification descriptions on listed items and track their status (`Pending`, `Approved`, `Rejected`, `Returned`) under **My Claims**.
- **Admin Moderation Panel**: Dedicated admin views for dashboard overview, report verification (`Pending`, `Approved`, `Rejected`), and claim review/resolution.
- **Faculty Custody Workflow**: Finders report a found item and pick the faculty member they hand it to. That faculty member confirms receipt (the item then goes public), reviews ownership claims against the item they hold, and records the return after checking the owner's roll number and photo ID. The owner then acknowledges receipt or flags a problem.
- **Typo-Tolerant Live Search**: The Lost/Found boards search as you type and tolerate misspellings ("botel", "bottttle" → "bottle"), with "did you mean" suggestions and possible matches shown on each lost report (`utils/fuzzy_search.py`, pure Python).
- **Records & Audit Trail**: Every action is logged in `item_events`. Completed handovers go into `returns` (owner, finder, faculty, verified roll no., ID type, condition, acknowledgement), which can be exported as CSV.

## Tech Stack

- **Backend**: Python, Flask (`>=3.0.0`), Werkzeug (`>=3.0.0`)
- **Database**: SQLite (`database.db`, auto-initialized on startup)
- **Frontend**: Jinja2 templates, HTML/CSS (`static/css/style.css`)
- **AI Vision**: Google Gemini `generateContent` REST API (`utils/ai_vision.py`)

## Project Structure

```text
CampusTrace_miniproject/
├── app.py                  # Flask application factory & home route (port 5004)
├── requirements.txt        # Python dependencies
├── .env                    # Local environment variables (gitignored)
├── .gitignore
├── database.db             # SQLite database (auto-created if missing)
├── routes/
│   ├── auth.py             # /register, /login, /logout
│   ├── items.py            # /lost, /found, /report-lost, /analyze-image, /my-reports
│   ├── claims.py           # /my-claims, /claim/<item_id>
│   └── admin.py            # /dashboard, /reports, /claims, /verification
├── utils/
│   ├── database.py         # SQLite helpers, schema initialization, default admin seed
│   └── ai_vision.py        # Gemini Vision API integration & .env key loader
├── templates/              # Jinja2 HTML templates (user & admin views)
└── static/
    ├── css/style.css
    ├── images/
    └── uploads/            # Uploaded item images (max 5 MB)
```

## Setup & Running Locally

1. **Create and activate a virtual environment** (optional if using the existing `venv`):
   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   ```

2. **Install dependencies**:
   ```powershell
   pip install -r requirements.txt
   ```

3. **Configure environment variables**:
   Create a `.env` file in the project root (already ignored by `.gitignore`) and add your Gemini API key:
   ```env
   GEMINI_API_KEY=your_gemini_api_key_here
   ```
   *(Optional)* Set `SECRET_KEY` in your environment to override the default Flask development secret key.

4. **Run the application**:
   ```powershell
   python app.py
   ```
   Open `http://127.0.0.1:5004` in your browser.

## Default Admin Account

On first startup, `utils/database.py` creates the SQLite tables (`users`, `items`, `claims`, `verification`, `login_logs`) and seeds a default administrator account if none exists:

- **Email**: `admin@college.edu`
- **Password**: `Admin123!`

A demo faculty account is also seeded if no faculty exists:

- **Email**: `faculty@college.edu`
- **Password**: `Faculty123!`

Admins create more faculty accounts under **Admin Portal → Faculty**. Students self-register with their roll number and department.

> Change or remove the default admin and faculty credentials before deploying to a shared environment.
