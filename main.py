import os
import re
import hmac
import hashlib
import json
import logging
from io import BytesIO

import requests
import pytesseract
from PIL import Image, ImageEnhance, ImageFilter
from dotenv import load_dotenv
from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse

from scripts.uk_medicine_search import (
    search_medicine,
    normalise,
    get_forms,
    get_specific_forms,
    get_route,
    get_strengths,
    strengths_compatible,
    parse_strength_signatures,
    suggest_ingredient_corrections,
)
from scripts.nhs_medicine_info import format_medicine_information

# Load .env values and override stale environment values for this process.
load_dotenv(override=True)

app = FastAPI(
    title="MedCheck WhatsApp Backend",
    description="MedCheck UK medicine awareness backend",
    version="2.2.0",
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("medcheck")

# In-memory WhatsApp pagination cache. Results expire when the process restarts.
MATCH_PAGE_SIZE = 10
MATCH_RESULTS_CACHE = {}

VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")
ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
GRAPH_API_VERSION = os.getenv("GRAPH_API_VERSION", "v26.0")

GRAPH_API_URL = (
    f"https://graph.facebook.com/{GRAPH_API_VERSION}/"
    f"{PHONE_NUMBER_ID}/messages"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5500",
        "http://localhost:5500",
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.get("/")
async def home():
    return {
        "project": "MedCheck",
        "status": "running",
        "message": "MedCheck backend is working",
        "version": "2.2.0",
    }


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "project": "MedCheck",
        "version": "2.2.0",
    }


def send_whatsapp_text(recipient: str, message: str) -> bool:
    if not ACCESS_TOKEN or not PHONE_NUMBER_ID:
        logger.error("WhatsApp credentials are missing")
        return False

    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": recipient,
        "type": "text",
        "text": {
            "preview_url": False,
            "body": message[:4000],
        },
    }

    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }

    try:
        response = requests.post(
            GRAPH_API_URL,
            headers=headers,
            json=payload,
            timeout=20,
        )

        if response.ok:
            logger.info("WhatsApp reply sent successfully")
            return True

        logger.error(
            "WhatsApp API error: HTTP %s - %s",
            response.status_code,
            response.text[:1000],
        )
        return False

    except requests.RequestException:
        logger.exception("WhatsApp API connection failed")
        return False


def download_whatsapp_image(media_id: str):
    if not ACCESS_TOKEN:
        raise RuntimeError("WhatsApp access token is missing")

    headers = {
        "Authorization": f"Bearer {ACCESS_TOKEN}"
    }

    metadata_url = (
        f"https://graph.facebook.com/{GRAPH_API_VERSION}/{media_id}"
    )

    metadata_response = requests.get(
        metadata_url,
        headers=headers,
        timeout=20,
    )
    metadata_response.raise_for_status()

    image_url = metadata_response.json().get("url")

    if not image_url:
        raise RuntimeError("WhatsApp image URL unavailable")

    image_response = requests.get(
        image_url,
        headers=headers,
        timeout=30,
    )
    image_response.raise_for_status()

    return Image.open(
        BytesIO(image_response.content)
    ).convert("RGB")


def extract_text_from_image(image: Image.Image) -> str:
    """Fast OCR: two complementary Tesseract layouts on one enhanced image."""
    image = image.convert("RGB")
    if image.width < 1400:
        ratio = 1400 / image.width
        image = image.resize((1400, int(image.height * ratio)))
    gray = ImageEnhance.Contrast(image.convert("L")).enhance(2.0)
    gray = ImageEnhance.Sharpness(gray).enhance(1.4)

    outputs = []
    for psm in (6, 11):
        result = pytesseract.image_to_string(
            gray, config=f"--oem 3 --psm {psm}"
        )
        if result.strip():
            outputs.append(result.strip())

    # Preserve both passes but remove duplicate lines.
    lines, seen = [], set()
    for block in outputs:
        for line in block.splitlines():
            line = line.strip()
            key = re.sub(r"\\s+", " ", line.lower())
            if key and key not in seen:
                seen.add(key)
                lines.append(line)
    return "\\n".join(lines)


