"""Facts shown on every job card without opening it: duration, stipend (and stipend per month as a number for the
filters), and how you apply. Read straight from the listing text, no AI needed."""
import re

_NUM = r"(\d{1,2}(?:\.\d)?)"
_RANGE = _NUM + r"(?:\s*(?:-|–|to)\s*" + _NUM + r")?"
_UNIT = r"(months?|mos?\b|mnths?|weeks?|wks?)"
DURATION = [
    # "Duration: 3 Months", "Internship duration - 6 months", "Tenure: 2-3 months"
    re.compile(r"(?:duration|tenure|internship period|period of internship|length)\s*(?:of\s+(?:the\s+)?internship)?\s*(?:is|will be)?"
               r"\s*[:\-–]?\s*" + _RANGE + r"\s*" + _UNIT, re.I),
    # "a 6-month internship", "3 months paid internship", "6 month remote intern"
    re.compile(_RANGE + r"[\s-]*" + _UNIT + r"[\s-]+(?:long\s+|full[- ]time\s+|part[- ]time\s+|paid\s+|unpaid\s+|remote\s+|"
               r"on-?site\s+|summer\s+|winter\s+|virtual\s+){0,3}(?:internship|intern\b|interns\b|program|contract|training)", re.I),
    # "internship for 3 months", "internship of 6 months"
    re.compile(r"internship\s+(?:is\s+)?(?:for|of)\s+(?:a\s+period\s+of\s+)?" + _RANGE + r"\s*" + _UNIT, re.I),
]


def duration(text):
    """'3 months', '2-6 months', '8 weeks', or '' when the listing doesn't say."""
    t = text or ""
    for rx in DURATION:
        m = rx.search(t)
        if not m:
            continue
        a, b, unit = m.group(1), m.group(2), m.group(3).lower()
        unit = "weeks" if unit.startswith("w") else "months"
        try:
            if float(a) <= 0 or float(a) > (52 if unit == "weeks" else 24):
                continue
        except ValueError:
            continue
        if b and b != a:
            return f"{a}-{b} {unit}"
        return f"{a} {unit[:-1] if a == '1' else unit}"
    return ""


def months(label):
    """'3 months' -> 3, '8 weeks' -> 2, '2-6 months' -> 6 (the longest), '' -> None."""
    m = re.match(r"([\d.]+)(?:-([\d.]+))?\s*(week|month)", label or "")
    if not m:
        return None
    v = float(m.group(2) or m.group(1))
    return round(v / 4.3, 1) if m.group(3) == "week" else v


# ---------------------------------------------------------------- stipend
_UNPAID = re.compile(r"\bunpaid\b|\bno\s+stipend\b|\bwithout\s+(?:any\s+)?stipend\b|\bstipend\s*[:\-]?\s*(?:nil|none|0|not\s+provided)\b"
                     r"|\bnon[- ]paid\b|\bvolunteer(?:ing)?\s+(?:role|position|opportunity|basis)\b", re.I)
_LINE = re.compile(r"\b(?:stipend(?:/salary)?|salary|compensation|ctc|pay)\b\s*(?:\(.*?\))?\s*[:\-–]?\s*([^\n]{2,70})", re.I)
# "rs"/"inr" only as a word (not the end of "publishers,"), and an amount starts with a digit (not a lone comma)
_MONEY = re.compile(r"(?:₹|\brs\.?|\binr)\s*(\d[\d,]*(?:\.\d+)?)\s*(k|lpa|lakh|l\b)?(?:\s*(?:-|–|to)\s*(?:₹|\brs\.?|\binr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|lpa|lakh|l\b)?)?"
                    r"\s*(?:/|per|a|p\.?)?\s*(month|mon|mo|annum|year|yr|week|day|hour)?", re.I)
_LPA = re.compile(r"([\d.]+)\s*(?:-|–|to)?\s*([\d.]+)?\s*(?:lpa|lakhs?\s*(?:per annum|p\.?a\.?|/\s*year)?)", re.I)


def _rupees(v, mult):
    x = float(v.replace(",", ""))
    m = (mult or "").lower()
    if m == "k":
        x *= 1000
    elif m in ("lpa", "lakh", "l"):
        x *= 100000
    return x


def stipend(pay, text=""):
    """(label, rupees per month or None, unpaid?) from the AI 'pay' field and the listing text."""
    t = f"{pay or ''}\n{text or ''}"
    if _UNPAID.search(t[:6000]):
        return "Unpaid", 0, True
    label = (pay or "").strip()
    if not label or re.search(r"not (listed|mentioned|stated)|unknown|^-$|^n/?a$", label, re.I):
        m = _LINE.search(text or "")
        label = m.group(1).strip(" .;") if m and re.search(r"\d|unpaid|performance", m.group(1), re.I) else ""
        if label and re.search(r"not (listed|disclosed)", label, re.I):
            label = ""
    if not label:
        m = _MONEY.search(text or "")
        if m and re.search(r"stipend|salary|month|lpa|ctc|pay", (text or "")[max(0, m.start() - 60):m.end() + 20], re.I):
            label = m.group(0).strip()
    if not label:
        return "", None, False
    label = re.sub(r"\s+(?:for|during|with)\s.*$", "", re.sub(r"\s+", " ", label)).replace("₹ ", "₹")[:60]
    per_month = None
    m = _MONEY.search(label)
    k = re.search(r"(\d+(?:\.\d+)?)\s*k\b", label, re.I)
    lpa = _LPA.search(label)
    if not m and k:
        per_month = int(float(k.group(1)) * 1000 / (12 if re.search(r"year|annum|p\.?a\b", label, re.I) else 1))
    elif not m and lpa:
        per_month = int(float(lpa.group(1)) * 100000 / 12)
    elif not m:
        m = re.search(r"(\d[\d,]{3,})\s*(?:-|–|to)?\s*(\d[\d,]{3,})?\s*(?:/|per)?\s*(month|year|annum)?", label, re.I)
    if m and m.re is _MONEY:
        low = _rupees(m.group(1), m.group(2))
        unit = (m.group(5) or "").lower()
        if unit in ("annum", "year", "yr") or (m.group(2) or "").lower() in ("lpa", "lakh", "l"):
            low /= 12
        elif unit == "week":
            low *= 4.3
        elif unit == "day":
            low *= 22
        elif unit == "hour":
            low *= 160
        per_month = int(low)
    elif m:
        low = float(m.group(1).replace(",", ""))
        per_month = int(low / 12 if (m.group(3) or "").lower() in ("year", "annum") or low > 200000 else low)
    return label, per_month, False


# ---------------------------------------------------------------- how you apply
def apply_how(job):
    """'email' (an HR / hiring email is known), 'form' (a Google Form or similar link in the post), else 'site'."""
    if job.get("contact_email"):
        return "email"
    if re.search(r"forms\.gle/|docs\.google\.com/forms|forms\.office\.com|tally\.so/|typeform\.com/|jotform",
                 f"{job.get('url') or ''} {(job.get('description') or '')[:6000]}", re.I):
        return "form"
    return "site"
