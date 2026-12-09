"""Typo-tolerant item search (pure Python, no external dependencies).

Matches misspelled queries against item text, e.g. "botel", "bottttle" and
"bottel" all match "bottle". Techniques used:

* Normalization: lowercase, strip punctuation, collapse repeated letters
  ("bottttle" -> "botle", "bottle" -> "botle").
* Optimal String Alignment distance (Levenshtein + adjacent transpositions),
  with an allowed edit budget that grows with word length.
* Prefix matching so partial words work while typing ("calcu" -> "calculator").
* A small synonym table for common campus items ("mobile" -> "phone").
"""

import re

_WORD_RE = re.compile(r"[a-z0-9]+")
_REPEAT_RE = re.compile(r"(.)\1+")

STOPWORDS = {
    'a', 'an', 'the', 'and', 'or', 'of', 'in', 'on', 'at', 'to', 'for', 'with',
    'my', 'i', 'is', 'it', 'lost', 'found', 'near', 'from', 'some', 'its',
}

# Each group is a set of interchangeable words.
_SYNONYM_GROUPS = [
    {'phone', 'mobile', 'cellphone', 'smartphone', 'iphone', 'android'},
    {'bottle', 'flask', 'sipper', 'tumbler'},
    {'charger', 'adapter', 'adaptor', 'cable'},
    {'earphones', 'earphone', 'earbuds', 'earbud', 'headphones', 'headphone', 'airpods', 'headset'},
    {'bag', 'backpack', 'rucksack', 'satchel', 'handbag'},
    {'wallet', 'purse', 'pouch'},
    {'id', 'idcard', 'identity', 'card'},
    {'laptop', 'notebook', 'macbook'},
    {'specs', 'spectacles', 'glasses', 'eyeglasses', 'sunglasses'},
    {'watch', 'smartwatch', 'wristwatch'},
    {'umbrella', 'brolly'},
    {'calculator', 'calc'},
    {'pen', 'pencil', 'stylus'},
    {'key', 'keys', 'keychain', 'keyring'},
    {'jacket', 'hoodie', 'sweater', 'sweatshirt', 'coat'},
    {'book', 'textbook', 'notes', 'register', 'diary'},
    {'pendrive', 'flashdrive', 'usb', 'thumbdrive'},
]
SYNONYMS = {}
for _group in _SYNONYM_GROUPS:
    for _word in _group:
        SYNONYMS.setdefault(_word, set()).update(_group - {_word})


def normalize(word):
    """Lowercase and collapse runs of the same letter ("bottttle" -> "botle")."""
    return _REPEAT_RE.sub(r"\1", word.lower())


def tokenize(text):
    """Split text into lowercase alphanumeric words, dropping stopwords."""
    return [w for w in _WORD_RE.findall((text or '').lower()) if w not in STOPWORDS]


def osa_distance(a, b, max_dist=None):
    """Optimal String Alignment distance. Returns max_dist + 1 early if exceeded."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if max_dist is not None and abs(la - lb) > max_dist:
        return max_dist + 1
    if not la or not lb:
        return max(la, lb)

    prev2 = None
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        row_min = cur[0]
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if (i > 1 and j > 1 and a[i - 1] == b[j - 2]
                    and a[i - 2] == b[j - 1]):
                cur[j] = min(cur[j], prev2[j - 2] + 1)
            row_min = min(row_min, cur[j])
        if max_dist is not None and row_min > max_dist:
            return max_dist + 1
        prev2, prev = prev, cur
    return prev[lb]


def _allowed_edits(length):
    if length <= 3:
        return 0
    if length <= 5:
        return 1
    if length <= 8:
        return 2
    return 3


def word_similarity(query_word, target_word):
    """Score in [0, 1] for how well a query word matches a word from an item."""
    if query_word == target_word:
        return 1.0

    q_norm, t_norm = normalize(query_word), normalize(target_word)
    if q_norm == t_norm:
        return 0.95

    if target_word in SYNONYMS.get(query_word, ()):
        return 0.85

    # Prefix match while typing ("bott" -> "bottle"); require 3+ characters.
    if len(q_norm) >= 3 and t_norm.startswith(q_norm):
        return 0.8 * (0.6 + 0.4 * len(q_norm) / len(t_norm))

    budget = _allowed_edits(min(len(q_norm), len(t_norm)))
    if budget == 0:
        return 0.0
    dist = min(
        osa_distance(q_norm, t_norm, budget),
        osa_distance(query_word, target_word, budget),
    )
    if dist > budget:
        return 0.0
    return 0.9 - 0.5 * (dist / (budget + 1))


def _best_match(query_word, words):
    best_score, best_word = 0.0, None
    for word in words:
        score = word_similarity(query_word, word)
        if score > best_score:
            best_score, best_word = score, word
            if score == 1.0:
                break
    return best_score, best_word


# Relative importance of each item field.
FIELD_WEIGHTS = {
    'title': 1.0,
    'category': 0.7,
    'description': 0.55,
    'location': 0.45,
}


def score_item(query_words, item):
    """Return (score, matched_words) for one item row (dict-like)."""
    fields = {}
    for field in FIELD_WEIGHTS:
        try:
            value = item[field]
        except (KeyError, IndexError):
            value = None
        fields[field] = set(tokenize(value))

    total, matched = 0.0, 0
    for q in query_words:
        best = 0.0
        for field, words in fields.items():
            if not words:
                continue
            s, _ = _best_match(q, words)
            best = max(best, s * FIELD_WEIGHTS[field])
        if best >= 0.3:
            matched += 1
        total += best

    if not query_words:
        return 0.0, 0
    return total / len(query_words), matched


def fuzzy_filter(items, query, min_score=0.3):
    """Rank items by fuzzy relevance to query, dropping weak matches.

    An item is kept if at least half of the meaningful query words match
    something in it. Results are sorted best first.
    """
    query_words = tokenize(query)
    if not query_words:
        return list(items)

    needed = max(1, (len(query_words) + 1) // 2)
    ranked = []
    for item in items:
        score, matched = score_item(query_words, item)
        if matched >= needed and score >= min_score:
            ranked.append((score, item))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in ranked]


def suggest_correction(query, items):
    """Return a "did you mean" string built from words in the items, or None."""
    query_words = tokenize(query)
    if not query_words:
        return None

    vocabulary = set()
    for item in items:
        for field in ('title', 'category'):
            try:
                vocabulary.update(tokenize(item[field]))
            except (KeyError, IndexError):
                continue
    if not vocabulary:
        return None

    corrected, changed = [], False
    for q in query_words:
        if q in vocabulary:
            corrected.append(q)
            continue
        score, word = _best_match(q, vocabulary)
        # Skip prefix matches: the user is probably still typing that word.
        is_prefix = (word is not None and len(normalize(q)) < len(normalize(word))
                     and normalize(word).startswith(normalize(q)))
        if word and score >= 0.4 and not is_prefix:
            corrected.append(word)
            changed = True
        else:
            corrected.append(q)
    return ' '.join(corrected) if changed else None
