"""Privacy-first helpers for Nagar Ninjas.

Provides:
- Non-identifying public handle generation (never derived from email/name/UID)
- Server-side PII screening (phone numbers, email addresses, ID numbers)
- Content safety screening (threats, personal accusations/doxxing)
- Zero-dependency binary metadata stripping for JPEG (EXIF/GPS/COM/XMP) and PNG (eXIf/tEXt/iTXt/zTXt/tIME)
"""

from __future__ import annotations

import re
import secrets
import struct

# PII detection patterns
EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
# Indian mobile / international phone numbers (10-13 digits with optional separators / +91)
PHONE_PATTERN = re.compile(
    r"(?<!\d)(?:\+?\d{1,3}[\s\-]?)?(?:\(?\d{3,5}\)?[\s\-]?)?\d{3,5}[\s\-]?\d{4,5}(?!\d)"
)
AADHAAR_LIKE_PATTERN = re.compile(r"\b\d{4}[\s\-]?\d{4}[\s\-]?\d{4}\b")
PAN_LIKE_PATTERN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")

# Safety & accusation patterns (used to flag for human review — never silently censor legitimate civic reports)
THREAT_KEYWORDS = (
    "kill",
    "murder",
    "shoot",
    "stab",
    "bomb",
    "attack",
    "burn down",
    "beat him",
    "beat her",
    "beat them",
    "hurt him",
    "hurt her",
    "i will find you",
    "watch your back",
    "death threat",
)

PERSONAL_ACCUSATION_PATTERNS = (
    re.compile(r"\b(?:corrupt|thief|fraud|scammer|criminal|bribe[- ]taker)\b.{0,28}\b(?:mr|mrs|ms|shri|smt|dr)\.?(\s+[A-Z][a-z]+)", re.IGNORECASE),
    re.compile(r"\b(?:lives at|home address is|house number|flat number|his house|her house)\b", re.IGNORECASE),
    re.compile(r"\b(?:name and shame|expose him|expose her|share his number|share her number)\b", re.IGNORECASE),
)

PUBLIC_VERIFICATION_STATUSES = (
    "Reported Allegation",
    "Under Verification",
    "Verified Civic Issue",
    "Disputed / Needs Correction",
    "Rejected",
)


def generate_public_handle(prefix: str = "ninja") -> str:
    """Generate a random, non-identifying public handle (e.g., 'ninja_4f91a2c8')."""
    return f"{prefix}_{secrets.token_hex(4)}"


def screen_text_for_pii_and_risk(text: str) -> dict:
    """Scan text for personal identifying information and moderation risk signals.

    Never returns the matched raw PII value in logs or responses (only category & count).
    """
    sample = text or ""
    pii_warnings: list[dict] = []
    risk_flags: list[str] = []

    emails = EMAIL_PATTERN.findall(sample)
    if emails:
        pii_warnings.append({
            "type": "email_address",
            "count": len(emails),
            "message": "Your complaint appears to contain an email address. Remove personal emails to protect privacy.",
        })
        risk_flags.append("email_address")

    # Filter out short/benign numbers (like years) when checking phone numbers
    phone_hits = 0
    for m in PHONE_PATTERN.finditer(sample):
        digits = re.sub(r"\D", "", m.group(0))
        if 10 <= len(digits) <= 13:
            phone_hits += 1
    if phone_hits:
        pii_warnings.append({
            "type": "phone_number",
            "count": phone_hits,
            "message": "Your complaint appears to contain a phone number. Remove phone numbers before posting publicly.",
        })
        risk_flags.append("phone_number")

    aadhaar_hits = [
        m.group(0) for m in AADHAAR_LIKE_PATTERN.finditer(sample)
        if len(re.sub(r"\D", "", m.group(0))) == 12
    ]
    if aadhaar_hits:
        pii_warnings.append({
            "type": "id_number",
            "count": len(aadhaar_hits),
            "message": "Your complaint appears to contain a 12-digit ID number. Never post Aadhaar or government ID numbers.",
        })
        risk_flags.append("id_number")

    if PAN_LIKE_PATTERN.search(sample):
        pii_warnings.append({
            "type": "pan_number",
            "count": 1,
            "message": "Your complaint appears to contain a PAN-like identifier. Remove personal ID numbers before posting.",
        })
        risk_flags.append("pan_number")

    lowered = sample.lower()
    if any(kw in lowered for kw in THREAT_KEYWORDS):
        risk_flags.append("threat_language")

    if any(p.search(sample) for p in PERSONAL_ACCUSATION_PATTERNS):
        risk_flags.append("personal_accusation")
        pii_warnings.append({
            "type": "personal_accusation",
            "count": 1,
            "message": "Please avoid posting home addresses, personal contact details, or unverified accusations against named individuals. Describe the civic issue and locality instead.",
        })

    return {
        "pii_warnings": pii_warnings,
        "risk_flags": sorted(set(risk_flags)),
        "has_pii": any(f in risk_flags for f in ("email_address", "phone_number", "id_number", "pan_number")),
        "has_risk": any(f in risk_flags for f in ("threat_language", "personal_accusation")),
    }


