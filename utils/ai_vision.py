import base64
import json
import os
import re
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

from utils.constants import CATEGORIES

_ENV_PATH = Path(__file__).resolve().parent.parent / '.env'


def _get_gemini_api_key():
    """Return GEMINI_API_KEY from the project .env file, falling back to the environment."""
    if _ENV_PATH.is_file():
        for raw_line in _ENV_PATH.read_text(encoding='utf-8').splitlines():
            line = raw_line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k, v = line.split('=', 1)
            if k.strip() == 'GEMINI_API_KEY':
                val = v.strip().strip('"').strip("'")
                if val:
                    return val

    return os.environ.get('GEMINI_API_KEY', '').strip()

# Same options as the report form's Category dropdown.
VALID_CATEGORIES = CATEGORIES


def _extract_exif_date(image_bytes):
    """Best-effort extraction of YYYY:MM:DD date from raw JPEG EXIF bytes."""
    match = re.search(rb'(20\d{2}):(\d{2}):(\d{2}) \d{2}:\d{2}:\d{2}', image_bytes[:65536])
    if match:
        y, m, d = (g.decode('ascii') for g in match.groups())
        if '01' <= m <= '12' and '01' <= d <= '31':
            return f"{y}-{m}-{d}"
    return date.today().isoformat()


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _pick_item(value):
    """Reduce whatever JSON the model returned to a single item dict.

    Images with several (or duplicate) objects often make the model return a list of items,
    or an object wrapping one (e.g. {"items": [...]}). Use the first usable item in those cases.
    """
    if isinstance(value, dict):
        if any(k in value for k in ('title', 'category', 'description')):
            return value
        for nested in value.values():
            if isinstance(nested, (list, dict)):
                item = _pick_item(nested)
                if item:
                    return item
        return None
    if isinstance(value, list):
        for entry in value:
            item = _pick_item(entry)
            if item:
                return item
    return None


def _parse_gemini_response(body):
    """Extract one item dict from a generateContent response, tolerating lists and code fences."""
    candidates = body.get('candidates') or []
    if not candidates:
        reason = (body.get('promptFeedback') or {}).get('blockReason')
        raise RuntimeError(f'Gemini could not analyze this image ({reason}).' if reason
                           else 'Gemini returned no result for this image. Please try again.')

    parts = (candidates[0].get('content') or {}).get('parts') or []
    # Skip "thought" parts some models emit and join the remaining text.
    text = ''.join(p.get('text', '') for p in parts if isinstance(p, dict) and not p.get('thought')).strip()
    if not text:
        reason = candidates[0].get('finishReason', 'unknown')
        raise RuntimeError(f'Gemini returned an empty answer (reason: {reason}). Please try again.')

    text = _FENCE_RE.sub('', text).strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        # Fall back to the first JSON object/array embedded in the text.
        match = re.search(r'[\[{].*[\]}]', text, re.DOTALL)
        if not match:
            raise RuntimeError('Unexpected response format from Gemini API.')
        try:
            value = json.loads(match.group(0))
        except json.JSONDecodeError:
            raise RuntimeError('Unexpected response format from Gemini API.')

    item = _pick_item(value)
    if item is None:
        raise RuntimeError('Gemini could not identify an item in this image. Please fill the fields manually.')
    return item


def analyze_item_image(image_bytes, mime_type='image/jpeg'):
    """Analyze an uploaded item image using Gemini Vision API (ignores filename)."""
    api_key = _get_gemini_api_key()
    if not api_key:
        raise ValueError('GEMINI_API_KEY is not set. Please add it to your .env file.')

    default_date = _extract_exif_date(image_bytes)
    prompt = (
        "Analyze ONLY the visual contents of this image to identify the lost item for a college lost-and-found form. "
        "If the image shows several objects, or several copies of the same object, describe the single most "
        "prominent item (or the group as one item, e.g. \"Pair of Steel Bottles\"). "
        "Always return exactly ONE JSON object, never a list, with keys: "
        '"title" (short item name, 2-5 words), '
        f'"category" (must be exactly one of: {", ".join(VALID_CATEGORIES)}), '
        f'"incident_date" (YYYY-MM-DD if a date is visible in the image, otherwise {default_date}), '
        '"description" (1-2 concise sentences describing color, brand, material, and distinguishing visual features; '
        'mention how many there are if more than one).'
    )

    payload = {
        'contents': [
            {
                'parts': [
                    {'text': prompt},
                    {
                        'inline_data': {
                            'mime_type': mime_type or 'image/jpeg',
                            'data': base64.b64encode(image_bytes).decode('ascii'),
                        }
                    },
                ]
            }
        ],
        'generationConfig': {
            'responseMimeType': 'application/json',
        },
    }

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={api_key}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json'},
        method='POST',
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        err_msg = f'Gemini API error (HTTP {e.code}).'
        try:
            err_body = json.loads(e.read().decode('utf-8'))
            detail = err_body.get('error', {}).get('message')
            if detail:
                err_msg = f'Gemini API error: {detail}'
        except Exception:
            pass
        raise RuntimeError(err_msg)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RuntimeError(f'Could not reach Gemini API: {e}')
    except json.JSONDecodeError:
        raise RuntimeError('Unexpected response format from Gemini API.')

    parsed = _parse_gemini_response(body)

    category = str(parsed.get('category') or 'Other').strip()
    if category not in VALID_CATEGORIES:
        category = 'Other'

    inc_date = parsed.get('incident_date', default_date)
    if not re.match(r'^\d{4}-\d{2}-\d{2}$', str(inc_date)):
        inc_date = default_date

    return {
        'title': str(parsed.get('title') or '').strip() or 'Lost Item',
        'category': category,
        'incident_date': inc_date,
        'description': str(parsed.get('description') or '').strip(),
        'source': 'gemini',
    }