OCR_STOP_WORDS = {
    "the", "and", "for", "with", "from", "each", "every", "only",
    "contains", "cause", "can", "addiction", "warning", "caution",
    "keep", "children", "sight", "reach", "read", "leaflet", "before",
    "use", "used", "using", "store", "storage", "patient", "information",
    "pack", "tablets", "tablet", "capsules", "capsule", "medicine",
    "medicines", "relief", "pain", "action", "dose", "dosage", "daily",
    "route", "manufactured", "expiry", "date", "batch", "number",
    "film", "coated", "oral", "mg", "mcg", "microgram", "micrograms",
    "ml", "pharmacy", "pharmaceutical", "product", "brand",
    "below", "temperature", "sugar", "free", "lorem", "ipsum",
    "dolor", "amet", "consectetur", "adipiscing", "elit", "three",
    "days", "dual", "opioid", "coted", "ated",
}

OCR_WARNING_WORDS = {
    "addiction", "warning", "caution", "children", "leaflet",
    "storage", "expiry", "manufactured", "dosage", "patient",
    "sight", "reach",
}

KNOWN_INGREDIENT_ALIASES = {
    "ibuprofen": {"ibuprofen"},
    "codeine": {"codeine"},
    "paracetamol": {"paracetamol", "acetaminophen"},
    "aspirin": {"aspirin"},
    "naproxen": {"naproxen"},
    "diclofenac": {"diclofenac"},
    "nifedipine": {"nifedipine"},
    "promethazine": {"promethazine"},
    "azithromycin": {"azithromycin"},
    "amoxicillin": {"amoxicillin"},
    "clarithromycin": {"clarithromycin"},
    "doxycycline": {"doxycycline"},
    "cetirizine": {"cetirizine"},
    "loratadine": {"loratadine"},
    "omeprazole": {"omeprazole"},
    "lansoprazole": {"lansoprazole"},
    "metformin": {"metformin"},
    "atorvastatin": {"atorvastatin"},
    "amlodipine": {"amlodipine"},
}

FORM_AND_ROUTE_WORDS = {
    "tablet", "tablets", "capsule", "capsules", "caplet", "caplets",
    "solution", "solutions", "suspension", "suspensions", "syrup",
    "cream", "ointment", "drops", "drop", "powder", "sachet",
    "injection", "injectable", "ampoule", "ampoules", "infusion",
    "oral", "topical", "intravenous", "intramuscular", "subcutaneous",
    "ophthalmic", "otic", "nasal", "rectal", "inhaled", "inhalation",
    "effervescent", "soluble", "dispersible", "chewable",
    "modified", "prolonged", "extended", "release",
}


def clean_ocr_line(line: str) -> str:
    line = line.lower()
    line = line.replace("µg", "mcg").replace("μg", "mcg")
    line = re.sub(r"[^a-z0-9.%/\s+-]", " ", line)
    return re.sub(r"\s+", " ", line).strip()


def useful_ocr_words(text: str):
    words = re.findall(r"[a-z]{4,}", text.lower())

    return [
        word
        for word in words
        if word not in OCR_STOP_WORDS
        and word not in OCR_WARNING_WORDS
        and word not in FORM_AND_ROUTE_WORDS
    ]


