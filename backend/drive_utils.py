from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload
from google.oauth2.service_account import Credentials
import io

creds = Credentials.from_service_account_file("credentials.json", scopes=["https://www.googleapis.com/auth/drive"])
drive_service = build("drive", "v3", credentials=creds)

def upload_to_drive(company, file):
    folder_query = f"name='{company}' and mimeType='application/vnd.google-apps.folder'"
    folder_list = drive_service.files().list(q=folder_query, fields="files(id)").execute()
    folder_id = folder_list.get("files", [{}])[0].get("id")

    if not folder_id:
        folder_metadata = {'name': company, 'mimeType': 'application/vnd.google-apps.folder'}
        folder = drive_service.files().create(body=folder_metadata, fields='id').execute()
        folder_id = folder.get('id')

    media = MediaIoBaseUpload(io.BytesIO(file.read()), mimetype=file.mimetype)
    file_metadata = {'name': file.filename, 'parents': [folder_id]}
    file = drive_service.files().create(body=file_metadata, media_body=media, fields='webViewLink').execute()
    return file['webViewLink']
