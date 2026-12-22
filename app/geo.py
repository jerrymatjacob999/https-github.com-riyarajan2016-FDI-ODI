"""Geo-tag a deal to an Indian state / union territory (and city when known).

The location is where the Indian side of the deal is: the Indian company's
base ("Bengaluru-based X") or where the money goes ("a plant in Gujarat").
"""

from __future__ import annotations

import re
from typing import Optional

# Canonical names, matching rm_mapping.json.
STATES = [
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa", "Gujarat",
    "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh",
    "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland", "Odisha", "Punjab", "Rajasthan",
    "Sikkim", "Tamil Nadu", "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal",
    "Andaman and Nicobar Islands", "Chandigarh", "Dadra and Nagar Haveli and Daman and Diu",
    "Delhi (NCT)", "Jammu and Kashmir", "Ladakh", "Lakshadweep", "Puducherry",
]

# Other ways a state is written -> canonical name.
STATE_ALIASES = {
    "Orissa": "Odisha", "Uttaranchal": "Uttarakhand", "Pondicherry": "Puducherry",
    "J&K": "Jammu and Kashmir", "Jammu & Kashmir": "Jammu and Kashmir",
    "Andaman & Nicobar": "Andaman and Nicobar Islands", "Andaman": "Andaman and Nicobar Islands",
    "Daman and Diu": "Dadra and Nagar Haveli and Daman and Diu",
    "Dadra and Nagar Haveli": "Dadra and Nagar Haveli and Daman and Diu",
    "Delhi": "Delhi (NCT)", "New Delhi": "Delhi (NCT)", "Delhi-NCR": "Delhi (NCT)",
    "Delhi NCR": "Delhi (NCT)", "NCR": "Delhi (NCT)",
}

# City -> state. Common spellings included.
CITIES = {
    # Andhra Pradesh
    "Visakhapatnam": "Andhra Pradesh", "Vizag": "Andhra Pradesh", "Vijayawada": "Andhra Pradesh",
    "Amaravati": "Andhra Pradesh", "Tirupati": "Andhra Pradesh", "Sri City": "Andhra Pradesh",
    "Guntur": "Andhra Pradesh", "Nellore": "Andhra Pradesh", "Kurnool": "Andhra Pradesh",
    "Anantapur": "Andhra Pradesh", "Kakinada": "Andhra Pradesh",
    # Arunachal / North-East
    "Itanagar": "Arunachal Pradesh", "Guwahati": "Assam", "Dibrugarh": "Assam", "Silchar": "Assam",
    "Imphal": "Manipur", "Shillong": "Meghalaya", "Aizawl": "Mizoram", "Kohima": "Nagaland",
    "Dimapur": "Nagaland", "Gangtok": "Sikkim", "Agartala": "Tripura",
    # Bihar / Jharkhand / Chhattisgarh / Odisha / West Bengal
    "Patna": "Bihar", "Gaya": "Bihar", "Muzaffarpur": "Bihar", "Ranchi": "Jharkhand",
    "Jamshedpur": "Jharkhand", "Dhanbad": "Jharkhand", "Bokaro": "Jharkhand", "Raipur": "Chhattisgarh",
    "Bhilai": "Chhattisgarh", "Bilaspur": "Chhattisgarh", "Bhubaneswar": "Odisha", "Cuttack": "Odisha",
    "Rourkela": "Odisha", "Paradip": "Odisha", "Kolkata": "West Bengal", "Calcutta": "West Bengal",
    "Howrah": "West Bengal", "Siliguri": "West Bengal", "Durgapur": "West Bengal", "Haldia": "West Bengal",
    # Goa
    "Panaji": "Goa", "Panjim": "Goa", "Margao": "Goa", "Vasco da Gama": "Goa",
    # Gujarat / DNHDD
    "Ahmedabad": "Gujarat", "Surat": "Gujarat", "Vadodara": "Gujarat", "Baroda": "Gujarat",
    "Rajkot": "Gujarat", "Gandhinagar": "Gujarat", "GIFT City": "Gujarat", "Dholera": "Gujarat",
    "Sanand": "Gujarat", "Mundra": "Gujarat", "Jamnagar": "Gujarat", "Bharuch": "Gujarat",
    "Dahej": "Gujarat", "Kutch": "Gujarat", "Bhavnagar": "Gujarat", "Hazira": "Gujarat",
    "Silvassa": "Dadra and Nagar Haveli and Daman and Diu", "Daman": "Dadra and Nagar Haveli and Daman and Diu",
    # Haryana / Punjab / Chandigarh / Himachal
    "Gurugram": "Haryana", "Gurgaon": "Haryana", "Faridabad": "Haryana", "Panchkula": "Haryana",
    "Manesar": "Haryana", "Sonipat": "Haryana", "Panipat": "Haryana", "Karnal": "Haryana",
    "Rohtak": "Haryana", "Hisar": "Haryana", "Ludhiana": "Punjab", "Amritsar": "Punjab",
    "Jalandhar": "Punjab", "Mohali": "Punjab", "Patiala": "Punjab", "Shimla": "Himachal Pradesh",
    "Baddi": "Himachal Pradesh", "Solan": "Himachal Pradesh", "Dharamshala": "Himachal Pradesh",
    # Delhi / Uttar Pradesh / Uttarakhand
    "Noida": "Uttar Pradesh", "Greater Noida": "Uttar Pradesh", "Ghaziabad": "Uttar Pradesh",
    "Lucknow": "Uttar Pradesh", "Kanpur": "Uttar Pradesh", "Varanasi": "Uttar Pradesh",
    "Agra": "Uttar Pradesh", "Prayagraj": "Uttar Pradesh", "Allahabad": "Uttar Pradesh",
    "Meerut": "Uttar Pradesh", "Jewar": "Uttar Pradesh", "Aligarh": "Uttar Pradesh",
    "Gorakhpur": "Uttar Pradesh", "Dehradun": "Uttarakhand", "Haridwar": "Uttarakhand",
    "Rudrapur": "Uttarakhand", "Pantnagar": "Uttarakhand",
    # Karnataka
    "Bengaluru": "Karnataka", "Bangalore": "Karnataka", "Mysuru": "Karnataka", "Mysore": "Karnataka",
    "Mangaluru": "Karnataka", "Mangalore": "Karnataka", "Hubballi": "Karnataka", "Hubli": "Karnataka",
    "Belagavi": "Karnataka", "Belgaum": "Karnataka", "Dharwad": "Karnataka", "Tumakuru": "Karnataka",
    # Kerala / Lakshadweep
    "Kochi": "Kerala", "Cochin": "Kerala", "Thiruvananthapuram": "Kerala", "Trivandrum": "Kerala",
    "Kozhikode": "Kerala", "Calicut": "Kerala", "Thrissur": "Kerala", "Kollam": "Kerala",
    "Kavaratti": "Lakshadweep",
    # Madhya Pradesh / Rajasthan
    "Bhopal": "Madhya Pradesh", "Indore": "Madhya Pradesh", "Gwalior": "Madhya Pradesh",
    "Jabalpur": "Madhya Pradesh", "Pithampur": "Madhya Pradesh", "Ujjain": "Madhya Pradesh",
    "Jaipur": "Rajasthan", "Udaipur": "Rajasthan", "Jodhpur": "Rajasthan", "Kota": "Rajasthan",
    "Ajmer": "Rajasthan", "Bikaner": "Rajasthan", "Neemrana": "Rajasthan", "Bhiwadi": "Rajasthan",
    # Maharashtra
    "Mumbai": "Maharashtra", "Bombay": "Maharashtra", "Navi Mumbai": "Maharashtra", "Thane": "Maharashtra",
    "Pune": "Maharashtra", "Nagpur": "Maharashtra", "Nashik": "Maharashtra", "Aurangabad": "Maharashtra",
    "Chhatrapati Sambhajinagar": "Maharashtra", "Kolhapur": "Maharashtra", "Solapur": "Maharashtra",
    "Chakan": "Maharashtra", "Talegaon": "Maharashtra", "Ratnagiri": "Maharashtra",
    # Tamil Nadu / Puducherry
    "Chennai": "Tamil Nadu", "Madras": "Tamil Nadu", "Coimbatore": "Tamil Nadu", "Madurai": "Tamil Nadu",
    "Tiruchirappalli": "Tamil Nadu", "Trichy": "Tamil Nadu", "Salem": "Tamil Nadu", "Hosur": "Tamil Nadu",
    "Tiruppur": "Tamil Nadu", "Sriperumbudur": "Tamil Nadu", "Thoothukudi": "Tamil Nadu",
    "Tuticorin": "Tamil Nadu", "Vellore": "Tamil Nadu", "Oragadam": "Tamil Nadu",
    # Telangana
    "Hyderabad": "Telangana", "Secunderabad": "Telangana", "Warangal": "Telangana",
    # J&K / Ladakh / A&N
    "Srinagar": "Jammu and Kashmir", "Jammu": "Jammu and Kashmir", "Leh": "Ladakh", "Kargil": "Ladakh",
    "Port Blair": "Andaman and Nicobar Islands",
}

