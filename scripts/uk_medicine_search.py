import re
import sqlite3
from functools import lru_cache
from decimal import Decimal, InvalidOperation
from pathlib import Path
from difflib import SequenceMatcher

BASE_DIR = Path(__file__).resolve().parent.parent
DB_FILE = BASE_DIR / "data" / "uk_medicines.db"

FORM_GROUPS = {
    "tablet": {"tablet", "tablets"},
    "capsule": {"capsule", "capsules", "caplet", "caplets"},
    "liquid": {"solution", "solutions", "suspension", "suspensions", "syrup"},
    "infusion": {"infusion", "infusions"},
    "injection": {"injection", "injections", "injectable", "ampoule", "ampoules"},
    "cream": {"cream", "creams"},
    "ointment": {"ointment", "ointments"},
    "drops": {"drop", "drops"},
    "powder": {"powder", "powders", "sachet", "sachets"},
    "suppository": {"suppository", "suppositories"},
}
SPECIFIC_FORMS = {
    "tablet": {"tablet", "tablets"},
    "capsule": {"capsule", "capsules", "caplet", "caplets"},
    "solution": {"solution", "solutions"},
    "suspension": {"suspension", "suspensions"},
    "syrup": {"syrup", "syrups"},
    "injection": {"injection", "injections", "injectable", "ampoule", "ampoules"},
    "infusion": {"infusion", "infusions"},
    "cream": {"cream", "creams"},
    "ointment": {"ointment", "ointments"},
    "drops": {"drop", "drops"},
    "powder": {"powder", "powders", "sachet", "sachets"},
    "suppository": {"suppository", "suppositories"},
}
SPECIAL_FORMS = {
    "effervescent", "soluble", "dispersible", "chewable",
    "modified", "prolonged", "extended", "release",
    "gastro-resistant", "enteric-coated",
}
STRENGTH_UNITS = {
    "258684004": "mg",
    "258682000": "microgram",
    "258683005": "gram",
    "258773002": "ml",
}
STOP_WORDS = {
    "the", "and", "for", "with", "in", "of", "to", "by",
    "usp", "ip", "bp", "dual", "action", "pain", "relief",
    "use", "only", "contains", "can", "cause", "addiction",
    "medicine", "medication", "each", "every", "pack", "packs",
    "oral", "topical", "injection", "injectable", "solution",
    "suspension", "syrup", "tablet", "tablets", "capsule",
    "capsules", "extended", "prolonged", "modified", "release",
}
STRENGTH_RE = re.compile(
    r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>micrograms?|mcg|µg|μg|mg|g|ml)"
    r"(?:\s*/\s*(?P<den>\d+(?:\.\d+)?)\s*(?P<denunit>micrograms?|mcg|µg|μg|mg|g|ml))?",
    re.I,
)


def normalise(text):
    text = str(text or "").lower().replace("µg", "mcg").replace("μg", "mcg")
    text = re.sub(r"(\d+(?:\.\d+)?)\s+(mg|mcg|micrograms?|g|ml)\b", r"\1\2", text)
    text = re.sub(r"[^a-z0-9./+-]+", " ", text)
    return " ".join(text.split())


def get_forms(text):
    words = set(normalise(text).split())
    return {group for group, terms in FORM_GROUPS.items() if words.intersection(terms)}


def get_specific_forms(text):
    words = set(normalise(text).split())
    return {form for form, terms in SPECIFIC_FORMS.items() if words.intersection(terms)}


def get_route(text):
    words = set(normalise(text).split())
    if words.intersection({
        "intravenous", "intramuscular", "subcutaneous", "injection",
        "injections", "injectable", "ampoule", "ampoules", "infusion",
    }):
        return "parenteral"
    if words.intersection({"oral", "orally", "mouth"}):
        return "oral"
    if words.intersection({"topical", "cutaneous"}):
        return "topical"
    if "ophthalmic" in words:
        return "ophthalmic"
    if "otic" in words:
        return "otic"
    if "nasal" in words:
        return "nasal"
    if "rectal" in words:
        return "rectal"
    if words.intersection({"inhalation", "inhaled"}):
        return "inhaled"
    return None


