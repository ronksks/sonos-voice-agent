"""Resolve spoken media against the household's saved Sonos Favorites."""

from __future__ import annotations

from collections import defaultdict
from difflib import SequenceMatcher
import re
import unicodedata
from typing import Iterable, Mapping

_QUOTES = str.maketrans("", "", "'’‘\"“”׳״")
_WORD_BREAK = re.compile(r"[\W_]+")
_SOUND_GROUPS = {
    letter: str(code)
    for code, letters in enumerate(("", "bfpv", "cgjkqsxz", "dt", "l", "mn", "r"))
    for letter in letters
}
_SEMANTIC_ALIASES = {
    "baby": ("Bae Bee",),
    "bay bee": ("Bae Bee",),
    "baby music": ("Bae Bee",),
    "lullaby": ("Bae Bee",),
    "lullabies": ("Bae Bee",),
    "lullaby playlist": ("Bae Bee",),
    "lullabies playlist": ("Bae Bee",),
    "lullaby music": ("Bae Bee",),
    "sleep": ("Bae Bee", "Pink Noise"),
    "sleep music": ("Bae Bee", "Pink Noise"),
    "white noise": ("Pink Noise",),
    "pink noise": ("Pink Noise",),
    "שיר ערש": ("Bae Bee",),
    "שירי ערש": ("Bae Bee",),
    "מוזיקה לתינוקות": ("Bae Bee",),
    "מוזיקה לשינה": ("Bae Bee", "Pink Noise"),
    "רעש לבן": ("Pink Noise",),
    "רעש ורוד": ("Pink Noise",),
    "radio kan 88": ("KAN 88",),
    "רדיו כאן 88": ("KAN 88",),
    "כאן שמונים ושמונה": ("KAN 88",),
    "radio galgalatz": ("GLGLZ",),
    "רדיו גלגלצ": ("GLGLZ",),
}


def media_key(value: str) -> str:
    text = unicodedata.normalize("NFKD", value.casefold()).translate(_QUOTES)
    return _WORD_BREAK.sub(" ", "".join(c for c in text if not unicodedata.combining(c))).strip()


def _soundex(text: str) -> str:
    letters = text.replace(" ", "")
    if len(letters) < 4 or not (letters.isascii() and letters.isalpha()):
        return ""
    codes = [letters[0]]
    previous = _SOUND_GROUPS.get(letters[0])
    for letter in letters[1:]:
        if letter in "hw":
            continue
        code = _SOUND_GROUPS.get(letter)
        if code and code != previous:
            codes.append(code)
        previous = code
    return "".join(codes)[:4].ljust(4, "0")


class FavoriteCatalog:
    """Indexed title and alias lookup with conservative approximate matching."""

    def __init__(self, titles: Iterable[str], aliases: Mapping[str, str]):
        self.titles = tuple(dict.fromkeys(titles))
        self._exact: dict[str, list[str]] = defaultdict(list)
        self._keys: dict[str, list[str]] = defaultdict(list)
        self._sounds: dict[str, list[str]] = defaultdict(list)
        for title in self.titles:
            self._exact[title.strip().casefold()].append(title)
            key = media_key(title)
            if key:
                self._keys[key].append(title)
                phonetic = _soundex(key)
                if phonetic and key not in self._sounds[phonetic]:
                    self._sounds[phonetic].append(key)
        self._aliases = {media_key(alias): target for alias, target in aliases.items()}

    @staticmethod
    def _unique(titles: Iterable[str], excluded: frozenset[str]) -> str | None:
        available = [title for title in titles if title not in excluded]
        return available[0] if len(available) == 1 else None

    def exact(self, query: str, excluded: frozenset[str] = frozenset()) -> str | None:
        if query.strip() in self.titles and query.strip() not in excluded:
            return query.strip()
        return self._unique(self._exact.get(query.strip().casefold(), ()), excluded)

    def _alias_target(self, target: str, excluded: frozenset[str]) -> str | None:
        key = media_key(target)
        return self._unique(self._keys.get(key, ()), excluded) or self._unique(
            (title for candidate, titles in self._keys.items() if candidate.startswith(key + " ") for title in titles),
            excluded,
        )

    def prompt_aliases(self) -> dict[str, str]:
        aliases = {}
        for alias in dict.fromkeys([*self._aliases, *_SEMANTIC_ALIASES]):
            if title := self.resolve(alias):
                aliases[alias] = title
        return aliases

    def resolve(self, query: str, excluded: frozenset[str] = frozenset()) -> str | None:
        if title := self.exact(query, excluded):
            return title
        key = media_key(query)
        if not key:
            return None
        if key in self._keys:
            return self._unique(self._keys[key], excluded)
        if alias := self._aliases.get(key):
            if title := self._alias_target(alias, excluded):
                return title

        compact = key.replace(" ", "")
        matches = []
        if len(compact) >= 4 and not compact.isdecimal():
            # Compare only titles of remotely similar length. A phonetic match
            # still needs textual overlap, so a Soundex collision cannot win alone.
            sounds = self._sounds.get(_soundex(key), ())
            for candidate, titles in self._keys.items():
                other = candidate.replace(" ", "")
                if abs(len(compact) - len(other)) > max(2, len(compact) // 4):
                    continue
                title = self._unique(titles, excluded)
                if not title:
                    continue
                ratio = SequenceMatcher(None, compact, other, autojunk=False).ratio()
                if ratio >= 0.85 or (candidate in sounds and ratio >= 0.67):
                    matches.append((ratio, title))
            matches.sort(reverse=True)
            if matches and (len(matches) == 1 or matches[0][0] - matches[1][0] >= 0.07):
                return matches[0][1]

        for target in _SEMANTIC_ALIASES.get(key, ()):
            if title := self._alias_target(target, excluded):
                return title
        return None

