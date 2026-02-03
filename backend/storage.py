
import json
from pathlib import Path
from time import strftime, localtime

DB_PATH = Path(__file__).parent / "db.json"

def _load():
    if DB_PATH.exists():
        with open(DB_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"applications": []}

def _save(data):
    with open(DB_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

def add_application(job_title, company, resume_url, status):
    data = _load()
    item = {
        "job_title": job_title,
        "company": company,
        "resume_link": resume_url,
        "date_applied": strftime("%Y-%m-%d", localtime()),
        "status": status
    }
    data["applications"].insert(0, item)
    _save(data)
    return item

def list_applications():
    data = _load()
    return data.get("applications", [])