def _base_unit(value, unit):
    unit = (unit or "").lower()
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError):
        return None, None
    if unit == "mg":
        return amount, "mass_mg"
    if unit in {"mcg", "µg", "μg", "microgram", "micrograms"}:
        return amount / Decimal("1000"), "mass_mg"
    if unit in {"g", "gram", "grams"}:
        return amount * Decimal("1000"), "mass_mg"
    if unit == "ml":
        return amount, "volume_ml"
    return None, None


def parse_strength_signatures(text):
    found = set()
    for match in STRENGTH_RE.finditer(str(text or "").lower()):
        numerator, n_kind = _base_unit(match.group("num"), match.group("unit"))
        if numerator is None:
            continue
        if match.group("den") and match.group("denunit"):
            denominator, d_kind = _base_unit(match.group("den"), match.group("denunit"))
            if denominator is None or denominator == 0:
                continue
            if n_kind == "mass_mg" and d_kind == "volume_ml":
                found.add(("concentration", numerator / denominator))
            elif n_kind == d_kind:
                found.add(("ratio", numerator / denominator))
            else:
                found.add(("compound", n_kind, numerator, d_kind, denominator))
        else:
            found.add((n_kind, numerator))
    return found


def _same_signature(a, b):
    if not a or not b or a[0] != b[0]:
        return False
    if a[0] in {"mass_mg", "volume_ml", "concentration", "ratio"}:
        return abs(a[1] - b[1]) <= Decimal("0.0001")
    return a == b


def strengths_compatible(query_text, candidate_text):
    query_strengths = parse_strength_signatures(query_text)
    candidate_strengths = parse_strength_signatures(candidate_text)
    if not query_strengths or not candidate_strengths:
        return None
    return all(
        any(_same_signature(q, c) for c in candidate_strengths)
        for q in query_strengths
    )


def get_strengths(text):
    return {
        normalise(match.group(0)).replace(" ", "")
        for match in STRENGTH_RE.finditer(str(text or "").lower())
    }


def similarity(a, b):
    return SequenceMatcher(None, a, b).ratio()


def get_search_words(query):
    words = normalise(query).split()
    form_words = {word for terms in FORM_GROUPS.values() for word in terms}
    output = []
    for word in words:
        if word in STOP_WORDS or word in form_words or word in SPECIAL_FORMS:
            continue
        if re.search(r"\d", word) or len(word) < 3:
            continue
        if word not in output:
            output.append(word)
    return output


@lru_cache(maxsize=1)
def _ingredient_vocabulary():
    connection = sqlite3.connect(DB_FILE)
    try:
        return tuple(row[0] for row in connection.execute(
            "SELECT DISTINCT name FROM ingredients"
        ).fetchall())
    finally:
        connection.close()


@lru_cache(maxsize=512)
def suggest_ingredient_corrections(ocr_word, limit=3, min_score=0.60):
    """Cautious OCR spelling suggestions from the dm+d ingredient vocabulary."""
    token = normalise(ocr_word)
    if not token or len(token) < 5 or not token.isalpha():
        return []
    rows = _ingredient_vocabulary()
    from difflib import SequenceMatcher
    scored = []
    for name in rows:
        candidate = normalise(name)
        choices = [candidate] + [w for w in candidate.split() if len(w) >= 5]
        score = max((SequenceMatcher(None, token, w).ratio() for w in choices), default=0.0)
        if score >= min_score:
            scored.append((score, candidate))
    scored.sort(key=lambda x: (-x[0], x[1]))
    result, seen = [], set()
    for _, name in scored:
        if name not in seen:
            seen.add(name)
            result.append(name)
        if len(result) >= limit:
            break
    return result


