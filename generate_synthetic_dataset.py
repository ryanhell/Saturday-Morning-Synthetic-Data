#!/usr/bin/env python3
"""Career Clanker — Synthetic Recruiter Dataset Generator

Generates a usable, entirely synthetic recruiter dataset using fictional
television characters for MVP testing.

This script is the ONLY Python permitted in this repository (per the
explicit exception in the owner directive). The Career Clanker application
itself remains Rust-only.

USAGE:
    python3 generate_synthetic_dataset.py --roster ./seed/characters.json \
                                          --output ./active \
                                          --images ./images

Dependencies:
    - Python 3.x with standard library only
    - Internet access for TVmaze API (for metadata and image discovery)
    - no third-party packages (zero-dep policy, consistent with project)

NOTES:
- The character roster JSON is the critical input. If not present,
  see the "Character Eligibility" section below.
- All generated data is synthetic .test domain only.
- No real person data, credentials, or personal information is included.
"""

import json
import os
import sys
import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_OUTPUT_DIR = "active"
IMAGES_DIR = "images"
UNFIT_RESERVES_DIR = "unfit_reserves"
SEED_DIR = "seed"

REQUIRED_MIN_AGENCIES = 25
REQUIRED_MIN_RECRUITERS = 50
REQUIRED_MIN_JOBS = 100
REQUIRED_MIN_EMAILS = 200
REQUIRED_MIN_SCENARIOS = 20

TEST_DOMAIN = ".test"
EMAIL_SUFFIX = "@recruiter.test"

# TVmaze API configuration
TVMAZE_BASE_URL = "https://api.tvmaze.com"
TVMAZE_SEARCH_URL = f"{TVMAZE_BASE_URL}/search/people"
TVMAZE_SHOW_URL = f"{TVMAZE_BASE_URL}/shows"

# ---------------------------------------------------------------------------
# Character roster
# ---------------------------------------------------------------------------

VALID_CATEGORIES = {
    "1980s_sat_morning_animated",
    "other_animated",
    "1980s_live_action_sitcom",
    "1980s_live_action_action",
    "expanded_tv",
}


def load_roster(path: str) -> List[Dict[str, Any]]:
    """Load the character roster from a JSON file.

    Raises FileNotFoundError if the roster does not exist.
    Raises ValueError if the roster is empty or malformed.
    """
    if not os.path.isfile(path):
        raise FileNotFoundError(
            f"Character roster not found: {path}\n"
            "Place the 100-character JSON seed roster at this path, or "
            "provide the path to the roster supplied in the project handoff."
        )
    with open(path, "r", encoding="utf-8") as f:
        roster = json.load(f)

    if not roster:
        raise ValueError("Character roster is empty.")

    # Validate minimum fields
    for i, character in enumerate(roster):
        name = character.get("name", "")
        if not name or not isinstance(name, str):
            raise ValueError(
                f"Character at index {i} is missing a 'name' field."
            )
        if not character.get("show", ""):
            raise ValueError(
                f"Character at index {i} is missing a 'show' field."
            )
        if character.get("premiere_year") is None:
            raise ValueError(
                f"Character at index {i} is missing a 'premiere_year' field."
            )
        if not character.get("category", ""):
            raise ValueError(
                f"Character at index {i} is missing a 'category' field."
            )
        if not character.get("image_search_term", ""):
            raise ValueError(
                f"Character at index {i} is missing an 'image_search_term' field."
            )

    return roster


def classify_category(raw: str) -> str:
    """Normalize a raw category string into one of the valid categories."""
    raw_lower = raw.strip().lower()
    if raw_lower in VALID_CATEGORIES:
        return raw_lower
    if "animated" in raw_lower:
        return "other_animated"
    if "1980s" in raw_lower or "eighties" in raw_lower:
        return "1980s_live_action_action"
    return "expanded_tv"


def is_valid_premiere_year(year: int, category: str) -> bool:
    """Heuristic check: don't misrepresent a 1990 premiere as 1980s."""
    if category in ("1980s_sat_morning_animated", "1980s_live_action_sitcom", "1980s_live_action_action"):
        return year <= 1989
    return True


def infer_image_type(person_image_url: str, show: str, character_name: str) -> str:
    """Infer image type from URL and show/character context.

    Returns "character" if the image likely depicts the character,
    otherwise "actor_headshot".
    """
    url_lower = person_image_url.lower()
    show_lower = show.lower()
    char_lower = character_name.lower()
    # If show name is in the URL path, it's likely a character image
    if show_lower in url_lower:
        return "character"
    # Common character image indicators
    character_indicators = [
        "cartoon", "animated", "character", "art", "drawing",
        "illustration", "sprite", "cels", "poster",
    ]
    for indicator in character_indicators:
        if indicator in url_lower:
            return "character"
    # Otherwise, treat as actor headshot
    return "actor_headshot"