def extract_medicine_evidence(ocr_text: str):
    cleaned = clean_ocr_line(ocr_text)
    words = set(re.findall(r"[a-z]+", cleaned))

    evidence = {
        "brand_words": set(),
        "ingredients": set(),
        "medicine_terms": set(),
        "strengths": set(),
        "forms": get_forms(cleaned),
        "specific_forms": get_specific_forms(cleaned),
        "route": get_route(cleaned),
        "special_forms": (
            words & {
                "effervescent", "soluble", "dispersible", "chewable",
                "orodispersible", "modified", "prolonged", "extended",
                "release", "gastro", "resistant", "enteric", "coated",
            }
        ),
        "sugar_free": ("sugar" in words and "free" in words),
    }

    # Trust strengths only on lines containing a known medicine identity clue.
    # This avoids using unrelated warning/daily-limit numbers from the whole pack.
    identity_clues = set(KNOWN_INGREDIENT_ALIASES)
    identity_clues.add("nurofen")
    strength_values = set()
    for line in cleaned.splitlines():
        line_words = set(re.findall(r"[a-z]+", line))
        if line_words.intersection(identity_clues):
            strength_values.update(get_strengths(line))
    evidence["strengths"] = strength_values

    # Preserve the Nurofen Plus brand evidence.
    if "nurofen" in words:
        evidence["brand_words"].add("nurofen")
        if "plus" in words:
            evidence["brand_words"].add("plus")

    # Identify known active ingredient names and aliases.
    for ingredient, aliases in KNOWN_INGREDIENT_ALIASES.items():
        if words.intersection(aliases):
            evidence["ingredients"].add(ingredient)

    # Fuzzy ingredient suggestions help recover spelling errors from OCR.
    corrected_terms = set()
    if not evidence["ingredients"]:
        # Fuzzy lookup is expensive. Try only a few likely identity words,
        # and use a stricter threshold to avoid accidental medicine matches.
        candidate_words = []
        for word in useful_ocr_words(cleaned):
            if len(word) >= 6 and word not in candidate_words:
                candidate_words.append(word)
        for word in candidate_words[:2]:
            corrected_terms.update(
                suggest_ingredient_corrections(
                    word, limit=1, min_score=0.76
                )
            )
    evidence["corrected_terms"] = corrected_terms

    # Extract other possible medicine identity words from OCR.
    for word in useful_ocr_words(cleaned):
        if len(word) >= 4 and not re.search(r"\d", word):
            evidence["medicine_terms"].add(word)

    logger.info(
        "Detected medicine evidence: brand=%s ingredients=%s terms=%s "
        "strengths=%s forms=%s route=%s",
        sorted(evidence["brand_words"]),
        sorted(evidence["ingredients"]),
        sorted(evidence["medicine_terms"]),
        sorted(evidence["strengths"]),
        sorted(evidence["specific_forms"]),
        evidence["route"],
    )

    return evidence


def build_ocr_queries(ocr_text: str):
    """Build a small set of high-value searches from noisy package OCR.

    Do not search every OCR word: leaflets and packaging contain many generic
    words that create thousands of irrelevant database searches. Prefer words
    on lines containing a strength, repeated identity-like words, and known
    ingredient names. Each query is unique and the full FTS candidate set for
    each useful query is still considered by search_medicine(limit=None).
    """
    evidence = extract_medicine_evidence(ocr_text)
    queries = []
    cleaned_lines = [clean_ocr_line(line) for line in ocr_text.splitlines()]

    # Terms on a line containing a medicine strength are more likely to be
    # the brand/product identity than unrelated packaging instructions.
    strength_lines = []
    for line in cleaned_lines:
        if get_strengths(line):
            strength_lines.append(line)

    scored_terms = {}
    for line in strength_lines:
        for word in useful_ocr_words(line):
            if len(word) >= 5 and word not in OCR_STOP_WORDS:
                scored_terms[word] = scored_terms.get(word, 0) + 5

    # Repeated long words are more likely to be medicine identity text.
    all_words = re.findall(r"[a-z]{5,}", clean_ocr_line(ocr_text))
    for word in all_words:
        if word not in OCR_STOP_WORDS and word not in OCR_WARNING_WORDS \
                and word not in FORM_AND_ROUTE_WORDS:
            scored_terms[word] = scored_terms.get(word, 0) + 1

    # Known ingredients are authoritative query terms and are always retained.
    for ingredient in sorted(evidence["ingredients"]):
        queries.append(ingredient)
    for ingredient in sorted(evidence.get("corrected_terms", set())):
        queries.append(ingredient)

    # Keep a small bounded set of likely identity words. This prevents noisy
    # OCR from launching a database search for every instruction on the box.
    ranked_terms = sorted(
        scored_terms,
        key=lambda word: (scored_terms[word], len(word), word),
        reverse=True,
    )
    selected_terms = ranked_terms[:4]

    for term in selected_terms:
        queries.append(term)
        for strength in sorted(evidence["strengths"]):
            queries.append(f"{term} {strength}")

    if evidence["brand_words"]:
        queries.append(" ".join(sorted(evidence["brand_words"])))

    # Remove duplicates and empty values while preserving priority order.
    unique_queries = []
    seen = set()
    for query in queries:
        query = re.sub(r"\s+", " ", str(query)).strip()
        key = normalise(query)
        if key and key not in seen:
            seen.add(key)
            unique_queries.append(query)

    # Keep webhook response time predictable: prioritise ingredients, corrected
    # ingredient candidates and exact brand phrases; cap database searches.
    unique_queries = unique_queries[:4]

    logger.info(
        "Prepared %s focused NHS search queries from OCR evidence",
        len(unique_queries),
    )
    logger.info("Selected OCR identity terms: %s", selected_terms)
    return unique_queries, evidence