def _strip_jpeg_metadata(data: bytes) -> bytes:
    """Strip EXIF/GPS/XMP/comment segments (APP1-APP15, COM) from a JPEG byte stream."""
    if not data.startswith(b"\xff\xd8"):
        return data
    out = bytearray(b"\xff\xd8")
    idx = 2
    length = len(data)
    while idx < length:
        if data[idx] != 0xFF:
            out.extend(data[idx:])
            break
        # Skip fill bytes
        while idx < length and data[idx] == 0xFF:
            idx += 1
        if idx >= length:
            break
        marker = data[idx]
        idx += 1
        # Start of Scan (entropy-coded image data follows to EOI)
        if marker == 0xDA:
            out.extend(bytes([0xFF, marker]))
            out.extend(data[idx:])
            break
        # End of Image or standalone markers without length
        if marker == 0xD9 or (0xD0 <= marker <= 0xD7) or marker == 0x01:
            out.extend(bytes([0xFF, marker]))
            if marker == 0xD9:
                break
            continue
        if idx + 2 > length:
            break
        seg_len = struct.unpack(">H", data[idx:idx + 2])[0]
        if seg_len < 2 or idx + seg_len > length:
            out.extend(data[idx - 2:])
            break
        # Drop APP1..APP15 (EXIF/GPS/XMP/IPTC) and COM (comments); keep APP0 (JFIF header) & image segments
        if (0xE1 <= marker <= 0xEF) or marker == 0xFE:
            idx += seg_len
            continue
        out.extend(bytes([0xFF, marker]))
        out.extend(data[idx:idx + seg_len])
        idx += seg_len
    return bytes(out)


def _strip_png_metadata(data: bytes) -> bytes:
    """Strip EXIF and text/time metadata chunks from a PNG byte stream."""
    sig = b"\x89PNG\r\n\x1a\n"
    if not data.startswith(sig):
        return data
    drop_chunks = {b"eXIf", b"tEXt", b"zTXt", b"iTXt", b"tIME"}
    out = bytearray(sig)
    idx = 8
    total = len(data)
    while idx + 8 <= total:
        chunk_len = struct.unpack(">I", data[idx:idx + 4])[0]
        chunk_type = data[idx + 4:idx + 8]
        chunk_end = idx + 12 + chunk_len
        if chunk_end > total:
            break
        if chunk_type not in drop_chunks:
            out.extend(data[idx:chunk_end])
        idx = chunk_end
        if chunk_type == b"IEND":
            break
    return bytes(out)


def strip_image_metadata(data: bytes, ext: str) -> bytes:
    """Best-effort metadata/GPS stripping for uploaded JPEG and PNG images."""
    lower_ext = (ext or "").lower().lstrip(".")
    if lower_ext in {"jpg", "jpeg"}:
        return _strip_jpeg_metadata(data)
    if lower_ext == "png":
        return _strip_png_metadata(data)
    return data
