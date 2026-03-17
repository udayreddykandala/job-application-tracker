# backend/app.py
from flask import Flask, request, jsonify
from flask_cors import CORS
from auth_google import bp as google_auth_bp, USER_TOKENS
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseUpload
import jwt, os, time
from io import BytesIO
from time import strftime, localtime
from dotenv import load_dotenv
from typing import Optional

load_dotenv()

app = Flask(__name__)
CORS(app,
     resources={r"/*": {
       "origins": ["http://localhost:3000", "http://127.0.0.1:3000"],
       "methods": ["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
       "allow_headers": ["Content-Type", "Authorization"]
     }},
     supports_credentials=True)
app.register_blueprint(google_auth_bp)

JWT_SECRET = os.environ.get("JWT_SECRET", "change-this-to-a-long-random-secret")
GOOGLE_SHEET_ID = os.environ.get("GOOGLE_SHEET_ID", "").strip()
GOOGLE_DRIVE_PARENT_FOLDER_ID = os.environ.get("GOOGLE_DRIVE_PARENT_FOLDER_ID", "").strip()

app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024

SHEET_HEADERS = ["job_title", "company", "job_url", "resume_link", "date_applied", "status", "notes"]
TAB = "Applications"


def _user_from_session():
    auth = request.headers.get("Authorization", "").replace("Bearer ", "").strip()
    if not auth:
        return None
    try:
        payload = jwt.decode(auth, JWT_SECRET, algorithms=["HS256"])
        return payload.get("sub")
    except Exception:
        return None


def _creds_for(email: str):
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


def _ensure_sheet_and_header(creds, spreadsheet_id: str):
    sheets = build("sheets", "v4", credentials=creds)
    sp = sheets.spreadsheets()
    meta = sp.get(spreadsheetId=spreadsheet_id).execute()
    titles = {s["properties"]["title"] for s in meta.get("sheets", [])}
    if TAB not in titles:
        sp.batchUpdate(
            spreadsheetId=spreadsheet_id,
            body={"requests": [{"addSheet": {"properties": {"title": TAB}}}]},
        ).execute()
    vals = sheets.spreadsheets().values()
    first = vals.get(spreadsheetId=spreadsheet_id, range=f"{TAB}!A1:G1").execute()
    if not first.get("values"):
        vals.append(
            spreadsheetId=spreadsheet_id,
            range=f"{TAB}!A1:G1",
            valueInputOption="USER_ENTERED",
            body={"values": [SHEET_HEADERS]},
        ).execute()


@app.route("/health")
def health():
    return {"ok": True, "ts": int(time.time()), "has_sheet_id": bool(GOOGLE_SHEET_ID)}


@app.route("/apply", methods=["POST"])
def apply():
    email = _user_from_session()
    if not email:
        return jsonify({"error": "Unauthorized"}), 401
    if not GOOGLE_SHEET_ID:
        return jsonify({"error": "Server misconfigured: missing GOOGLE_SHEET_ID"}), 500

    job_title = (request.form.get("job_title") or "").strip()
    company   = (request.form.get("company") or "").strip()
    job_url   = (request.form.get("job_url") or "").strip()
    status    = (request.form.get("status") or "Applied").strip()
    notes     = (request.form.get("notes") or "").strip()
    file      = request.files.get("resume")

    if not job_title or not company or not file:
        return jsonify({"error": "job_title, company, and resume are required"}), 400

    creds = _creds_for(email)
    if not creds:
        return jsonify({"error": "No Google tokens for user"}), 401

    try:
        drive = build("drive", "v3", credentials=creds)
        parent = GOOGLE_DRIVE_PARENT_FOLDER_ID if GOOGLE_DRIVE_PARENT_FOLDER_ID else None
        company_folder_id = _ensure_drive_folder(drive, company, parent)

        media = MediaIoBaseUpload(
            BytesIO(file.read()),
            mimetype=file.mimetype or "application/octet-stream",
            resumable=False,
        )
        upload_meta = {"name": file.filename, "parents": [company_folder_id]}
        uploaded = drive.files().create(body=upload_meta, media_body=media, fields="id, webViewLink").execute()
        resume_link = uploaded.get("webViewLink")

        _ensure_sheet_and_header(creds, GOOGLE_SHEET_ID)
        sheets_vals = build("sheets", "v4", credentials=creds).spreadsheets().values()
        row = [[job_title, company, job_url, resume_link, strftime("%Y-%m-%d", localtime()), status, notes]]
        sheets_vals.append(
            spreadsheetId=GOOGLE_SHEET_ID,
            range=f"{TAB}!A:G",
            valueInputOption="USER_ENTERED",
            body={"values": row},
        ).execute()

        return jsonify({"message": "Uploaded to your Drive", "resume_link": resume_link}), 201

    except HttpError as he:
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
        _ensure_sheet_and_header(creds, GOOGLE_SHEET_ID)
        vals = build("sheets", "v4", credentials=creds).spreadsheets().values()
        res = vals.get(spreadsheetId=GOOGLE_SHEET_ID, range=f"{TAB}!A:G").execute()
        rows = res.get("values", [])
        if rows and rows[0] and any("job" in str(h).lower() for h in rows[0]):
            rows = rows[1:]
        items = []
        for i, r in enumerate(rows):
            padded = r + [""] * (7 - len(r))
            items.append({
                "row": i + 2,
                "job_title": padded[0],
                "company": padded[1],
                "job_url": padded[2],
                "resume_link": padded[3],
                "date_applied": padded[4],
                "status": padded[5],
                "notes": padded[6],
            })
        return jsonify(items)

    except HttpError as he:
        return jsonify({"error": "Google API error", "details": str(he)}), 502
    except Exception as e:
        return jsonify({"error": "Server error", "details": str(e)}), 500


@app.route("/applications/<int:row>", methods=["PATCH"])
def update_application(row):
    email = _user_from_session()
    if not email:
        return jsonify({"error": "Unauthorized"}), 401

    creds = _creds_for(email)
    if not creds:
        return jsonify({"error": "No Google tokens for user"}), 401

    data = request.get_json() or {}

    try:
        sheets = build("sheets", "v4", credentials=creds)
        vals = sheets.spreadsheets().values()

        res = vals.get(spreadsheetId=GOOGLE_SHEET_ID, range=f"{TAB}!A{row}:G{row}").execute()
        current = (res.get("values") or [[]])[0]
        padded = current + [""] * (7 - len(current))

        field_map = {
            "job_title": 0, "company": 1, "job_url": 2,
            "resume_link": 3, "date_applied": 4, "status": 5, "notes": 6
        }
        for field, idx in field_map.items():
            if field in data:
                padded[idx] = data[field]

        vals.update(
            spreadsheetId=GOOGLE_SHEET_ID,
            range=f"{TAB}!A{row}:G{row}",
            valueInputOption="USER_ENTERED",
            body={"values": [padded]},
        ).execute()

        return jsonify({"message": "Updated"})

    except HttpError as he:
        return jsonify({"error": "Google API error", "details": str(he)}), 502
    except Exception as e:
        return jsonify({"error": "Server error", "details": str(e)}), 500


@app.route("/applications/<int:row>", methods=["DELETE"])
def delete_application(row):
    email = _user_from_session()
    if not email:
        return jsonify({"error": "Unauthorized"}), 401

    creds = _creds_for(email)
    if not creds:
        return jsonify({"error": "No Google tokens for user"}), 401

    try:
        sheets = build("sheets", "v4", credentials=creds)
        sp = sheets.spreadsheets()

        meta = sp.get(spreadsheetId=GOOGLE_SHEET_ID).execute()
        sheet_id = None
        for s in meta.get("sheets", []):
            if s["properties"]["title"] == TAB:
                sheet_id = s["properties"]["sheetId"]
                break

        if sheet_id is None:
            return jsonify({"error": "Sheet tab not found"}), 404

        sp.batchUpdate(
            spreadsheetId=GOOGLE_SHEET_ID,
            body={"requests": [{
                "deleteDimension": {
                    "range": {
                        "sheetId": sheet_id,
                        "dimension": "ROWS",
                        "startIndex": row - 1,
                        "endIndex": row,
                    }
                }
            }]}
        ).execute()

        return jsonify({"message": "Deleted"})

    except HttpError as he:
        return jsonify({"error": "Google API error", "details": str(he)}), 502
    except Exception as e:
        return jsonify({"error": "Server error", "details": str(e)}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