def get_candidate_ingredient_names(result: dict):
    return {
        normalise(item.get("ingredient_name", ""))
        for item in result.get("ingredients", [])
    }


def _medicine_tokens(value: str) -> set:
    return set(
        re.findall(r"[a-z]{4,}", normalise(value))
    )


def candidate_identity_overlap(result: dict, evidence: dict):
    candidate_name_tokens = _medicine_tokens(
        result.get("name", "")
    )

    candidate_ingredient_tokens = set()

    for ingredient in result.get("ingredients", []):
        candidate_ingredient_tokens |= _medicine_tokens(
            ingredient.get("ingredient_name", "")
        )

    identity_tokens = (
        candidate_name_tokens | candidate_ingredient_tokens
    )

    ocr_terms = evidence.get("medicine_terms", set())
    corrected_tokens = set()
    for term in evidence.get("corrected_terms", set()):
        corrected_tokens |= _medicine_tokens(term)
    overlap = (ocr_terms | corrected_tokens).intersection(identity_tokens)

    return overlap


def _canonical_ingredient_name(value: str) -> str:
    """Normalise common salt/hydrate suffixes for identity comparison only."""
    words = normalise(value).split()
    suffixes = {
        "phosphate", "phosphates", "hemihydrate", "hydrochloride",
        "hydrobromide", "trihydrate", "monohydrate", "dihydrate",
        "hydrate", "anhydrous", "sodium", "potassium", "sulfate",
        "sulphate", "maleate", "mesilate", "besilate", "tartrate",
        "fumarate", "citrate", "succinate", "acetate",
    }
    while words and words[-1] in suffixes:
        words.pop()
    return " ".join(words)


def _as_set(value):
    if value is None:
        return set()
    if isinstance(value, str):
        return {value} if value else set()
    return set(value)


