"""Clippy: the staff-facing assistant, used here for two jobs.

1. Review a part match and give the employee a short note plus a small,
   bounded confidence adjustment (never more than +/-0.10).
2. Draft a supplier order email in the supplier's language, with an
   English copy for the employee.

Clippy never sends anything. Every output is a draft an employee approves.
If no ANTHROPIC_API_KEY is set, or the API call fails, built-in templates
are used so the demo never breaks.
"""

from __future__ import annotations

import json
import logging

from . import config, net

log = logging.getLogger(__name__)

MAX_ADJUSTMENT = 0.10

LANGUAGES = {"en": "English", "it": "Italian", "de": "German", "fr": "French", "es": "Spanish"}

_client = None


def available() -> bool:
    return bool(config.ANTHROPIC_API_KEY) and net.online()


def _get_client():
    global _client
    if _client is None:
        import anthropic

        _client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, timeout=20.0, max_retries=1)
    return _client


def _ask_json(system: str, prompt: str, schema: dict) -> dict | None:
    """One structured-output call. Returns None on any failure so callers fall back."""
    if not available():
        return None
    import anthropic

    try:
        response = _get_client().beta.messages.create(
            model=config.CLIPPY_MODEL,
            max_tokens=2000,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.APIConnectionError as exc:
        net.report(exc)
        log.warning("Clippy unreachable, using template: %s", exc)
        return None
    except anthropic.APIStatusError as exc:
        log.warning("Clippy API error %s, using template", exc.status_code)
        return None

    if response.stop_reason != "end_turn":
        log.warning("Clippy stopped with %s, using template", response.stop_reason)
        return None
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        log.warning("Clippy returned invalid JSON, using template")
        return None


# ---------------------------------------------------------------- match review

_REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "note": {"type": "string"},
        "adjustment": {"type": "number"},
        "extra_checks": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["note", "adjustment", "extra_checks"],
    "additionalProperties": False,
}


def review_match(match: dict, target: dict) -> dict:
    """Return {note, adjustment, extra_checks, source}."""
    prompt = (
        "A dealership technician wants to reuse a salvaged part from a trade-in.\n"
        f"Target vehicle: {json.dumps(target)}\n"
        f"Candidate match: {json.dumps({k: match[k] for k in ('part_name', 'condition', 'donor', 'match_type', 'confidence', 'reasons', 'checklist', 'notes')})}\n\n"
        "Write a two-sentence note for the employee about the main fit risk. "
        f"Give a confidence adjustment between -{MAX_ADJUSTMENT} and {MAX_ADJUSTMENT} (0 if the rules already cover it). "
        "List up to two extra verification checks that are not already in the checklist, or none."
    )
    result = _ask_json(
        "You are Clippy, an assistant for dealership parts staff. Be concrete and brief. "
        "You never approve parts; an employee does.",
        prompt, _REVIEW_SCHEMA,
    )
    if result is None:
        return {
            "note": _template_note(match),
            "adjustment": 0.0,
            "extra_checks": [],
            "source": "template",
        }
    adj = max(-MAX_ADJUSTMENT, min(MAX_ADJUSTMENT, float(result["adjustment"])))
    return {"note": result["note"].strip(), "adjustment": round(adj, 2),
            "extra_checks": [c for c in result["extra_checks"][:2] if c.strip()], "source": "claude"}


def _template_note(match: dict) -> str:
    d = match["donor"]
    risk = match["reasons"][-1] if len(match["reasons"]) > 1 else "No extra risk flags from the rules."
    return (f"{match['part_name']} from a {d['year']} {d['make']} {d['model']} "
            f"({match['match_type']} fit, {int(match['confidence'] * 100)}% confidence). Main flag: {risk}")


# ---------------------------------------------------------------- supplier orders

_ORDER_SCHEMA = {
    "type": "object",
    "properties": {
        "subject": {"type": "string"},
        "body": {"type": "string"},
        "subject_english": {"type": "string"},
        "body_english": {"type": "string"},
    },
    "required": ["subject", "body", "subject_english", "body_english"],
    "additionalProperties": False,
}

