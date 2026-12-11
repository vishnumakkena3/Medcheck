"""MedCheck NHS patient-information retrieval.

Uses the official NHS Medicines A-Z pages for medicine explanations. NHS dm+d
is used by the caller for identification only. Results are cached locally.
No dosage or indication is invented when an NHS page cannot be matched.
"""
from __future__ import annotations

import html
import json
import logging
import re
import sqlite3
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

import requests

LOGGER = logging.getLogger("medcheck.medicine_info")
NHS_INDEX = "https://www.nhs.uk/medicines/"
CACHE_DB = Path(__file__).resolve().parent.parent / "data" / "nhs_patient_info_cache.sqlite3"
CACHE_TTL_SECONDS = 60 * 60 * 24 * 30
TIMEOUT = (5, 12)
HEADERS = {"User-Agent": "MedCheck medicine-awareness prototype/1.0 (patient information lookup)"}

# Retain the project's existing, reviewed Nurofen Plus entry as an offline fallback.
CURATED = {
    "nurofen plus": {
        "uses": ["Short-term relief of pain when other painkillers have not worked sufficiently."],
        "facts": ["Contains ibuprofen, an anti-inflammatory painkiller, and codeine, an opioid painkiller."],
        "safety": ["Pharmacy-bought ibuprofen and codeine should not be used for more than 3 days.", "Codeine can cause dependence and drowsiness.", "Avoid alcohol and do not combine with other ibuprofen or NSAIDs unless a healthcare professional advises you."],
        "url": "https://www.nhs.uk/medicines/ibuprofen-and-codeine-nurofen-plus/",
    }
}

class NHSPageParser(HTMLParser):
    """Extract readable heading/paragraph/list text from the NHS main content."""
    def __init__(self):
        super().__init__()
        self.in_main = False
        self.main_depth = 0
        self.capture_tag = None
        self.capture = []
        self.items = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "main" or (tag == "div" and attrs.get("id") in {"main-content", "maincontent"}):
            self.in_main = True
            self.main_depth += 1
        if not self.in_main:
            return
        if tag in {"script", "style", "nav", "footer", "header"}:
            self.skip_depth += 1
        if self.skip_depth:
            return
        if tag in {"h1", "h2", "h3", "p", "li"}:
            self.capture_tag = tag
            self.capture = []

    def handle_data(self, data):
        if self.in_main and not self.skip_depth and self.capture_tag:
            text = re.sub(r"\s+", " ", data).strip()
            if text:
                self.capture.append(text)

    def handle_endtag(self, tag):
        if self.skip_depth:
            if tag in {"script", "style", "nav", "footer", "header"}:
                self.skip_depth -= 1
            return
        if self.capture_tag == tag:
            value = re.sub(r"\s+", " ", " ".join(self.capture)).strip()
            if value:
                self.items.append((tag, value))
            self.capture_tag = None
            self.capture = []
        if tag == "main" and self.main_depth:
            self.main_depth -= 1
            if not self.main_depth:
                self.in_main = False


def _connect():
    CACHE_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(CACHE_DB)
    conn.execute("CREATE TABLE IF NOT EXISTS page_cache (cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched_at INTEGER NOT NULL)")
    conn.commit()
    return conn


def _cache_get(key):
    try:
        with _connect() as conn:
            row = conn.execute("SELECT payload, fetched_at FROM page_cache WHERE cache_key=?", (key,)).fetchone()
        if row and time.time() - row[1] < CACHE_TTL_SECONDS:
            return json.loads(row[0])
    except Exception:
        LOGGER.exception("NHS cache read failed")
    return None


def _cache_put(key, payload):
    try:
        with _connect() as conn:
            conn.execute("INSERT OR REPLACE INTO page_cache(cache_key,payload,fetched_at) VALUES(?,?,?)", (key, json.dumps(payload, ensure_ascii=False), int(time.time())))
            conn.commit()
    except Exception:
        LOGGER.exception("NHS cache write failed")


def _normalise(text):
    text = html.unescape(str(text or "")).lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _fetch(url):
    cached = _cache_get(url)
    if cached is not None:
        return cached
    response = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    parser = NHSPageParser()
    parser.feed(response.text)
    payload = [{"tag": tag, "text": text} for tag, text in parser.items]
    if not payload:
        raise ValueError("No readable NHS page content was found")
    _cache_put(url, payload)
    return payload


def _find_nhs_page(medicine_name, ingredients):
    # Cache the directory once. It contains official NHS A-Z links and titles.
    links = _cache_get("__nhs_medicines_directory__")
    if links is None:
        response = requests.get(NHS_INDEX, headers=HEADERS, timeout=TIMEOUT)
        response.raise_for_status()
        class LinkParser(HTMLParser):
            def __init__(self):
                super().__init__(); self.links=[]; self.href=None; self.text=[]
            def handle_starttag(self, tag, attrs):
                if tag == "a":
                    self.href = dict(attrs).get("href"); self.text=[]
            def handle_data(self, data):
                if self.href is not None: self.text.append(data)
            def handle_endtag(self, tag):
                if tag == "a" and self.href is not None:
                    label = re.sub(r"\s+", " ", " ".join(self.text)).strip()
                    url = urljoin(NHS_INDEX, self.href)
                    if label and url.startswith("https://www.nhs.uk/medicines/") and url.rstrip("/") != NHS_INDEX.rstrip("/"):
                        self.links.append({"title":label,"url":url})
                    self.href=None; self.text=[]
        parser=LinkParser(); parser.feed(response.text); links=parser.links
        _cache_put("__nhs_medicines_directory__", links)
    candidates=[]
    targets=[medicine_name] + list(ingredients or [])
    targets=[_normalise(x) for x in targets if x]
    for link in links:
        title=_normalise(link["title"])
        score=0
        for target in targets:
            if not target: continue
            # Prefer exact generic ingredient page, then medicine title.
            if target == title: score=max(score, 100)
            elif target in title or title in target: score=max(score, 80)
            else:
                tw=set(target.split()); lw=set(title.split())
                overlap=len(tw & lw)
                if overlap: score=max(score, 20 + overlap*10)
        if score:
            candidates.append((score,link))
    if not candidates:
        return None
    candidates.sort(key=lambda x:(x[0],len(x[1]["title"])),reverse=True)
    # Require a meaningful ingredient/name overlap; avoid generic directory categories.
    return candidates[0][1] if candidates[0][0] >= 50 else None


