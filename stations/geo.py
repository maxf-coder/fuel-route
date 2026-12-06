"""Shared geographic bounds and helpers for the offline geocoding pipeline.

The state boxes are intentionally a little generous. Every matched coordinate
is still checked against the contiguous USA and the station's own state before
it is saved.
"""

import re
import unicodedata

USA_BBOX = (24.0, 49.5, -125.0, -66.0)
STATE_MARGIN = 0.1

STATE_BBOXES: dict[str, tuple[float, float, float, float]] = {
    "AL": (30.2472, 35.0012, -88.4711, -84.8892),
    "AR": (33.0021, 36.5019, -94.6162, -89.7308),
    "AZ": (31.3316, 37.0057, -114.8152, -109.0425),
    "CA": (32.5366, 42.0117, -124.4108, -114.1361),
    "CO": (36.9948, 41.0039, -109.0589, -102.043),
    "CT": (40.9875, 42.05, -73.7272, -71.7993),
    "DC": (38.7912, 38.9939, -77.1174, -76.9093),
    "DE": (38.4517, 39.8318, -75.7865, -75.0471),
    "FL": (24.3, 31.003, -87.7, -80.0311),
    "GA": (30.3567, 35.0012, -85.6067, -80.8856),
    "IA": (40.3795, 43.5014, -96.6318, -90.1416),
    "ID": (41.9952, 49.0002, -117.2415, -111.0471),
    "IL": (36.9838, 42.5101, -91.5053, -87.4962),
    "IN": (37.7889, 41.7597, -88.0603, -84.8016),
    "KS": (36.9948, 40.0016, -102.0539, -94.6108),
    "KY": (36.4964, 39.1034, -89.4186, -81.97),
    "LA": (29.0094, 33.0185, -94.0412, -89.0024),
    "MA": (41.4968, 42.888, -73.5081, -69.9371),
    "MD": (37.9094, 39.7223, -79.4889, -75.0471),
    "ME": (43.0578, 47.4612, -71.0818, -66.9796),
    "MI": (41.694, 48.1732, -90.4154, -82.4136),
    "MN": (43.5014, 49.3836, -97.2287, -89.6158),
    "MO": (35.998, 40.615, -95.7664, -89.1338),
    "MS": (30.1815, 34.9957, -91.6368, -88.0987),
    "MT": (44.3941, 49.0002, -116.0475, -104.0421),
    "NC": (33.8455, 36.5895, -84.3196, -75.7153),
    "ND": (45.9332, 49.0002, -104.0475, -96.5606),
    "NE": (40.0016, 43.003, -104.053, -95.3063),
    "NH": (42.6963, 45.3033, -72.5442, -70.7039),
    "NJ": (38.9939, 41.3599, -75.562, -73.9025),
    "NM": (31.3316, 37.0003, -109.048, -103.0014),
    "NV": (35.0012, 42.0007, -120.0019, -114.043),
    "NY": (40.5438, 45.0185, -79.7628, -72.1005),
    "OH": (38.4243, 41.9788, -84.818, -80.5186),
    "OK": (33.6374, 37.0003, -103.0014, -94.43),
    "OR": (41.9898, 46.2618, -124.5532, -116.4638),
    "PA": (39.7223, 42.2691, -80.5186, -74.6966),
    "RI": (41.3216, 42.0171, -71.8596, -71.1202),
    "SC": (32.0327, 35.1983, -83.3392, -78.5414),
    "SD": (42.4882, 45.9441, -104.0585, -96.4346),
    "TN": (34.9847, 36.6771, -90.3114, -81.6797),
    "TX": (25.8876, 36.5019, -106.6436, -93.5263),
    "UT": (37.0003, 42.0007, -114.0484, -109.0425),
    "VA": (36.5402, 39.4649, -83.6733, -75.2443),
    "VT": (42.7291, 45.013, -73.4369, -71.4926),
    "WA": (45.5498, 49.0002, -124.7066, -116.9183),
    "WI": (42.4936, 46.9573, -92.8855, -87.0307),
    "WV": (37.2029, 40.637, -82.6217, -77.7199),
    "WY": (40.9984, 45.0021, -111.0525, -104.053),
}

STATE_NAMES: dict[str, str] = {
    "AL": "Alabama",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}


def inside_usa(lat: float, lon: float) -> bool:
    min_lat, max_lat, min_lon, max_lon = USA_BBOX
    return min_lat <= lat <= max_lat and min_lon <= lon <= max_lon


def inside_state(
    lat: float, lon: float, state: str, margin: float = STATE_MARGIN
) -> bool:
    box = STATE_BBOXES.get(state.upper())
    if box is None:
        return False
    min_lat, max_lat, min_lon, max_lon = box
    return (
        min_lat - margin <= lat <= max_lat + margin
        and min_lon - margin <= lon <= max_lon + margin
    )


def normalize_city(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    text = re.sub(r"\([^)]*\)", "", text)
    text = text.lower().replace("-", " ")
    text = text.replace("saint", "st").replace("mount", "mt").replace("fort", "ft")
    text = re.sub(r"[^a-z0-9 ]", "", text)
    return re.sub(r"\s+", " ", text).strip()
