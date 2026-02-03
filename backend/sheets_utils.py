from googleapiclient.discovery import build
from google.oauth2.service_account import Credentials
from datetime import datetime

creds = Credentials.from_service_account_file("credentials.json", scopes=["https://www.googleapis.com/auth/spreadsheets"])
sheet_service = build("sheets", "v4", credentials=creds)

SPREADSHEET_ID = "YOUR_SHEET_ID"
SHEET_NAME = "Applications"

def log_to_sheet(title, company, link, status):
    now = datetime.now().strftime("%Y-%m-%d")
    values = [[title, company, link, now, status]]
    body = {"values": values}
    sheet_service.spreadsheets().values().append(
        spreadsheetId=SPREADSHEET_ID,
        range=f"{SHEET_NAME}!A:E",
        valueInputOption="RAW",
        body=body
    ).execute()

def get_applications():
    res = sheet_service.spreadsheets().values().get(
        spreadsheetId=SPREADSHEET_ID,
        range=f"{SHEET_NAME}!A:E"
    ).execute()
    rows = res.get("values", [])[1:]
    return [dict(zip(["job_title", "company", "resume_link", "date_applied", "status"], row)) for row in rows]
