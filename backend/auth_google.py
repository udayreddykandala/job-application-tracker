# backend/auth_google.py
import os, time, json, jwt
from flask import Blueprint, request, jsonify
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials

bp = Blueprint("google_auth", __name__)

OAUTH_JSON_PATH = os.path.join(os.path.dirname(__file__), "credentials.json")
with open(OAUTH_JSON_PATH, "r") as f:
    OAUTH_WEB = json.load(f)["web"]

CLIENT_ID = OAUTH_WEB["client_id"]
CLIENT_SECRET = OAUTH_WEB["client_secret"]

# ❗ Use the special redirect for popup code flow
REDIRECT_URI = "postmessage"

JWT_SECRET = os.environ.get("JWT_SECRET", "change-this-to-a-long-random-secret")
SCOPES = [
    "openid", "email", "profile",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/spreadsheets",
]

USER_TOKENS = {}

def _jwt_for_user(email: str) -> str:
    payload = {"sub": email, "iat": int(time.time()), "exp": int(time.time()) + 86400 * 7}
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")

import requests

@bp.route("/auth/google", methods=["POST"])
def auth_google():
    data = request.get_json() or {}
    code = data.get("code")
    if not code:
        return jsonify({"error": "missing code"}), 400

    # --- Exchange code for tokens manually (postmessage flow) ---
    token_resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": code,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "redirect_uri": "postmessage",   # key for popup flow
            "grant_type": "authorization_code",
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    if not token_resp.ok:
        return jsonify({"error": "token_exchange_failed", "details": token_resp.text}), 400
    token_data = token_resp.json()

    access_token = token_data.get("access_token")
    refresh_token = token_data.get("refresh_token")
    id_token_jwt = token_data.get("id_token")

    # --- Get user's email ---
    email = None
    if id_token_jwt:
        from google.oauth2 import id_token
        from google.auth.transport import requests as grequests
        idinfo = id_token.verify_oauth2_token(id_token_jwt, grequests.Request(), CLIENT_ID)
        email = idinfo.get("email")
    else:
        r = requests.get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if r.ok:
            email = r.json().get("email")

    if not email:
        return jsonify({"error": "no_email"}), 400

    # Save tokens (demo store in memory)
    USER_TOKENS[email] = {
        "token": access_token,
        "refresh_token": refresh_token,
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "scopes": SCOPES,
    }

    session = _jwt_for_user(email)
    return jsonify({"session": session, "user": {"email": email}})
