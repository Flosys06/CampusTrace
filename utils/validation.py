import json
import re
import smtplib
import urllib.error
import urllib.parse
import urllib.request

_EMAIL_REGEX = re.compile(
    r"^[a-z0-9](?:[a-z0-9._%+-]{0,62}[a-z0-9])?@"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
    r"\.[a-z]{2,}$"
)
_PHONE_ALLOWED_CHARS = re.compile(r"^\+?[\d\s\-()]+$")
_SEQUENTIAL_DIGITS = {"0123456789", "1234567890", "9876543210", "0987654321"}


def _lookup_mx_hosts(domain):
    """Return sorted MX hostnames via Google DNS-over-HTTPS, [] if none, or None on network failure."""
    url = f"https://dns.google/resolve?name={urllib.parse.quote(domain)}&type=MX"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None

    if data.get("Status") == 3:  # NXDOMAIN
        return []

    records = []
    for ans in data.get("Answer", []):
        if ans.get("type") == 15:  # MX record
            parts = str(ans.get("data", "")).split()
            if len(parts) == 2 and parts[0].isdigit():
                records.append((int(parts[0]), parts[1].rstrip(".")))

    records.sort(key=lambda item: item[0])
    return [host for _, host in records if host]


def _verify_mailbox_smtp(email, mx_hosts):
    """Check mailbox existence via SMTP RCPT TO; returns True, False, or None if inconclusive."""
    for mx_host in mx_hosts[:2]:
        try:
            with smtplib.SMTP(mx_host, 25, timeout=6) as server:
                server.ehlo("campustrace.local")
                server.mail("verify@campustrace.local")
                code, _ = server.rcpt(email)
                if code in (250, 251):
                    return True
                if code in (550, 551, 553):
                    return False
        except (OSError, smtplib.SMTPException):
            continue
    return None


def validate_email(email, check_existence=True):
    """Validate email format and, when reachable, verify domain MX and mailbox existence."""
    cleaned = (email or "").strip().lower()
    if not cleaned:
        return False, "Email address is required."
    if len(cleaned) > 254 or ".." in cleaned:
        return False, "Please enter a valid email address."
    if not _EMAIL_REGEX.match(cleaned):
        return False, "Please enter a valid email address (e.g., name@gmail.com)."

    if check_existence:
        domain = cleaned.split("@", 1)[1]
        mx_hosts = _lookup_mx_hosts(domain)
        if mx_hosts == []:
            return False, f"Email domain '{domain}' cannot receive emails (no valid MX records)."
        if mx_hosts:
            smtp_ok = _verify_mailbox_smtp(cleaned, mx_hosts)
            if smtp_ok is False:
                return False, "This email account does not exist."

    return True, cleaned


def validate_phone(phone):
    """Validate phone number format and return (is_valid, normalized_or_error)."""
    raw = (phone or "").strip()
    if not raw:
        return False, "Phone number is required."
    if len(raw) > 18:
        return False, "Phone number is too long (maximum 18 characters)."
    if not _PHONE_ALLOWED_CHARS.match(raw):
        return False, "Phone number can only contain digits, spaces, hyphens, parentheses, and an optional leading +."

    has_plus = raw.startswith("+")
    digits = re.sub(r"\D", "", raw)

    if has_plus:
        if not (10 <= len(digits) <= 15):
            return False, "International phone number must have 10 to 15 digits."
        normalized = f"+{digits}"
        local_digits = digits[-10:]
    else:
        if len(digits) == 11 and digits.startswith("0"):
            digits = digits[1:]
        if len(digits) != 10:
            return False, "Please enter a valid 10-digit phone number (or include country code with +)."
        normalized = digits
        local_digits = digits

    if len(set(local_digits)) == 1 or local_digits in _SEQUENTIAL_DIGITS:
        return False, "Please enter a real phone number."

    return True, normalized


_STUDENT_ID_REGEX = re.compile(r"^[A-Z0-9][A-Z0-9/\-]{3,19}$")


def validate_student_id(student_id):
    """Validate a college roll / registration number (e.g. 1RV22CS045, 22BCE1234)."""
    cleaned = re.sub(r"\s+", "", (student_id or "")).upper()
    if not cleaned:
        return False, "Roll / registration number is required."
    if not _STUDENT_ID_REGEX.match(cleaned) or not re.search(r"\d", cleaned):
        return False, "Please enter a valid roll / registration number (4-20 letters and digits)."
    return True, cleaned