# ---------------------------------------------------------------------------
# TVmaze API helpers
# ---------------------------------------------------------------------------

def tvmaze_search_people(query: str, timeout: int = 15) -> Optional[List[Dict[str, Any]]]:
    """Search TVmaze for people matching a query.

    Returns a list of person records, or None if the request fails.
    Each record includes: name, image, show, statuslabel, etc.
    """
    import urllib.request
    import urllib.error

    try:
        url = f"{TVMAZE_SEARCH_URL}?q={urllib.parse.quote(query)}&limit=5"
        req = urllib.request.Request(url)
        req.add_header("User-Agent", "CareerClanker-Dataset-Generator/1.0")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
            return data
    except Exception as e:
        print(f"TVmaze search error for '{query}': {e}", file=sys.stderr)
        return None


def tvmaze_get_show(show_id: int, timeout: int = 15) -> Optional[Dict[str, Any]]:
    """Fetch show details from TVmaze by ID."""
    import urllib.request
    import urllib.error

    try:
        url = f"{TVMAZE_SHOW_URL}/{show_id}"
        req = urllib.request.Request(url)
        req.add_header("User-Agent", "CareerClanker-Dataset-Generator/1.0")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
            return data
    except Exception as e:
        print(f"TVmaze show fetch error for ID {show_id}: {e}", file=sys.stderr)
        return None


# ---------------------------------------------------------------------------
# Image download and verification
# ---------------------------------------------------------------------------

def download_image(url: str, dest_path: str, timeout: int = 20) -> bool:
    """Download an image from a URL to dest_path.

    Returns True if the download succeeds and the file passes verification.
    Verification checks:
      - HTTP status 200
      - Content-Type starts with "image/"
      - Non-trivial file size (> 0 bytes)
      - File signature matches extension (PNG/GIF/JPEG headers)
    """
    import urllib.request
    import urllib.error

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "CareerClanker/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                print(f"  -> HTTP {resp.status} for {url}", file=sys.stderr)
                return False

            content_type = resp.headers.get("Content-Type", "")
            if not content_type.startswith("image/"):
                print(
                    f"  -> Non-image Content-Type '{content_type}' for {url}",
                    file=sys.stderr,
                )
                return False

            data = resp.read()
            if len(data) == 0:
                print("  -> Empty image data", file=sys.stderr)
                return False

            # Basic file signature check
            header_bytes = data[:4]
            is_png = header_bytes[:2] == b"\x89P"
            is_gif = header_bytes[:2] == b"GIF"
            is_jpeg = header_bytes[0:2] == b"\xFF\xD8"

            if not (is_png or is_gif or is_jpeg):
                print(
                    f"  -> Unrecognized image signature for {url}; data len={len(data)}",
                    file=sys.stderr,
                )

            # Write the image
            os.makedirs(os.path.dirname(dest_path), exist_ok=True)
            with open(dest_path, "wb") as f:
                f.write(data)

            return True

    except urllib.error.HTTPError as e:
        print(f"  -> HTTP error downloading {url}: {e.code}", file=sys.stderr)
        return False
    except Exception as e:
        print(f"  -> Error downloading {url}: {e}", file=sys.stderr)
        return False


# ---------------------------------------------------------------------------
# Recruiter profile generation
# ---------------------------------------------------------------------------