def validate_medicine_match(result: dict, evidence: dict) -> bool:
    """Reject candidates that conflict with OCR identity or pack details."""
    candidate_name = str(result.get("name", ""))
    if not candidate_name:
        return False

    # Require some identifying evidence. Generic packaging words are not enough.
    identity_overlap = candidate_identity_overlap(result, evidence)
    brand_words = _as_set(evidence.get("brand_words"))
    candidate_tokens = _medicine_tokens(candidate_name)
    for item in result.get("ingredients", []):
        candidate_tokens |= _medicine_tokens(item.get("ingredient_name", ""))
    if not identity_overlap and not brand_words.intersection(candidate_tokens) \
            and not evidence.get("ingredients"):
        return False

    # Active ingredients must match as a complete set. This rejects a single-
    # ingredient pack being confused with a combination medicine.
    detected = {
        _canonical_ingredient_name(item)
        for item in _as_set(evidence.get("ingredients"))
        if _canonical_ingredient_name(item)
    }
    candidate_ingredients = {
        _canonical_ingredient_name(item.get("ingredient_name", ""))
        for item in result.get("ingredients", [])
        if _canonical_ingredient_name(item.get("ingredient_name", ""))
    }
    if detected and not detected.issubset(candidate_ingredients):
        return False
    corrected = {
        _canonical_ingredient_name(item)
        for item in _as_set(evidence.get("corrected_terms"))
    }
    if corrected and not detected and not corrected.intersection(candidate_ingredients):
        return False

    # Strengths must match as a complete set, not merely share one value.
    # This rejects e.g. a 100mg/500mg combination record when OCR only
    # identifies a plain 500mg medicine. The database search helper parses
    # equivalent concentrations such as 5mg/5ml and 1mg/1ml consistently.
    detected_strengths = _as_set(evidence.get("strengths"))
    if detected_strengths:
        # Prefer dm+d ingredient-level strengths. This is essential for
        # combination products such as 8mg/500mg: the slash in a product
        # name must not be interpreted as a mathematical ratio.
        ingredient_strengths = [
            str(item.get("strength", "")).strip()
            for item in result.get("ingredients", [])
            if str(item.get("strength", "")).strip()
        ]
        candidate_strength_text = (
            " ".join(ingredient_strengths)
            if ingredient_strengths
            else candidate_name
        )
        detected_signatures = set()
        for detected_strength in detected_strengths:
            detected_text = str(detected_strength).strip()
            # A same-unit slash expression on a combination pack commonly
            # lists two active-ingredient strengths (for example 8mg/500mg).
            # Compare those as two strengths, not as a mathematical ratio.
            combo_strength = re.fullmatch(
                r"\s*(\d+(?:\.\d+)?)\s*(mg|mcg|micrograms?|µg|μg|g)"
                r"\s*/\s*(\d+(?:\.\d+)?)\s*(mg|mcg|micrograms?|µg|μg|g)\s*",
                detected_text,
                flags=re.IGNORECASE,
            )
            if combo_strength and combo_strength.group(2).lower() == combo_strength.group(4).lower():
                detected_signatures |= parse_strength_signatures(
                    f"{combo_strength.group(1)}{combo_strength.group(2)}"
                )
                detected_signatures |= parse_strength_signatures(
                    f"{combo_strength.group(3)}{combo_strength.group(4)}"
                )
            else:
                detected_signatures |= parse_strength_signatures(detected_text)
        candidate_signatures = set()
        for candidate_strength in ingredient_strengths:
            candidate_signatures |= parse_strength_signatures(
                candidate_strength
            )
        if not candidate_signatures:
            candidate_signatures = parse_strength_signatures(
                candidate_name
            )
        if not detected_signatures or not candidate_signatures:
            return False
        if detected_signatures != candidate_signatures:
            return False

    # Match dosage form where OCR provides one. Use the medicine name as the
    # source of candidate form evidence; never infer a missing form as a match.
    detected_forms = _as_set(evidence.get("specific_forms"))
    candidate_forms = _as_set(get_specific_forms(candidate_name))
    if detected_forms and (not candidate_forms or not detected_forms.intersection(candidate_forms)):
        return False

    broad_forms = _as_set(evidence.get("forms"))
    candidate_broad_forms = _as_set(get_forms(candidate_name))
    if broad_forms and (not candidate_broad_forms or not broad_forms.intersection(candidate_broad_forms)):
        return False

    # Distinct formulations must be explicitly visible in the OCR.
    candidate_normalised = normalise(candidate_name)
    candidate_words = set(candidate_normalised.split())
    candidate_special = set()
    special_phrases = {
        "effervescent": {"effervescent"},
        "soluble": {"soluble"},
        "dispersible": {"dispersible"},
        "chewable": {"chewable"},
        "orodispersible": {"orodispersible"},
        "modified release": {"modified", "release"},
        "prolonged release": {"prolonged", "release"},
        "extended release": {"extended", "release"},
        "gastro resistant": {"gastro", "resistant"},
        "enteric coated": {"enteric", "coated"},
    }
    for label, words in special_phrases.items():
        if words.issubset(candidate_words):
            candidate_special.add(label)

    detected_special_words = _as_set(evidence.get("special_forms"))
    detected_special_text = " ".join(sorted(detected_special_words))
    detected_special = set()
    for label, words in special_phrases.items():
        if words.issubset(set(detected_special_text.split())):
            detected_special.add(label)
    if candidate_special and not candidate_special.intersection(detected_special):
        return False
    if detected_special and not candidate_special.intersection(detected_special):
        return False

    # Sugar-free is a distinct product variant.
    candidate_sugar_free = "sugar free" in candidate_normalised
    if candidate_sugar_free != bool(evidence.get("sugar_free")):
        return False

    # Route must agree whenever both the pack and database state one.
    detected_route = evidence.get("route")
    candidate_route = get_route(candidate_name)
    if detected_route and candidate_route and detected_route != candidate_route:
        return False

    return True