def _sections(items):
    sections=[]; current="Overview"; buf=[]
    for item in items:
        text=item["text"]
        if item["tag"] in {"h1","h2","h3"}:
            if buf: sections.append((current,buf)); buf=[]
            current=text
        elif item["tag"] in {"p","li"}:
            if len(text)>2 and text not in buf: buf.append(text)
    if buf: sections.append((current,buf))
    return sections


def _pick(sections, keywords, limit=4):
    out=[]
    for heading, paragraphs in sections:
        h=_normalise(heading)
        if any(k in h for k in keywords):
            for p in paragraphs:
                if p not in out and len(p)>25:
                    out.append(p)
                if len(out)>=limit: return out
    return out


def _safe_bullets(lines, limit=4):
    return ["- "+x[:420] for x in lines[:limit]]


def format_medicine_information(nhs_id: str, medicine_name="", ingredients=None, dosage_form=None):
    """Return patient-friendly NHS-derived info for a dm+d-identified medicine."""
    ingredient_names=[]
    for item in ingredients or []:
        name=str(item.get("ingredient_name","")).strip()
        if name and name not in ingredient_names: ingredient_names.append(name)
    identity=medicine_name or ", ".join(ingredient_names) or "the medicine in your photograph"
    page=None
    try:
        page=_find_nhs_page(medicine_name, ingredient_names)
        if page:
            items=_fetch(page["url"])
            sections=_sections(items)
            uses=_pick(sections,["what it is used for","what it s used for","about"],4)
            works=_pick(sections,["how it works","how does it work"],3)
            howto=_pick(sections,["how and when to take","how to take"],4)
            side=_pick(sections,["side effects"],4)
            safety=_pick(sections,["who can and cannot take","cautions","taking it with other medicines","other medicines"],4)
            lines=[f"MEDCHECK – {identity}","", "ABOUT THIS MEDICINE"]
            lines += _safe_bullets(uses or ["The NHS page matched this medicine, but did not provide a separate uses section in the extracted content."])
            if works:
                lines += ["", "HOW IT WORKS"] + _safe_bullets(works,3)
            if howto:
                lines += ["", "HOW TO TAKE IT (NHS GUIDANCE)"] + _safe_bullets(howto,4)
            else:
                lines += ["", "DOSAGE", "The matched NHS page did not provide a dose in the information retrieved. Follow the leaflet for this exact product or your prescriber's instructions; ask a pharmacist if unsure."]
            if side:
                lines += ["", "POSSIBLE SIDE EFFECTS"] + _safe_bullets(side,4)
            if safety:
                lines += ["", "SAFETY AND PRECAUTIONS"] + _safe_bullets(safety,4)
            lines += ["", f"NHS source: {page['title']} – {page['url']}"]
            lines += ["", "IMPORTANT: MedCheck uses automated image/text matching and may identify a medicine incorrectly. Do NOT rely on this model to decide whether to take a medicine or what dose to use. Check the actual pack and patient leaflet, and confirm with a pharmacist or doctor. This is general information, not personal medical advice."]
            return "\n".join(lines)
    except Exception:
        LOGGER.exception("NHS patient-information retrieval failed for %s", identity)

    # Offline reviewed fallback for the existing curated entry.
    norm=_normalise(medicine_name)
    if "nurofen plus" in norm:
        data=CURATED["nurofen plus"]
        lines=[f"MEDCHECK – {identity}","","WHAT IT IS USED FOR"]+_safe_bullets(data["uses"])
        lines += ["","KEY FACTS"]+_safe_bullets(data["facts"])
        lines += ["","DOSAGE","Follow the leaflet for this exact product or your prescriber's/pharmacist's instructions. Do not exceed the pack dose."]
        lines += ["","SAFETY"]+_safe_bullets(data["safety"])
        lines += ["",f"NHS source: {data['url']}"]
        lines += ["","IMPORTANT: Do NOT rely on this model for diagnosis, treatment or dosing. Confirm with a pharmacist or doctor."]
        return "\n".join(lines)

    ingredients_text=", ".join(ingredient_names) if ingredient_names else "not confirmed"
    return "\n".join([
        f"MEDCHECK – {identity}",
        f"Active ingredient(s) identified in the database: {ingredients_text}.",
        "",
        "I could not retrieve a matching NHS patient-information page for this medicine. I will not guess its uses, dosage or side effects.",
        "Check the patient information leaflet supplied with this exact product and ask a pharmacist or doctor for advice. Do NOT rely on this model to decide whether to take it.",
    ])