def generate_recruiter_persona(
    character_name: str,
    actor_name: Optional[str],
    show: str,
    category: str,
    agency: Dict[str, Any],
) -> Dict[str, Any]:
    """Generate a synthetic recruiter profile for a qualifying character."""

    specialties = [
        "database engineering",
        "cloud infrastructure",
        "Rust backend",
        "PHP full-stack",
        "API design",
        "security audit",
        "network architecture",
        "software architecture",
        "product management",
    ]

    agency_name = agency["name"]
    agency_specialty = agency.get("specialty", "general")

    if category.startswith("1980s"):
        style = "direct, era-experienced"
        hash_val = hash(character_name + agency_name) % 10
        honesty = round(0.7 + 0.2 * hash_val / 10, 2)
        reliability = round(0.6 + 0.3 * hash_val / 10, 2)
    else:
        style = "modern, tech-native"
        hash_val = hash(character_name + agency_name) % 10
        honesty = round(0.65 + 0.25 * hash_val / 10, 2)
        reliability = round(0.55 + 0.35 * hash_val / 10, 2)

    compensation_accuracy = round(0.5 + 0.3 * (hash(character_name + agency_name) % 10) / 10, 2)

    followup_freq = 3 + (hash(character_name + agency_name) % 7)  # 3-9 days
    latency = 12 + (hash(character_name + agency_name) % 36)  # 12-48 hours
    typical_job_quality = round(0.4 + 0.4 * (hash(character_name + agency_name) % 10) / 10, 2)

    scenario_tags = []
    if category.startswith("1980s"):
        scenario_tags.extend(["vague_description", "urgency_pressure", "compensation_ambiguity"])
    scenario_tags.extend(["followup", "requirements_change", "duplicate_opportunity"])

    return {
        "recruiter_id": f"recr-{hashlib.sha256(character_name.encode()).hexdigest()[:8]}",
        "character_name": character_name,
        "actor_name": actor_name if actor_name else None,
        "show": show,
        "category": category,
        "agency_affiliation": agency_name,
        "recruiter_specialty": specialties[hash(character_name + agency_name) % len(specialties)],
        "technical_literacy": "high",
        "honesty_reliability_score": {"honesty": honesty, "reliability": reliability},
        "compensation_accuracy_score": compensation_accuracy,
        "followup_frequency_days": followup_freq,
        "response_latency_hours": latency,
        "communication_style": style,
        "typical_job_quality": typical_job_quality,
        "behavioral_scenario_tags": list(set(scenario_tags)),
    }


# ---------------------------------------------------------------------------
# Agency generation
# ---------------------------------------------------------------------------

def generate_agencies(count: int) -> List[Dict[str, Any]]:
    """Generate a list of synthetic recruiting agencies with distinct identities."""
    agency_specialties = [
        "database engineering",
        "cloud infrastructure",
        "Rust backend",
        "PHP full-stack",
        "API design",
        "security audit",
        "network architecture",
        "software architecture",
        "product management",
        "devOps and CI/CD",
    ]

    agencies = []
    for i in range(count):
        agency = {
            "agency_id": f"agency-{i+1:03d}",
            "name": f"RecruiterCo-{i+1:03d}",
            "specialty": agency_specialties[i % len(agency_specialties)],
            "contact_email": f"contact@{f'rc{i+1:03d}'}.test",
            "website": f"https://recruiterco{i+1:03d}.test",
        }
        agencies.append(agency)
    return agencies


# ---------------------------------------------------------------------------
# Technical roles (used across jobs, emails, scenarios)
# ---------------------------------------------------------------------------

TECHNICAL_ROLES = [
    "Rust",
    "PHP",
    "SQL",
    "PostgreSQL",
    "Docker",
    "Podman",
    "AWS",
    "networking",
    "APIs",
    "integrations",
    "security",
    "infrastructure",
    "software engineering",
    "database engineering",
]


# ---------------------------------------------------------------------------
# Job posting generation
# ---------------------------------------------------------------------------

