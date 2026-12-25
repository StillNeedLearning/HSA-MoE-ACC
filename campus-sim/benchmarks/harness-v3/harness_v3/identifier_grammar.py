"""Offline LFM3 candidate. Broader spelling during generation, unchanged V2 decoder.

The existing catalog still decides which identifiers are valid. A rejected reply
must never be dispatched, partially executed or scored as an explicit refusal.
"""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
from string import ascii_uppercase, digits

from harness_v2.carrier import CarrierSource, preset
from parallel import require

TOKEN_FILE = Path(__file__).resolve().parents[1] / "lfm3-id-tokens.json"
TOKEN_SHA256 = "9e216c616c7119fbcfdddb8feec67057ebc4e6b6b86afa2a5769bc1a035893f2"


@lru_cache(maxsize=1)
def identifier_grammar():
    """Allow 1–4 decimal digits after a registered prefix and A–Z[0–9]?区."""
    raw = TOKEN_FILE.read_bytes()
    require(sha256(raw).hexdigest() == TOKEN_SHA256, "LFM3 分词表校验失败")
    ids = json.loads(raw)

    def alternatives(words):
        choices = []
        for word in words:
            token, = ids[word]
            choices.append(f"<[{token}]>")
        return " | ".join(choices)

    # preset() pins the specific LFM3 grammar digest. Only its five named
    # productions below are replaced. The choice of device and skill is untouched.
    grammar = preset()
    for old, new in (
        ("p661 ::= <[51]> <[3029]> <[3153]>", "p661 ::= <[51]> <[3029]> numcode"),
        ("p663 ::= <[53]> <[3589]> <[32]>", "p663 ::= <[53]> <[3589]> numcode"),
        ("p665 ::= <[13725]> <[64]> g3", "p665 ::= <[13725]> <[64]> numcode"),
        ("g1 ::= " + alternatives("ABC"), "g1 ::= " + alternatives(ascii_uppercase)),
        ("p611 ::= g1 <[6042]>", "p611 ::= g1 zoneDigit? <[6042]>"),
    ):
        require(grammar.count(old + "\n") == 1, "原始编号语法发生变化")
        grammar = grammar.replace(old + "\n", new + "\n")

    # 05 and 10, among others, can be a single token. Preserve both paths.
    return (grammar + "ndigit ::= " + alternatives(digits) + "\n"
            "numcode ::= npair nthree? | ndigit ntwo?\n"
            "ntwo ::= ndigit nthree?\n"
            "nthree ::= ndigit ndigit?\n"
            "npair ::= " + alternatives(f"{n:02}" for n in range(100)) + "\n"
            "zoneDigit ::= " + alternatives(digits) + "\n")


class IdentifierCarrier(CarrierSource):
    """Same requests and decoder as CarrierSource except for the generation grammar."""
    grammar = staticmethod(identifier_grammar)