def find_medicine_matches(ocr_text: str):
    """Search a broad set of NHS dm+d candidates and return every validated hit."""
    queries, evidence = build_ocr_queries(ocr_text)
    logger.info("Medicine search queries: %s", queries)

    if not queries:
        logger.warning("No medicine identity evidence detected")
        return []

    matches = {}

    # The query builder deliberately limits noisy OCR to a few high-value
    # terms. Each query is searched once; each search still retrieves all
    # matching FTS-index candidates because limit=None is intentional.
    for query_number, query in enumerate(queries, start=1):
        logger.info(
            "NHS search %s/%s: %s",
            query_number,
            len(queries),
            query,
        )
        try:
            # Retrieve every FTS-indexed candidate for this OCR-derived query.
            # Results are then strictly validated against the OCR evidence.
            # This avoids silently truncating the NHS dm+d search at 100.
            results = search_medicine(query, limit=None)
            for result in results:
                if not validate_medicine_match(result, evidence):
                    continue

                record_id = str(result.get("record_id", ""))
                if not record_id:
                    continue

                previous = matches.get(record_id)
                if previous is None or result.get("ranking_score", 0) > previous.get("ranking_score", 0):
                    matches[record_id] = result
        except Exception:
            logger.exception("NHS medicine search failed: %s", query)

    ranked = sorted(
        matches.values(),
        key=lambda item: (
            item.get("strength_match") is True,
            item.get("form_match") is True,
            item.get("ranking_score", 0),
            item.get("name", ""),
        ),
        reverse=True,
    )

    # Do not force every result to have the same ingredient set as the top
    # result. The strict validator already checks each candidate against OCR.
    logger.info("Validated NHS medicine matches: %s", len(ranked))
    return ranked


def get_match_page(sender: str, page: int = 0):
    """Return one page of cached matches for a WhatsApp sender."""
    cached = MATCH_RESULTS_CACHE.get(sender)
    if not cached:
        return None, None, None

    start = page * MATCH_PAGE_SIZE
    end = start + MATCH_PAGE_SIZE
    results = cached[start:end]
    if not results:
        return [], page, len(cached)
    return results, page, len(cached)


def format_medicine_results(matches):
    if not matches:
        return (
            "MEDCHECK\n\n"
            "I could not identify this medicine confidently from the photograph.\n"
            "Please send a clear close-up photo of the front and the side showing the name, ingredient and strength.\n\n"
            "Do not take an unidentified medicine. Ask a pharmacist if you are unsure."
        )

    top = matches[0]
    ingredients = top.get("ingredients", [])
    ingredient_lines = []
    for item in ingredients:
        name = item.get("ingredient_name", "")
        strength = item.get("strength", "")
        if name:
            ingredient_lines.append(f"{name}" + (f" ({strength})" if strength else ""))

    identity = top.get("name", "Medicine identified from the photograph")
    return (
        "MEDCHECK – MEDICINE IDENTIFICATION\n\n"
        f"Possible medicine: {identity}\n"
        + ("Active ingredient(s): " + ", ".join(ingredient_lines) + "\n\n" if ingredient_lines else "\n")
        + "This is an automated image/text match, not authentication of the physical pack. "
          "Please compare the name, ingredient and strength with the actual packaging."
    )


def build_complete_medicine_report(matches):
    if not matches:
        return format_medicine_results(matches)

    top = matches[0]
    medicine_id = str(top.get("record_id", ""))
    try:
        info = format_medicine_information(
            medicine_id,
            medicine_name=top.get("name", ""),
            ingredients=top.get("ingredients", []),
            dosage_form=top.get("specific_forms", []),
        )
    except Exception:
        logger.exception("Patient medicine information lookup failed")
        info = None

    if not info:
        info = (
            "I could not retrieve verified patient information for this medicine. "
            "Please check its leaflet and ask a pharmacist or doctor. Do not rely on this model."
        )

    identity = format_medicine_results([top])
    report = identity + "\n\n" + info
    # WhatsApp text messages have a 4,000-character limit; keep a safety margin.
    if len(report) > 3900:
        report = report[:3850].rsplit("\n", 1)[0] + "\n\nFor full details, consult the official NHS source above or the product leaflet."
    return report