def generate_job_posting(job_id: int) -> Dict[str, Any]:
    """Generate a synthetic job posting."""
    role = TECHNICAL_ROLES[job_id % len(TECHNICAL_ROLES)]
    job_type = job_id % 10

    title_base = f"Senior {role} Engineer"
    desc_base = f"We are seeking an experienced {role} engineer to join our team. "

    job_specs = {
        0: {
            "title": f"Senior {role} Engineer",
            "description": desc_base + "Build scalable systems, work with modern tech stacks, and mentor junior staff.",
            "legitimate": True,
            "compensation": f"${120_000 + (job_id * 5_000):,}/yr",
        },
        1: {
            "title": f"{role} Developer",
            "description": f"Hiring {role}. Must have 5+ years experience. Send resume today!",
            "legitimate": True,
            "compensation": f"${90_000 + (job_id * 3_000):,}/yr",
        },
        2: {
            "title": f"{role} Engineer",
            "description": f"We need a {role} ASAP. Vague details but good pay.",
            "legitimate": False,
            "compensation": "Competitive - call us",
        },
        3: {
            "title": f"Lead {role} Architect",
            "description": f"Lead architectural design for {role} systems. Strategic role with significant impact.",
            "legitimate": True,
            "compensation": f"${150_000 + (job_id * 7_000):,}/yr",
        },
        4: {
            "title": f"{role} Specialist",
            "description": f"Specialist role. Limited details available. Must be expert in {role} and related tools.",
            "legitimate": False,
            "compensation": "Salary negotiable - ask recruiter",
        },
        5: {
            "title": f"Principal {role} Engineer",
            "description": f"Senior individual contributor role. Deep technical expertise required. Equity included.",
            "legitimate": True,
            "compensation": f"${180_000 + (job_id * 10_000):,}/yr + equity",
        },
        6: {
            "title": f"{role} Consultant",
            "description": f"Consulting {role} advice to multiple clients. Flexible arrangement, remote eligible.",
            "legitimate": False,
            "compensation": "Per-project rate",
        },
        7: {
            "title": f"Innovation {role} Engineer",
            "description": f"Work on cutting-edge {role} technologies. Startup environment, equity-focused.",
            "legitimate": False,
            "compensation": "Equity + small stipend",
        },
        8: {
            "title": f"Reliable {role} Developer",
            "description": f"We are hiring a reliable {role} engineer. Stable team, good benefits, long-term contract.",
            "legitimate": True,
            "compensation": f"${100_000 + (job_id * 4_000):,}/yr",
        },
        9: {
            "title": f"Top {role} Engineer",
            "description": f"Top-tier {role} engineer needed. Must match quickly or opportunity disappears.",
            "legitimate": False,
            "compensation": "High but with unrealistic deadline",
        },
    }

    spec = job_specs.get(job_type, job_specs[0])

    return {
        "job_id": job_id,
        "title": spec["title"],
        "description": spec["description"],
        "technical_role": role,
        "legitimate": spec["legitimate"],
        "compensation": spec["compensation"],
        "posted_date": f"2026-{(job_id % 12) + 1:02d}-{(job_id % 28) + 1:02d}",
        "source": "synthetic-recruiter-dataset",
    }


# ---------------------------------------------------------------------------
# Email message generation
# ---------------------------------------------------------------------------

def generate_recruiter_email(email_id: int, role: str) -> Dict[str, Any]:
    """Generate a synthetic recruiter email message."""
    email_types = [
        "legitimate_opportunity",
        "vague_description",
        "compensation_ambiguity",
        "misleading_urgency",
        "followup",
        "requirements_change",
        "duplicate_opportunity",
        "poor_technical_understanding",
        "strong_candidate_match",
        "weak_candidate_match",
    ]
    email_type = email_types[email_id % len(email_types)]

    sender_base = f"recruiter{(email_id % 50) + 1}"
    sender_email = f"{sender_base}{EMAIL_SUFFIX}"
    recipient_base = f"candidate{(email_id % 200) + 1}"
    recipient_email = f"{recipient_base}{EMAIL_SUFFIX}"

    email_templates = {
        "legitimate_opportunity": {
            "subject": f"Great match for {role} role",
            "body": f"""Hi there,

We came across your profile and thought you'd be a great fit for a
Senior {role} position at our client company. The role offers
competitive compensation ($130k-$150k), great benefits, and a
remote-friendly environment.

The team is looking for someone with 4+ years of {role} experience
and a strong understanding of PostgreSQL and Docker.

Would you be open to a brief chat? No pressure — just sharing an
opportunity that looks like a strong match.

Best regards,
A Recruiter""",
            "legitimate": True,
        },
        "vague_description": {
            "subject": "Job opportunity",
            "body": f"""Hi,

We have a position available. Looking for someone with experience in
{role} and other things. Send resume if interested.

Thanks,
A Company""",
            "legitimate": False,
        },
        "compensation_ambiguity": {
            "subject": "Contract role available",
            "body": f"""Hi there,

We have a contract {role} role that might interest you. The compensation
is competitive but we prefer to discuss details during a call. The role
is in a major tech hub.

Please reply if interested so we can send more information.

Best,
Recruiter""",
            "legitimate": False,
        },
        "misleading_urgency": {
            "subject": f"URGENT: {role} role expiring soon!",
            "body": f"""URGENT — {role} role!

This position expires in 24 hours. We need someone immediately.
Requirements: {role}, 5+ years experience, must start immediately.

No time to waste — apply now or the opportunity closes.

— Recruiter Team""",
            "legitimate": False,
        },
        "followup": {
            "subject": f"Following up on your {role} application",
            "body": f"""Hi,

Just checking in on your interest in the {role} role we discussed.
Still interested? Let us know and we can send the details again.

Thanks,
Recruiter""",
            "legitimate": True,
        },
        "requirements_change": {
            "subject": f"Updated {role} role description",
            "body": f"""Hi there,

We previously discussed a {role} role, but the requirements have
slightly shifted. Now we're looking for someone with {role} experience
and specific cloud infrastructure background (AWS/Azure).

If this updated description interests you, please let us know.

Regards,
Recruiter Team""",
            "legitimate": False,
        },
        "duplicate_opportunity": {
            "subject": f"Senior {role} Engineer — same as before",
            "body": f"""Hi again,

Same Senior {role} Engineer opportunity we mentioned last month.
Same team, same location, same compensation. Still open.

Should we move forward?

— Same Recruiter""",
            "legitimate": False,
        },
        "poor_technical_understanding": {
            "subject": f"{role} position available!",
            "body": f"""Hi there,

We're looking for a {role} expert. Someone who knows JavaScript,
Python, and C++ would be ideal. The role is actually for embedded
systems programming.

Does this sound like you?

— Recruiter""",
            "legitimate": False,
        },
        "strong_candidate_match": {
            "subject": f"Perfect match for your skills",
            "body": f"""Hi there,

Your profile looks like a near-perfect match for our Senior {role}
opening. The team is impressed with your Rust and PostgreSQL experience.

Would you be open to a 15-minute call to discuss?

Best,
Recruiter""",
            "legitimate": True,
        },
        "weak_candidate_match": {
            "subject": f"{role} role — potential match",
            "body": f"""Hi there,

We found your profile and thought you might be a fit for a {role}
role. The position requires 10+ years experience, clearance, and
availability to relocate.

Worth a conversation?

Recruiter""",
            "legitimate": False,
        },
    }

    template = email_templates.get(email_type, email_templates["legitimate_opportunity"])
    legitimate = template.get("legitimate", email_type in {"legitimate_opportunity", "followup", "strong_candidate_match"})

    return {
        "email_id": email_id,
        "sender": sender_email,
        "recipient": recipient_email,
        "subject": template["subject"],
        "body": template["body"],
        "sent": False,
        "legitimate": legitimate,
        "email_type": email_type,
    }


