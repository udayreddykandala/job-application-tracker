# backend/app.py
from flask import Flask, request, jsonify
from flask_cors import CORS
from auth_google import bp as google_auth_bp, USER_TOKENS
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
import jwt, os, time
from dotenv import load_dotenv
from typing import Optional
from googleapiclient.discovery import build

load_dotenv()  # read .env for GOOGLE_SHEET_ID, PORT, etc.



app = Flask(__name__)
CORS(app,
     resources={r"/*": {
       "origins": ["http://localhost:3000", "http://127.0.0.1:3000"],
       "methods": ["GET", "POST", "OPTIONS"],
       "allow_headers": ["Content-Type", "Authorization"]
     }},
     supports_credentials=True)
app.register_blueprint(google_auth_bp)

JWT_SECRET = os.environ.get("JWT_SECRET", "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")
GOOGLE_SHEET_ID = os.environ.get("GOOGLE_SHEET_ID", "1BWATg4XVCE2Ukx_RsngyngmWfV5g-uEA8pxmX-51bg4").strip()
GOOGLE_DRIVE_PARENT_FOLDER_ID = os.environ.get("GOOGLE_DRIVE_PARENT_FOLDER_ID", "10fytKDCkJ7vHH61paWqPr7cwExO7_R9P").strip()

# Optional: raise max upload size (e.g., 25 MB)
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024




def _user_from_session():
    """Read our app session JWT from Authorization: Bearer <token> and return the user's email."""
    auth = request.headers.get("Authorization", "").replace("Bearer ", "").strip()
    if not auth:
        return None
    try:
        payload = jwt.decode(auth, JWT_SECRET, algorithms=["HS256"])
        return payload.get("sub")
    except Exception:
        return None

def _creds_for(email: str):
    """Build a google.oauth2.credentials.Credentials object from the in-memory token store."""
    t = USER_TOKENS.get(email)
    if not t:
        return None
    return Credentials(
        token=t.get("token"),
        refresh_token=t.get("refresh_token"),
        token_uri=t.get("token_uri"),
        client_id=t.get("client_id"),
        client_secret=t.get("client_secret"),
        scopes=t.get("scopes"),
    )

def _ensure_drive_folder(drive, name: str, parent_id: Optional[str] = None) -> str:
    """Find or create a Drive folder with a given name (optionally under a parent folder)."""
    q = f"name = '{name}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    if parent_id:
        q += f" and '{parent_id}' in parents"
    res = drive.files().list(q=q, fields="files(id,name)", pageSize=1).execute()
    got = res.get("files", [])
    if got:
        return got[0]["id"]
    meta = {"name": name, "mimeType": "application/vnd.google-apps.folder"}
    if parent_id:
        meta["parents"] = [parent_id]
    created = drive.files().create(body=meta, fields="id").execute()
    return created["id"]

def _ensure_sheet_and_header(creds, spreadsheet_id: str, tab_title: str = "Applications"):
    sheets = build("sheets", "v4", credentials=creds)
    sp = sheets.spreadsheets()

    meta = sp.get(spreadsheetId=spreadsheet_id).execute()
    titles = {s["properties"]["title"] for s in meta.get("sheets", [])}
    if tab_title not in titles:
        sp.batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"requests": [{"addSheet": {"properties": {"title": tab_title}}}]},
        ).execute()

    vals = sheets.spreadsheets().values()
    first = vals.get(spreadsheetId=spreadsheet_id, range=f"{tab_title}!A1:E1").execute()
    if not first.get("values"):
        vals.append(
            spreadsheetId=spreadsheet_id,
            range=f"{tab_title}!A1:E1",
            valueInputOption="USER_ENTERED",
            body={"values": [["job_title","company","resume_link","date_applied","status"]]},
        ).execute()
        
    # Check if there is any data
    vals = sheets.spreadsheets().values()
    res = vals.get(spreadsheetId=spreadsheet_id, range=f"{tab_title}!A1:E1").execute()
    first_row = res.get("values", [])
    if not first_row:
        # Seed a header row
        vals.append(
            spreadsheetId=spreadsheet_id,
            range=f"{tab_title}!A1:E1",
            valueInputOption="USER_ENTERED",
            body={"values": [["job_title", "company", "resume_link", "date_applied", "status"]]},
        ).execute()