def get_ingredients(connection, medicine_id):
    rows = connection.execute("""
        SELECT i.isid, i.name, mi.strength_numerator_value,
               mi.strength_numerator_unit_code, mi.strength_denominator_value,
               mi.strength_denominator_unit_code
        FROM medicine_ingredients mi
        JOIN ingredients i ON i.isid = mi.isid
        WHERE mi.vpid = COALESCE(
            (SELECT vpid FROM amp_vmp_links WHERE apid = ?), ?
        )
    """, (medicine_id, medicine_id)).fetchall()

    output = []
    for row in rows:
        numerator = row["strength_numerator_value"]
        n_unit = STRENGTH_UNITS.get(
            str(row["strength_numerator_unit_code"]),
            row["strength_numerator_unit_code"] or "",
        )
        denominator = row["strength_denominator_value"]
        d_unit = STRENGTH_UNITS.get(
            str(row["strength_denominator_unit_code"]),
            row["strength_denominator_unit_code"] or "",
        )
        strength = f"{numerator} {n_unit}".strip() if numerator else ""
        if denominator:
            strength += f" / {denominator} {d_unit}"
        output.append({
            "ingredient_id": row["isid"],
            "ingredient_name": row["name"],
            "strength": strength.strip(),
        })
    return output


def _word_match(query_words, candidate_words):
    if not query_words or not candidate_words:
        return 0.0
    matched = 0
    for query_word in query_words:
        if max(
            (similarity(query_word, candidate) for candidate in candidate_words),
            default=0,
        ) >= 0.85:
            matched += 1
    return matched / len(query_words)


def _candidate_strength_text(name, ingredients):
    return " ".join(
        [name] + [item.get("strength", "") for item in ingredients]
    )


def _group_linked_amp_vmp_records(connection, results):
    if not results:
        return results

    ids = [str(item["record_id"]) for item in results]
    placeholders = ",".join("?" for _ in ids)

    links = connection.execute(
        f"""
        SELECT apid, vpid
        FROM amp_vmp_links
        WHERE apid IN ({placeholders}) OR vpid IN ({placeholders})
        """,
        ids + ids,
    ).fetchall()

    group_for_id = {}
    for link in links:
        apid, vpid = str(link["apid"]), str(link["vpid"])
        group_for_id[apid] = vpid
        group_for_id[vpid] = vpid

    grouped = {}
    for item in results:
        record_id = str(item["record_id"])
        group_key = group_for_id.get(record_id, record_id)
        grouped.setdefault(group_key, []).append(item)

    output = []
    for group_key, members in grouped.items():
        representative = next(
            (member for member in members
             if str(member.get("record_type", "")).upper() == "AMP"),
            members[0],
        )
        combined = dict(representative)
        combined["related_record_ids"] = list(dict.fromkeys(
            str(member["record_id"]) for member in members
        ))
        combined["linked_vmp_id"] = group_key
        combined["linked_record_types"] = list(dict.fromkeys(
            str(member.get("record_type", "")) for member in members
        ))
        combined["ranking_score"] = max(
            member["ranking_score"] for member in members
        )
        output.append(combined)

    return output


