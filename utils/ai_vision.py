import base64
import json
import os
import re
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

_ENV_PATH = Path(__file__).resolve().parent.parent / '.env'


def _get_gemini_api_key():
    """Return GEMINI_API_KEY from the environment or the project .env file."""
    key = os.environ.get('GEMINI_API_KEY', '').strip()
    if key:
        return key

    if _ENV_PATH.is_file():
        for raw_line in _ENV_PATH.read_text(encoding='utf-8').splitlines():
            line = raw_line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k, v = line.split('=', 1)
            if k.strip() == 'GEMINI_API_KEY':
                return v.strip().strip('"').strip("'")
    return ''

VALID_CATEGORIES = [
    'Electronics',
    'ID & Cards',
    'Books & Notes',
    'Accessories',
    'Bags & Wallets',
    'Keys',
    'Other',
    'Stationery',
    'Clothing',
    'Jewelry',
]


def _extract_exif_date(image_bytes):
    """Best-effort extraction of YYYY:MM:DD date from raw JPEG EXIF bytes."""
    match = re.search(rb'(20\d{2}):(\d{2}):(\d{2}) \d{2}:\d{2}:\d{2}', image_bytes[:65536])
    if match:
        y, m, d = (g.decode('ascii') for g in match.groups())
        if '01' <= m <= '12' and '01' <= d <= '31':
            return f"{y}-{m}-{d}"
    return date.today().isoformat()


def analyze_item_image(image_bytes, mime_type='image/jpeg'):
    """Analyze an uploaded item image using Gemini Vision API (ignores filename)."""
    api_key = _get_gemini_api_key()
    if not api_key:
        raise ValueError('GEMINI_API_KEY is not set. Please add it to your .env file.')

    default_date = _extract_exif_date(image_bytes)
    prompt = (
        "Analyze ONLY the visual contents of this image to identify the lost item for a college lost-and-found form. "
        "Return ONLY valid JSON with keys: "
        '"title" (short item name, 2-5 words), '
        f'"category" (must be exactly one of: {", ".join(VALID_CATEGORIES)}), '
        f'"incident_date" (YYYY-MM-DD if a date is visible in the image, otherwise {default_date}), '
        '"description" (1-2 concise sentences describing color, brand, material, and distinguishing visual features).'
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
        with urllib.request.urlopen(req, timeout=20) as resp:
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
    except (urllib.error.URLError, TimeoutError) as e:
        raise RuntimeError(f'Could not reach Gemini API: {e}')

    try:
        text = body['candidates'][0]['content']['parts'][0]['text']
        parsed = json.loads(text)
    except (KeyError, IndexError, json.JSONDecodeError):
        raise RuntimeError('Unexpected response format from Gemini API.')

    category = parsed.get('category', 'Other')
    if category not in VALID_CATEGORIES:
        category = 'Other'

    inc_date = parsed.get('incident_date', default_date)
    if not re.match(r'^\d{4}-\d{2}-\d{2}$', str(inc_date)):
        inc_date = default_date

    return {
        'title': str(parsed.get('title', '')).strip() or 'Lost Item',
        'category': category,
        'incident_date': inc_date,
        'description': str(parsed.get('description', '')).strip(),
        'source': 'gemini',
    }

#hello world test text (remove aftr use)