_TEMPLATES = {
    "en": ("Parts order request: {part}",
           "Hello {supplier},\n\nWe would like to order the following part:\n\n"
           "Part: {part}\nVehicle: {vehicle}\nVIN: {vin}\nQuantity: {qty}\n\n"
           "Please confirm price, availability and shipping time to Canada.\n\nThank you,\n{dealer}"),
    "it": ("Richiesta d'ordine ricambi: {part}",
           "Buongiorno {supplier},\n\nVorremmo ordinare il seguente ricambio:\n\n"
           "Ricambio: {part}\nVeicolo: {vehicle}\nVIN: {vin}\nQuantità: {qty}\n\n"
           "Vi chiediamo di confermare prezzo, disponibilità e tempi di spedizione verso il Canada.\n\nCordiali saluti,\n{dealer}"),
    "de": ("Bestellanfrage Ersatzteil: {part}",
           "Guten Tag {supplier},\n\nwir möchten folgendes Teil bestellen:\n\n"
           "Teil: {part}\nFahrzeug: {vehicle}\nFIN: {vin}\nMenge: {qty}\n\n"
           "Bitte bestätigen Sie Preis, Verfügbarkeit und Lieferzeit nach Kanada.\n\nMit freundlichen Grüßen\n{dealer}"),
    "fr": ("Demande de commande de pièce : {part}",
           "Bonjour {supplier},\n\nNous souhaitons commander la pièce suivante :\n\n"
           "Pièce : {part}\nVéhicule : {vehicle}\nNIV : {vin}\nQuantité : {qty}\n\n"
           "Merci de confirmer le prix, la disponibilité et le délai de livraison vers le Canada.\n\nCordialement,\n{dealer}"),
    "es": ("Solicitud de pedido de repuesto: {part}",
           "Hola {supplier}:\n\nQueremos pedir el siguiente repuesto:\n\n"
           "Repuesto: {part}\nVehículo: {vehicle}\nVIN: {vin}\nCantidad: {qty}\n\n"
           "Por favor confirmen precio, disponibilidad y plazo de envío a Canadá.\n\nSaludos cordiales,\n{dealer}"),
}


def draft_supplier_order(*, part: str, vehicle: str, vin: str | None, qty: int,
                         supplier: dict, dealer: str, notes: str | None = None) -> dict:
    """Return {subject, body, subject_english, body_english, drafted_by}."""
    lang = supplier["language"] if supplier["language"] in LANGUAGES else "en"
    fields = {"part": part, "vehicle": vehicle, "vin": vin or "n/a", "qty": qty,
              "supplier": supplier["name"], "dealer": dealer}

    prompt = (
        f"Draft a short, polite parts order email from {dealer} (a car dealership in BC, Canada) "
        f"to the supplier {supplier['name']} in {supplier['country']}.\n"
        f"Write it in {LANGUAGES[lang]}, then give an English translation for our staff.\n"
        f"Part: {part}\nVehicle: {vehicle}\nVIN: {fields['vin']}\nQuantity: {qty}\n"
        f"Extra notes from the employee: {notes or 'none'}\n"
        "Ask them to confirm price, availability and shipping time to Canada. "
        "Do not invent prices, part numbers or dates. Plain text, no markdown."
    )
    result = _ask_json(
        "You are Clippy, drafting supplier emails for dealership staff. An employee reviews and sends every draft.",
        prompt, _ORDER_SCHEMA,
    )
    if result is not None:
        return {**result, "drafted_by": "claude"}

    subj, body = _TEMPLATES[lang]
    en_subj, en_body = _TEMPLATES["en"]
    if notes:
        body += f"\n\n{notes}"
        en_body += f"\n\n{notes}"
    return {
        "subject": subj.format(**fields), "body": body.format(**fields),
        "subject_english": en_subj.format(**fields), "body_english": en_body.format(**fields),
        "drafted_by": "template",
    }