_NAMES: dict[str, tuple[str, Optional[str]]] = {}  # text -> (state, city or None)
for _s in STATES:
    _NAMES[_s] = (_s, None)
for _alias, _s in STATE_ALIASES.items():
    city = _alias if _alias in ("Delhi", "New Delhi") else None
    _NAMES[_alias] = (_s, city)
for _city, _s in CITIES.items():
    _NAMES[_city] = (_s, _city)
_NAMES["Delhi (NCT)"] = ("Delhi (NCT)", None)

# Longest names first, so "Navi Mumbai" wins over "Mumbai" and "Jammu and Kashmir" over "Jammu".
# Case-sensitive: places are proper nouns, which avoids matching ordinary words.
_PLACE = "|".join(re.escape(n) for n in sorted(_NAMES, key=len, reverse=True))
PLACE_RE = re.compile(rf"(?<![\w&])(?P<place>{_PLACE})(?![\w])")
BASED_RE = re.compile(
    rf"(?<![\w&])(?P<place>{_PLACE})-(?:based|headquartered)\b"
    rf"|\b(?:based|headquartered|located|set up|setting up)\s+(?:out\s+of|in|at)\s+(?P<place2>{_PLACE})(?![\w])"
)


def resolve(name: str) -> tuple[Optional[str], Optional[str]]:
    """Canonical (state, city) for a place name, or (None, None)."""
    return _NAMES.get(name, (None, None))


def _first_based(text: str) -> tuple[Optional[str], Optional[str]]:
    m = BASED_RE.search(text)
    if m:
        return resolve(m.group("place") or m.group("place2"))
    return None, None


def _first_place(text: str) -> tuple[Optional[str], Optional[str]]:
    m = PLACE_RE.search(text)
    return resolve(m.group("place")) if m else (None, None)


def geotag(title: str, description: str = "", text: str = "") -> tuple[Optional[str], Optional[str]]:
    """Return (state, city) for a deal; either may be None.

    Priority: an Indian "<Place>-based" / "based in <Place>" phrase near the top,
    then the first Indian place named in the headline, the standfirst, then the article.
    """
    lead = f"{title}\n{description}\n{text[:1500]}"
    state, city = _first_based(lead)
    if state:
        return state, city
    for part in (title, description, text[:4000]):
        state, city = _first_place(part or "")
        if state:
            return state, city
    return None, None
