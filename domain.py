import hashlib
import hmac
import re
import secrets
from datetime import timedelta


DEPARTMENTS = [
    {"id": 1, "name": "Academic"},
    {"id": 2, "name": "Administration"},
    {"id": 3, "name": "IT & Lab"},
    {"id": 4, "name": "Hostel"},
    {"id": 5, "name": "Maintenance"},
    {"id": 6, "name": "Library"},
]
ALLOWED_STATUSES = {"Pending", "Reviewed", "Assigned", "In Progress", "Resolved", "Rejected"}
PRIORITY_ORDER = {"urgent": 0, "high": 1, "medium": 2, "low": 3}
PRIORITY_SLA = {
    "urgent": timedelta(hours=2),
    "high": timedelta(hours=24),
    "medium": timedelta(hours=72),
    "low": timedelta(days=7),
}
PASSWORD_ITERATIONS = 310_000
URGENT_PRIORITY_PATTERNS = (
    r"\b(?:electrical|electric)\s+(?:danger|hazard)\b",
    r"\bexposed\s+(?:electrical\s+)?wires?\b",
    r"\b(?:wires?|cables?)\s+(?:are\s+)?exposed\b",
    r"\blive\s+wires?\b",
    r"\belectric(?:al)?\s+shock\b",
    r"\bsparking\b|\bsparks?\b",
    r"\bshort[\s-]+circuit\b",
    r"\b(?:major|heavy|severe|significant)\s+water\s+(?:leak(?:age|ing)?|is\s+leaking)\b",
    r"\b(?:flooding|flood|burst pipe|pipe burst)\b",
)
HIGH_PRIORITY_PATTERNS = (
    r"\b(?:important|critical|major)\b.{0,30}\bfacilit(?:y|ies)\b",
    r"\bfacilit(?:y|ies)\b.{0,30}\b(?:important|critical|major|unavailable)\b",
    r"\b(?:network|internet|server|lab)\b.{0,40}\b(?:outage|down|unavailable|offline|not working)\b",
)
EQUIPMENT_FAILURE_PATTERN = (
    r"\b(?:fans?|projectors?|air conditioners?|a/?c|lifts?|elevators?|generators?|"
    r"water pumps?|lab equipment|computers?|printers?)\b"
)
FAILURE_PATTERN = (
    r"\b(?:broken|not working|does not work|doesn't work|out of order|"
    r"malfunction(?:ing)?|stopped working|failed|failure)\b"
)
LOW_PRIORITY_PATTERNS = (
    r"\b(?:suggestion|suggest|feedback|recommendation|improvement idea|feature request)\b",
    r"\b(?:minor|small|cosmetic)\s+(?:issue|problem|repair|damage)?\b",
)


def classify_priority(title, description, category=""):
    searchable = " ".join(
        str(value or "").casefold() for value in (title, description, category)
    )
    if any(re.search(pattern, searchable) for pattern in URGENT_PRIORITY_PATTERNS):
        return "Urgent"

    equipment_failure = re.search(EQUIPMENT_FAILURE_PATTERN, searchable) and re.search(
        FAILURE_PATTERN, searchable
    )
    if equipment_failure or any(
        re.search(pattern, searchable) for pattern in HIGH_PRIORITY_PATTERNS
    ):
        return "High"

    if any(re.search(pattern, searchable) for pattern in LOW_PRIORITY_PATTERNS):
        return "Low"
    return "Medium"


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), PASSWORD_ITERATIONS
    )
    return salt + "$" + digest.hex()


def verify_password(password, stored_hash):
    try:
        salt, expected = stored_hash.split("$", 1)
        actual = hash_password(password, salt).split("$", 1)[1]
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)
