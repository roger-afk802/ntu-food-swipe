"""Explicit major-chain names present in the real catalog."""

import re
import unicodedata

# Wikidata IDs from the catalog source records document the intended brands.
BRAND_ALIASES = {
    "Q38076": ("麥當勞", "麦当劳", "McDonald's", "McDonalds"),
    "Q1204169": ("摩斯漢堡", "摩斯", "MOS Burger"),
    "Q524757": ("肯德基", "KFC", "Kentucky Fried Chicken"),
    "Q177054": ("漢堡王", "汉堡王", "Burger King"),
    "Q37158": ("星巴克", "Starbucks", "Starbucks Coffee"),
    "Q244457": ("Subway", "賽百味", "赛百味"),
    "Q1330910": ("Popeyes", "Popeyes Louisiana Kitchen"),
    "Q839466": ("達美樂披薩", "達美樂", "Domino's Pizza", "Dominos Pizza", "Domino's"),
    "Q5273883": ("德克士", "Dicos"),
}

LOCAL_BRANCH = re.compile(
    r"(?:台北|臺北)?(?:台大|臺大|公館|新生|長興|辛亥|興和平|和平|復興|敦南|科技大樓|台電大樓)"
    r"(?:分店|門市|店)?|(?:ntu|gongguan|changxing|xinhai|xinsheng|dunnan)(?: branch| store)?"
)
BRANCH_SUFFIX = re.compile(r"[^()]{1,35}(?:分店|門市|店| branch)", flags=re.IGNORECASE)


def normalize_name(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().replace("’", "'").split())


ALIASES = tuple(sorted(
    (normalize_name(alias) for group in BRAND_ALIASES.values() for alias in group),
    key=len, reverse=True,
))


def is_major_chain(name: str) -> bool:
    normalized = normalize_name(name)
    for alias in ALIASES:
        if not normalized.startswith(alias):
            continue
        suffix = normalized[len(alias):]
        if not suffix:
            return True
        branch = suffix.strip(" -–—·()")
        if LOCAL_BRANCH.fullmatch(branch) or (suffix.startswith((" ", "(")) and branch in ALIASES):
            return True
        if suffix[0] in " -–—·(" and BRANCH_SUFFIX.fullmatch(branch):
            return True
    return False