def search_medicine(query, limit=10):
    query = normalise(query)
    if not query:
        return []

    query_words = get_search_words(query)
    query_forms = get_forms(query)
    query_specific_forms = get_specific_forms(query)
    query_route = get_route(query)
    query_strengths = parse_strength_signatures(query)

    if not query_words:
        return []

    connection = sqlite3.connect(DB_FILE)
    connection.row_factory = sqlite3.Row

    try:
        terms = []
        for word in query_words[:8]:
            safe = re.sub(r"[^a-z0-9]", "", word)
            if len(safe) >= 3:
                terms.append(f'"{safe[:3]}"*')

        if not terms:
            return []

        rows = connection.execute("""
            SELECT DISTINCT m.record_id, m.name, m.record_type,
                   m.source, m.source_region
            FROM medicines_fts AS f
            JOIN medicines AS m ON m.id = f.rowid
            WHERE medicines_fts MATCH ?
        """, (" OR ".join(terms),)).fetchall()

        best = {}

        for row in rows:
            candidate_name = normalise(row["name"])
            candidate_words = candidate_name.split()
            ingredients = get_ingredients(connection, row["record_id"])

            ingredient_words = []
            for ingredient in ingredients:
                ingredient_words.extend(
                    normalise(ingredient["ingredient_name"]).split()
                )

            name_score = _word_match(query_words, candidate_words)
            ingredient_score = _word_match(query_words, ingredient_words)
            exact_coverage = (
                sum(1 for word in query_words if word in candidate_words)
                / len(query_words)
            )

            score = max(name_score * 0.78, ingredient_score * 0.72)
            score += exact_coverage * 0.12

            candidate_strength_text = _candidate_strength_text(
                row["name"], ingredients
            )
            strength_match = None

            if query_strengths:
                strength_match = strengths_compatible(
                    query, candidate_strength_text
                )
                if strength_match is False:
                    continue
                if strength_match is True:
                    score += 0.12
                else:
                    score -= 0.04

            candidate_forms = get_forms(row["name"])
            candidate_specific_forms = get_specific_forms(row["name"])
            form_match = None

            if query_specific_forms:
                if (
                    candidate_specific_forms
                    and not query_specific_forms.intersection(candidate_specific_forms)
                ):
                    continue
                if candidate_specific_forms:
                    form_match = True
                    score += 0.07
                else:
                    score -= 0.025
            elif query_forms:
                if candidate_forms and not query_forms.intersection(candidate_forms):
                    continue
                if candidate_forms:
                    form_match = True
                    score += 0.04

            candidate_route = get_route(row["name"])
            route_match = None

            if query_route:
                if candidate_route and candidate_route != query_route:
                    continue
                if candidate_route:
                    route_match = True
                    score += 0.08
                else:
                    score -= 0.025

            query_release = bool(
                {"extended", "prolonged", "release", "modified"}
                & set(query_words)
            )
            candidate_release = bool(
                {"extended", "prolonged", "release", "modified"}
                & set(candidate_words)
            )

            if query_release and candidate_release:
                score += 0.025
            elif query_release:
                score -= 0.05

            special = sorted(set(candidate_words) & SPECIAL_FORMS)
            combination = (
                len(ingredients) > 1
                or "/" in row["name"]
                or "+" in row["name"]
                or " plus " in row["name"].lower()
            )

            score = round(max(0.0, min(0.99, score)), 3)

            result = {
                "record_id": row["record_id"],
                "name": row["name"],
                "record_type": row["record_type"],
                "ranking_score": score,
                "combination_product": combination,
                "special_form": special,
                "matched_forms": sorted(candidate_forms),
                "specific_forms": sorted(candidate_specific_forms),
                "route": candidate_route,
                "route_match": route_match,
                "strength_match": strength_match,
                "form_match": form_match,
                "matched_strengths": sorted(
                    get_strengths(candidate_strength_text)
                ),
                "ingredients": ingredients,
            }

            key = row["record_id"]
            if (
                key not in best
                or score > best[key]["ranking_score"]
            ):
                best[key] = result

        ranked = sorted(
            best.values(),
            key=lambda item: item["ranking_score"],
            reverse=True,
        )

        # Keep AMP and VMP records separate. Grouping them would hide valid
        # dm+d records and make the result count smaller than the database
        # actually returned.
        ordered = sorted(
            ranked,
            key=lambda item: item["ranking_score"],
            reverse=True,
        )
        # limit=None returns every FTS-retrieved and ranked NHS dm+d record.
        # A numeric limit preserves the original lightweight API behaviour.
        return ordered if limit is None else ordered[:limit]

    finally:
        connection.close()


if __name__ == "__main__":
    query = input("Enter medicine name: ")
    matches = search_medicine(query)

    if not matches:
        print("No matching NHS medicine records found.")

    for index, item in enumerate(matches, 1):
        print(
            f"{index}. {item['name']} | NHS ID: {item['record_id']} "
            f"| ranking: {item['ranking_score']}"
        )
        print(
            f"   Specific form: {item['specific_forms']} "
            f"| route: {item['route'] or 'not stated'}"
        )
        for ingredient in item["ingredients"]:
            print(
                f"   - {ingredient['ingredient_name']}: "
                f"{ingredient['strength'] or 'strength unavailable'}"
            )