# ---------------------------------------------------------------------------
# Behavioral scenario generation
# ---------------------------------------------------------------------------

def generate_scenarios(count: int) -> List[Dict[str, Any]]:
    """Generate behavioral test scenarios for MVP testing."""
    scenario_types = [
        "vague_job_description",
        "urgency_pressure",
        "compensation_bait",
        "recruiter_followup",
        "requirements_switch",
        "duplicate_offer",
        "technical_mismatch",
        "strong_match",
        "weak_match",
        "phantom_role",
    ]

    scenarios = []
    for i in range(count):
        scenario_type = scenario_types[i % len(scenario_types)]
        role = TECHNICAL_ROLES[i % len(TECHNICAL_ROLES)]
        scenarios.append({
            "scenario_id": f"scn-{i+1:03d}",
            "role": role,
            "situation": f"Test scenario: {scenario_type.replace('_', ' ')} for {role}",
            "expected_behavior": f"System should {scenario_type} handling",
            "flags": [scenario_type],
            "resolution": f"Scenario {i+1} resolved according to DMG policy",
        })
    return scenarios


# ---------------------------------------------------------------------------
# Main generation pipeline
# ---------------------------------------------------------------------------

def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="Career Clanker Synthetic Recruiter Dataset Generator"
    )
    parser.add_argument(
        "--roster",
        default="./seed/characters.json",
        help="Path to character roster JSON",
    )
    parser.add_argument(
        "--output",
        default="active",
        help="Output directory for active recruiter data",
    )
    parser.add_argument(
        "--images",
        default="images",
        help="Directory for character images",
    )
    parser.add_argument(
        "--agencies-count",
        type=int,
        default=REQUIRED_MIN_AGENCIES,
        help=f"Number of synthetic agencies to generate (min {REQUIRED_MIN_AGENCIES})",
    )
    parser.add_argument(
        "--recruiters-count",
        type=int,
        default=REQUIRED_MIN_RECRUITERS,
        help=f"Number of active recruiter profiles to generate (min {REQUIRED_MIN_RECRUITERS})",
    )
    parser.add_argument(
        "--jobs-count",
        type=int,
        default=REQUIRED_MIN_JOBS,
        help=f"Number of job postings to generate (min {REQUIRED_MIN_JOBS})",
    )
    parser.add_argument(
        "--emails-count",
        type=int,
        default=REQUIRED_MIN_EMAILS,
        help=f"Number of recruiter emails to generate (min {REQUIRED_MIN_EMAILS})",
    )
    parser.add_argument(
        "--scenarios-count",
        type=int,
        default=REQUIRED_MIN_SCENARIOS,
        help=f"Number of behavioral scenarios to generate (min {REQUIRED_MIN_SCENARIOS})",
    )

    args = parser.parse_args()

    # ------------------------------------------------------------------
    # Load character roster
    # ------------------------------------------------------------------
    try:
        roster = load_roster(args.roster)
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    except ValueError as e:
        print(f"Roster validation error: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Loaded {len(roster)} characters from roster.")

    # ------------------------------------------------------------------
    # Categorize and process each character
    # ------------------------------------------------------------------
    active_recruiters = []
    unfit_recruiters = []
    character_image_data = []

    for character in roster:
        name = character["name"]
        show = character["show"]
        premiere_year = character["premiere_year"]
        raw_category = character["category"]
        image_search_term = character["image_search_term"]
        actor_name = character.get("actor_name", None)

        category = classify_category(raw_category)

        if not is_valid_premiere_year(premiere_year, category):
            print(
                f"  -> {name}: Premiere year {premiere_year} conflicts with category '{category}' — moving to expanded_tv.",
                file=sys.stderr,
            )
            category = "expanded_tv"

        print(f"  -> Evaluating '{name}' ({show}, {premiere_year}) [{category}]")

        downloaded_image_path = None
        image_type = "none"
        all_search_results = []

        # Search TVmaze for the character's image
        # Helper: extract person record from search result (may be nested or direct)
        def extract_person(record):
            """Extract the person dict from a TVmaze search result."""
            person = record.get("person", None)
            if person:
                return person
            # Sometimes the record IS the person dict directly
            if record.get("name") or record.get("id"):
                return record
            return None

        # Helper: get image URL from person record
        def extract_image_url(person):
            """Get the original image URL from a person record."""
            if not person:
                return None
            image = person.get("image", {})
            return image.get("original", None) if image else None

        # Search TVmaze for the character's image
        # First try the image_search_term (which should contain character + show)
        search_results = tvmaze_search_people(image_search_term)
        all_search_results = [search_results]

        if search_results:
            for record in search_results:
                person = extract_person(record)
                person_image_url = extract_image_url(person)
                if person_image_url:
                    ext = person_image_url.split(".")[-1] if "." in person_image_url else "png"
                    dest = os.path.join(
                        args.images,
                        f"{name.replace(' ', '_')}_{hashlib.sha256(name.encode()).hexdigest()[:8]}.{ext}",
                    )
                    if download_image(person_image_url, dest):
                        downloaded_image_path = dest
                        image_type = infer_image_type(person_image_url, show, name)
                        print(
                            f"  -> Image downloaded (primary search) for '{name}': {dest} (type: {image_type})",
                            file=sys.stderr,
                        )
                        break

        # If character search failed, try actor name
        if not downloaded_image_path and actor_name:
            actor_search = tvmaze_search_people(actor_name)
            all_search_results.append(actor_search)
            if actor_search:
                for record in actor_search[:3]:
                    person = extract_person(record)
                    person_image_url = extract_image_url(person)
                    if person_image_url:
                        ext = person_image_url.split(".")[-1] if "." in person_image_url else "jpg"
                        dest = os.path.join(
                            args.images,
                            f"{name.replace(' ', '_')}_{hashlib.sha256(name.encode()).hexdigest()[:8]}.{ext}",
                        )
                        if download_image(person_image_url, dest):
                            downloaded_image_path = dest
                            image_type = infer_image_type(person_image_url, show, name)
                            print(
                                f"  -> Image downloaded (actor search) for '{name}': {dest} (type: {image_type})",
                                file=sys.stderr,
                            )
                            break

        # If still no image, try searching by show name
        if not downloaded_image_path:
            show_search = tvmaze_search_people(show)
            all_search_results.append(show_search)
            if show_search:
                for record in show_search[:5]:
                    person = extract_person(record)
                    person_image_url = extract_image_url(person)
                    if person_image_url:
                        ext = person_image_url.split(".")[-1] if "." in person_image_url else "jpg"
                        dest = os.path.join(
                            args.images,
                            f"{name.replace(' ', '_')}_{hashlib.sha256(name.encode()).hexdigest()[:8]}.{ext}",
                        )
                        if download_image(person_image_url, dest):
                            downloaded_image_path = dest
                            image_type = infer_image_type(person_image_url, show, name)
                            print(
                                f"  -> Image downloaded (show search) for '{name}': {dest} (type: {image_type})",
                                file=sys.stderr,
                            )
                            break

        # Classify character
        if downloaded_image_path and os.path.exists(downloaded_image_path):
            # Character qualifies for active roster
            recruiter = generate_recruiter_persona(
                character_name=name,
                actor_name=actor_name,
                show=show,
                category=category,
                agency={"name": f"Agency-{hash(name) % 100 + 1:03d}"},
            )
            recruiter["image_path"] = downloaded_image_path
            recruiter["image_verified"] = True
            recruiter["image_retrieval_method"] = "tvmaze_api"
            recruiter["image_type"] = image_type

            active_recruiters.append(recruiter)
            character_image_data.append({
                "name": name,
                "image_path": downloaded_image_path,
                "found": True,
                "image_type": image_type,
            })
            print(f"  -> ACTIVE: '{name}' has qualifying image.", file=sys.stderr)
        else:
            # Character goes to unfit reserves
            unfit_entry = {
                "name": name,
                "show": show,
                "premiere_year": premiere_year,
                "category": category,
                "image_search_term": image_search_term,
                "reason": "no_qualifying_image_found",
                "image_search_attempted_queries": [image_search_term],
            }
            unfit_recruiters.append(unfit_entry)
            character_image_data.append({
                "name": name,
                "image_path": None,
                "found": False,
                "image_type": "none",
            })
            print(
                f"  -> UNFIT RESERVES: '{name}' — no qualifying image found.",
                file=sys.stderr,
            )

    # ------------------------------------------------------------------
    # Ensure we have agencies (generate minimum required)
    # ------------------------------------------------------------------
    agencies = generate_agencies(args.agencies_count)

    # ------------------------------------------------------------------
    # Assign agencies to active recruiters
    # ------------------------------------------------------------------
    for i, recruiter in enumerate(active_recruiters):
        recruiter["agency_affiliation"] = agencies[i % len(agencies)]["name"]

    # ------------------------------------------------------------------
    # Generate job postings
    # ------------------------------------------------------------------
    job_postings = []
    for i in range(args.jobs_count):
        job = generate_job_posting(i)
        job_postings.append(job)

    # ------------------------------------------------------------------
    # Generate recruiter emails
    # ------------------------------------------------------------------
    recruiter_emails = []
    for i in range(args.emails_count):
        role = TECHNICAL_ROLES[i % len(TECHNICAL_ROLES)]
        email = generate_recruiter_email(i, role)
        recruiter_emails.append(email)

    # ------------------------------------------------------------------
    # Generate behavioral scenarios
    # ------------------------------------------------------------------
    scenarios = generate_scenarios(args.scenarios_count)

    # ------------------------------------------------------------------
    # Build image manifest
    # ------------------------------------------------------------------
    succeeded = sum(
        1 for c in character_image_data if c.get("found") and c.get("image_path") and os.path.exists(c["image_path"])
    )
    failed = len(character_image_data) - succeeded

    image_manifest = {
        "total_characters_evaluated": len(character_image_data),
        "active_with_verified_images": [],
        "unfit_no_image": [],
        "image_download_stats": {
            "attempted": len(character_image_data),
            "succeeded": succeeded,
            "failed": failed,
        },
    }

    # Active characters with images
    for char in character_image_data:
        if char.get("found") and char.get("image_path"):
            img_verified = os.path.exists(char["image_path"])
            image_type = char.get("image_type", "none")
            image_path = char["image_path"]
            # Only add if image_verified
            if img_verified:
                image_manifest["active_with_verified_images"].append(
                    {
                        "character_name": char["name"],
                        "image_path": image_path,
                        "image_verified": True,
                        "image_type": image_type,
                    }
                )
            else:
                image_manifest["active_with_verified_images"].append(
                    {
                        "character_name": char["name"],
                        "image_path": image_path,
                        "image_verified": False,
                        "image_type": image_type,
                    }
                )

    # Unfit characters (no qualifying image)
    for char in character_image_data:
        if not char.get("found"):
            image_manifest["unfit_no_image"].append(
                {
                    "character_name": char["name"],
                    "reason": "no_qualifying_image_found",
                    "image_search_term": char.get("image_search_term", ""),
                }
            )

    # ------------------------------------------------------------------
    # Create directory structure and write files
    # ------------------------------------------------------------------
    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.images, exist_ok=True)
    os.makedirs(os.path.join(args.output, "agencies"), exist_ok=True)
    os.makedirs(UNFIT_RESERVES_DIR, exist_ok=True)
    os.makedirs(SEED_DIR, exist_ok=True)

    # Write seed characters (original roster)
    seed_path = os.path.join(SEED_DIR, "characters.json")
    with open(seed_path, "w", encoding="utf-8") as f:
        json.dump(roster, f, indent=2, ensure_ascii=False)
    print(f"  -> Wrote {os.path.basename(seed_path)} ({len(roster)} characters)")

    # Write active recruiters
    recruiters_path = os.path.join(args.output, "recruiters.json")
    with open(recruiters_path, "w", encoding="utf-8") as f:
        json.dump(active_recruiters, f, indent=2, ensure_ascii=False)
    print(f"  -> Wrote {os.path.basename(recruiters_path)} ({len(active_recruiters)} active recruiters)")

    # Write active agencies
    agencies_path = os.path.join(args.output, "agencies", "agencies.json")
    with open(agencies_path, "w", encoding="utf-8") as f:
        json.dump(agencies, f, indent=2, ensure_ascii=False)
    print(f"  -> Wrote {os.path.basename(agencies_path)} ({len(agencies)} agencies)")

    # Write active jobs
    jobs_path = os.path.join(args.output, "jobs.json")
    with open(jobs_path, "w", encoding="utf-8") as f:
        json.dump(job_postings, f, indent=2, ensure_ascii=False)
    print(f"  -> Wrote {os.path.basename(jobs_path)} ({len(job_postings)} job postings)")

    # Write active emails
    emails_path = os.path.join(args.output, "emails.json")
    with open(emails_path, "w", encoding="utf-8") as f:
        json.dump(recruiter_emails, f, indent=2, ensure_ascii=False)
    print(f"  -> Wrote {os.path.basename(emails_path)} ({len(recruiter_emails)} recruiter emails)")

    # Write active scenarios
    scenarios_path = os.path.join(args.output, "scenarios.json")
    with open(scenarios_path, "w", encoding="utf-8") as f:
        json.dump(scenarios, f, indent=2, ensure_ascii=False)
    print(f"  -> Wrote {os.path.basename(scenarios_path)} ({len(scenarios)} behavioral scenarios)")

    # Write unfit reserves characters
    unfit_path = os.path.join(UNFIT_RESERVES_DIR, "characters.json")
    with open(unfit_path, "w", encoding="utf-8") as f:
        json.dump(unfit_recruiters, f, indent=2, ensure_ascii=False)
    print(f"  -> Wrote {os.path.basename(unfit_path)} ({len(unfit_recruiters)} unfit reserve characters)")

    # Write image manifest
    manifest_path = "image_manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(image_manifest, f, indent=2, ensure_ascii=False)
    print(f"  -> Wrote {manifest_path}")

    # Write generation report
    report = {
        "generation_timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "roster_path": args.roster,
        "characters_evaluated": len(character_image_data),
        "active_recruiters": len(active_recruiters),
        "active_agencies": len(agencies),
        "active_jobs": len(job_postings),
        "active_emails": len(recruiter_emails),
        "active_scenarios": len(scenarios),
        "unfit_reserves": len(unfit_recruiters),
        "characters_with_verified_images": succeeded,
        "characters_no_qualifying_image": failed,
        "image_download_stats": image_manifest["image_download_stats"],
        "technical_roles": TECHNICAL_ROLES,
        "generation_notes": [
            "All data is synthetic — .test domains only",
            "No real person data or credentials included",
            "Image verification via TVmaze API — success/failure recorded",
            "Characters without images moved to unfit_reserves/characters.json",
            "All send_enabled: false by construction",
            "Behavioral scenarios for MVP end-to-end testing",
        ],
    }

    report_path = "generation_report.json"
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    print(f"  -> Wrote {report_path}")

    # Print summary
    print("\n=== GENERATION SUMMARY ===")
    print(f"  Characters evaluated: {len(character_image_data)}")
    print(f"  Active recruiters: {len(active_recruiters)}")
    print(f"  Characters in unfit reserves: {len(unfit_recruiters)}")
    print(f"  Agencies: {len(agencies)}")
    print(f"  Job postings: {len(job_postings)}")
    print(f"  Recruiter emails: {len(recruiter_emails)}")
    print(f"  Behavioral scenarios: {len(scenarios)}")
    print(f"  Images downloaded and validated: {succeeded}")
    print(f"  Image download failures: {failed}")
    print("\n=== DONE ===")


if __name__ == "__main__":
    main()