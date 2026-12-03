import math
import re
from collections import Counter, defaultdict


TRAINING_EXAMPLES = {
    "Infrastructure": [
        "classroom fan is broken",
        "ceiling fan stopped working in lecture hall",
        "water pipe leaking in classroom",
        "damaged classroom door and window",
        "broken desk chair and damaged furniture",
        "electrical light switch needs repair",
        "crack in building wall and ceiling",
        "roof leak after heavy rain",
        "campus water supply pipe is damaged",
        "projector screen mount is broken",
    ],
    "IT & Lab": [
        "campus wifi internet is not working",
        "computer in the lab will not start",
        "printer is not printing documents",
        "laboratory desktop has a software error",
        "network connection is unavailable",
        "projector in the computer lab is not working",
        "server and LAN connection are down",
        "lab equipment computer keyboard and mouse issue",
        "smart board display is not working",
        "unable to connect to campus wifi",
    ],
    "Hostel": [
        "hostel room light and fan are not working",
        "water heater in hostel bathroom is broken",
        "hostel room door lock needs repair",
        "bed and cupboard in hostel room are damaged",
        "hostel mess dining area needs attention",
        "no water supply in the hostel block",
        "hostel bathroom shower and tap are leaking",
        "room number needs a window repair",
        "hostel common room furniture is broken",
        "hostel electricity supply problem",
    ],
    "Cleanliness": [
        "garbage has not been collected from campus",
        "classroom floor needs cleaning",
        "washroom is dirty and smells bad",
        "dust and litter in the corridor",
        "overflowing trash bin near the library",
        "campus area needs pest control",
        "unclean drinking water area",
        "washroom cleaning has not been done",
        "food waste left near the cafeteria",
        "drain is blocked and causing bad smell",
    ],
    "Academic / Admin": [
        "exam timetable has incorrect dates",
        "student attendance record is missing",
        "issue with examination results",
        "need help with enrollment and registration",
        "student id card details are incorrect",
        "fee receipt not available in portal",
        "scholarship application status is delayed",
        "class schedule and lecture timing issue",
        "administration office document request",
        "course registration form problem",
    ],
    "Other": [
        "suggestion for more campus shuttle buses",
        "need a bicycle parking space",
        "campus security gate visitor process",
        "recommendation to add a quiet study area",
        "lost item found near the main entrance",
        "request for a campus event",
        "general suggestion for student services",
        "parking space is difficult to find",
        "feedback about campus transportation",
        "other question about campus facilities",
    ],
}

STOP_WORDS = {
    "a", "an", "and", "are", "at", "be", "been", "for", "from", "has",
    "have", "in", "is", "it", "my", "of", "on", "or", "the", "to", "was",
    "were", "with", "not", "needs", "need", "issue", "problem", "campus",
}


def _tokens(text):
    return [
        token for token in re.findall(r"[a-z0-9]+", str(text or "").casefold())
        if token not in STOP_WORDS and len(token) > 1
    ]


def _train():
    documents_by_category = {
        category: [Counter(_tokens(example)) for example in examples]
        for category, examples in TRAINING_EXAMPLES.items()
    }
    vocabulary = set()
    token_counts = {}
    document_counts = {}
    for category, documents in documents_by_category.items():
        counts = Counter()
        for document in documents:
            counts.update(document)
            vocabulary.update(document)
        token_counts[category] = counts
        document_counts[category] = len(documents)
    return vocabulary, token_counts, document_counts


VOCABULARY, TOKEN_COUNTS, DOCUMENT_COUNTS = _train()
TOTAL_DOCUMENTS = sum(DOCUMENT_COUNTS.values())


def suggest_category(title, description):
    tokens = _tokens(" ".join((str(title or ""), str(description or ""))))
    if not tokens:
        return {
            "category": "Other",
            "alternatives": [],
        }

    vocabulary_size = len(VOCABULARY)
    scores = {}
    for category, document_count in DOCUMENT_COUNTS.items():
        token_total = sum(TOKEN_COUNTS[category].values())
        score = math.log(document_count / TOTAL_DOCUMENTS)
        score += sum(
            math.log((TOKEN_COUNTS[category][token] + 1) / (token_total + vocabulary_size))
            for token in tokens
        )
        scores[category] = score

    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    return {
        "category": ranked[0][0],
        "alternatives": [category for category, _ in ranked[1:3]],
    }