@app.route("/health")
def health():
    return {
        "ok": True,
        "ts": int(time.time()),
        "has_sheet_id": bool(GOOGLE_SHEET_ID),
    }

@app.route("/apply", methods=["POST"])
def apply():
    # Check auth
    email = _user_from_session()
    if not email:
        return jsonify({"error": "Unauthorized"}), 401

    # Validate env
    if not GOOGLE_SHEET_ID:
        return jsonify({"error": "Server misconfigured: missing GOOGLE_SHEET_ID"}), 500

    # Validate inputs
    job_title = (request.form.get("job_title") or "").strip()
    company   = (request.form.get("company") or "").strip()
    status    = (request.form.get("status") or "Applied").strip()
    file      = request.files.get("resume")

    if not job_title or not company or not file:
        return jsonify({"error": "job_title, company, and resume are required"}), 400

    # Build user creds
    creds = _creds_for(email)
    if not creds:
        return jsonify({"error": "No Google tokens for user"}), 401

    try:
        # ---- Upload to user's Drive ----
        from io import BytesIO
        from googleapiclient.http import MediaIoBaseUpload

        drive = build("drive", "v3", credentials=creds)

        # Optional: parent folder
        parent = GOOGLE_DRIVE_PARENT_FOLDER_ID if GOOGLE_DRIVE_PARENT_FOLDER_ID else None

        # Create/find company folder under parent (if provided)
        company_folder_id = _ensure_drive_folder(drive, company, parent)

        media = MediaIoBaseUpload(
            BytesIO(file.read()),
            mimetype=file.mimetype or "application/octet-stream",
            resumable=False,
        )
        upload_meta = {"name": file.filename}
        if company_folder_id:
            upload_meta["parents"] = [company_folder_id]

        uploaded = drive.files().create(
            body=upload_meta, media_body=media, fields="id, webViewLink"
        ).execute()
        resume_link = uploaded.get("webViewLink")

        # ---- Ensure sheet/tab exists & header present ----
        _ensure_sheet_and_header(creds, GOOGLE_SHEET_ID, "Applications")

        # ---- Log to Sheets (as the user) ----
        sheets_vals = build("sheets", "v4", credentials=creds).spreadsheets().values()
        from time import strftime, localtime
        row = [[job_title, company, resume_link, strftime("%Y-%m-%d", localtime()), status]]
        sheets_vals.append(
            spreadsheetId=GOOGLE_SHEET_ID,
            range="Applications!A:E",
            valueInputOption="USER_ENTERED",
            body={"values": row},
        ).execute()

        return jsonify({"message": "Uploaded to your Drive", "resume_link": resume_link}), 201

    except HttpError as he:
        # Helpful error from Google APIs
        return jsonify({"error": "Google API error", "details": str(he)}), 502
    except Exception as e:
        return jsonify({"error": "Server error", "details": str(e)}), 500

@app.route("/applications", methods=["GET"])
def applications():
    email = _user_from_session()
    if not email:
        return jsonify({"error": "Unauthorized"}), 401

    if not GOOGLE_SHEET_ID:
        return jsonify({"error": "Server misconfigured: missing GOOGLE_SHEET_ID"}), 500

    creds = _creds_for(email)
    if not creds:
        return jsonify({"error": "No Google tokens for user"}), 401

    try:
        # Ensure tab exists (first run convenience)
        _ensure_sheet_and_header(creds, GOOGLE_SHEET_ID, "Applications")

        vals = build("sheets", "v4", credentials=creds).spreadsheets().values()
        res = vals.get(
            spreadsheetId=GOOGLE_SHEET_ID,
            range="Applications!A:E"
        ).execute()

        rows = res.get("values", [])
        # drop header if present
        if rows and rows[0] and any("job" in str(h).lower() for h in rows[0]):
            rows = rows[1:]

        items = [
            dict(
                zip(
                    ["job_title", "company", "resume_link", "date_applied", "status"],
                    r + [""] * (5 - len(r)),
                )
            )
            for r in rows
        ]
        return jsonify(items)

    except HttpError as he:
        return jsonify({"error": "Google API error", "details": str(he)}), 502
    except Exception as e:
        return jsonify({"error": "Server error", "details": str(e)}), 500

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