def process_medicine_image(sender: str, image_data: dict):
    media_id = image_data.get("id")

    if not media_id:
        send_whatsapp_text(
            sender,
            "I couldn't access your image. Please send it again.",
        )
        return

    try:
        logger.info("Downloading WhatsApp medicine image")

        image = download_whatsapp_image(media_id)

        logger.info(
            "Image downloaded: %s",
            image.size,
        )

        extracted_text = extract_text_from_image(image)

        logger.info(
            "OCR completed. Extracted characters: %s",
            len(extracted_text),
        )

        # Do not log raw OCR text: packaging photos may contain personal data.

        if not extracted_text.strip():
            send_whatsapp_text(
                sender,
                "I couldn't read the medicine packaging clearly. "
                "Please send a clearer photo.",
            )
            return

        matches = find_medicine_matches(extracted_text)
        # Keep matches internally for diagnostics, but never expose NHS IDs or
        # duplicate database records in the patient-facing WhatsApp response.
        MATCH_RESULTS_CACHE[sender] = matches
        report = build_complete_medicine_report(matches)
        send_whatsapp_text(sender, report)

    except Exception:
        logger.exception(
            "Medicine image processing failed"
        )

        send_whatsapp_text(
            sender,
            "MedCheck could not process your image right now. "
            "Please try again with a clear photo.",
        )


@app.get("/webhook")
async def verify_webhook(request: Request):
    mode = request.query_params.get("hub.mode")
    token = request.query_params.get("hub.verify_token")
    challenge = request.query_params.get("hub.challenge")

    if mode == "subscribe" and token == VERIFY_TOKEN:
        logger.info("WhatsApp webhook verified")
        return PlainTextResponse(
            content=challenge or ""
        )

    raise HTTPException(
        status_code=403,
        detail="Webhook verification failed",
    )


async def validate_signature(request: Request):
    if not APP_SECRET:
        raise HTTPException(
            status_code=500,
            detail="WhatsApp app secret is not configured",
        )

    signature = request.headers.get(
        "X-Hub-Signature-256"
    )

    if not signature:
        raise HTTPException(
            status_code=401,
            detail="Missing webhook signature",
        )

    body = await request.body()

    expected = "sha256=" + hmac.new(
        APP_SECRET.encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(
        signature,
        expected,
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid webhook signature",
        )

    return body


def process_whatsapp_message(message: dict):
    sender = message.get("from")
    message_type = message.get("type", "unknown")

    if not sender:
        logger.warning(
            "Incoming message has no sender"
        )
        return

    logger.info(
        "Incoming WhatsApp message type: %s",
        message_type,
    )

    if message_type == "text":
        incoming_text = (
            message.get("text", {})
            .get("body", "")
            .strip()
        )

        if incoming_text.lower() in {"more", "next", "next page"}:
            if sender not in MATCH_RESULTS_CACHE:
                reply = "Please send the medicine photograph again so I can retrieve its information."
            else:
                reply = "MedCheck shows one likely medicine identification rather than a list of similar database records. Please send another clear photo or ask a pharmacist if the pack details do not match."
        elif incoming_text.lower() in {
            "hi", "hello", "hey", "start"
        }:
            reply = (
                "Hello! Welcome to MedCheck.\n\n"
                "Send a clear photo of your medicine packaging to search "
                "UK NHS medicine records.\n\n"
                "MedCheck provides general medicine awareness. It is not "
                "a substitute for a pharmacist or doctor."
            )
        else:
            reply = (
                "Thank you for contacting MedCheck!\n\n"
                "Please send a clear photo of your medicine box, "
                "bottle or packaging."
            )

        send_whatsapp_text(
            sender,
            reply,
        )

    elif message_type == "image":
        logger.info(
            "Received WhatsApp medicine image"
        )

        process_medicine_image(
            sender,
            message.get("image", {}),
        )

    else:
        send_whatsapp_text(
            sender,
            "Welcome to MedCheck! Please send a text message "
            "or a clear photo of your medicine packaging.",
        )


@app.post("/webhook")
async def receive_webhook(request: Request):
    body = await validate_signature(request)

    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(
            status_code=400,
            detail="Invalid JSON payload",
        )

    logger.info(
        "WhatsApp webhook received"
    )

    try:
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                messages = (
                    change.get("value", {})
                    .get("messages", [])
                )

                for message in messages:
                    process_whatsapp_message(
                        message
                    )

    except Exception:
        logger.exception(
            "Error processing WhatsApp message"
        )

    return {
        "status": "received"
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="127.0.0.1",
        port=8001,
        reload=True,
    )
