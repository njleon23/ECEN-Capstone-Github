"""Claim-level grounding check: is this statement supported by the text it cites?

WHAT IT IS. A transparent, deterministic proxy for "did the model make this up?". For
each statement it measures

  * coverage   share of the statement's content words (stemmed, stop words removed)
               that also occur in the cited text;
  * figures    every dollar amount and number in the statement occurs in the cited text;
  * entities   every capitalized name in the statement (not at the start of a sentence)
               occurs in the cited text;
  * polarity   no negation or opposite-word mismatch with the best-matching cited sentence
               (approved/denied, increase/decrease, for/against, "not" present on one
               side only).

and maps them to the same three labels the briefing already uses:

  supported    coverage >= supported_coverage and all other checks pass
  uncertain    coverage >= uncertain_coverage but a check failed or coverage is partial
  unsupported  coverage < uncertain_coverage

WHAT IT IS NOT. It cannot tell that a fluent paraphrase reverses a cause and effect, and
it cannot judge a claim that needs reasoning across several passages. It is a first
filter that LOWERS labels; it never raises one. Hallucination is measured by the human
audit (validation/grounding_audit.py), which also scores this checker against human
judgment so its thresholds are calibrated on data, not guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Sequence

from .text_utils import extract_dollar_amounts, normalize_numbers, strip_money, tokenize

_RANK = {"unsupported": 0, "uncertain": 1, "supported": 2}
_SENT_END = re.compile(r"(?<=[.!?])\s+")
_WORDS = re.compile(r"[A-Za-z](?:[A-Za-z'\-]*[A-Za-z])?")

# Words that, when they appear on only one side, change what a sentence says.
_NEGATORS = frozenset({"not", "no", "never", "without", "none", "neither", "nor", "cannot",
                       "isn't", "wasn't", "didn't", "doesn't", "won't", "hasn't", "hadn't"})
_OPPOSITES = (
    (frozenset({"approved", "approve", "approves", "passed", "adopted", "granted"}),
     frozenset({"denied", "deny", "denies", "rejected", "reject", "declined", "failed",
                "withdrawn", "tabled"})),
    (frozenset({"increase", "increased", "increases", "rose", "rise", "rises", "raise", "raises",
                "raised", "higher", "grew", "growth", "more"}),
     frozenset({"decrease", "decreased", "decreases", "fell", "fall", "falls", "drop", "drops",
                "dropped", "lower", "lowered", "cut", "cuts", "reduced", "reduction", "fewer",
                "less"})),
    (frozenset({"before", "prior"}), frozenset({"after", "following"})),
    (frozenset({"favor", "favored", "support", "supported", "supports"}),
     frozenset({"against", "opposed", "oppose", "opposes", "objected"})),
)


@dataclass(frozen=True)
class GroundingConfig:
    version: str = "grounding-0.2.0"
    supported_coverage: float = 0.60
    uncertain_coverage: float = 0.35
    min_content_tokens: int = 3          # shorter statements cannot be judged by coverage
    check_entities: bool = True
    check_polarity: bool = True


DEFAULT_GROUNDING_CONFIG = GroundingConfig()


@dataclass
class ClaimVerdict:
    label: str                           # supported | uncertain | unsupported
    coverage: float = 0.0
    figures_ok: bool = True
    unmatched_entities: List[str] = field(default_factory=list)
    polarity_conflict: bool = False
    reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {"label": self.label, "coverage": round(self.coverage, 3),
                "figures_ok": self.figures_ok, "unmatched_entities": self.unmatched_entities,
                "polarity_conflict": self.polarity_conflict, "reasons": self.reasons}


def downgrade(current: str, proposed: str) -> str:
    """The lower of two labels. A check may lower a label but never raise it."""
    return current if _RANK[current] <= _RANK[proposed] else proposed


def _sentences(text: str) -> List[str]:
    return [s.strip() for s in _SENT_END.split(" ".join(text.split())) if s.strip()]


_TALLY = re.compile(r"\b(\d{1,3})\s*(?:to|-|\u2013)\s*(\d{1,3})\b")


def _tallies(text: str) -> set:
    return {(a, b) for a, b in _TALLY.findall(text)}


def _amount_is_local(claim: str, cited: str, amount: float) -> bool:
    """A dollar amount must sit in a cited sentence that shares a content word with the
    claim, so "$210,000" cannot be borrowed from a different line item."""
    claim_words = {t for t in tokenize(strip_money(claim)) if not t.isdigit()}
    for sentence in _sentences(cited):
        if any(abs(amount - c) <= max(1.0, 0.005 * c) for c in extract_dollar_amounts(sentence)):
            if claim_words & set(tokenize(strip_money(sentence))):
                return True
    return False


def _figures_ok(claim: str, cited: str) -> bool:
    cited_money = extract_dollar_amounts(cited)
    for amount in extract_dollar_amounts(claim):
        if not any(abs(amount - c) <= max(1.0, 0.005 * c) for c in cited_money):
            return False
        if not _amount_is_local(claim, cited, amount):
            return False
    # Vote counts such as "5 to 2" are single digits, which the generic number check
    # ignores. They are the figures a council briefing most needs exactly right.
    if not _tallies(claim) <= _tallies(cited):
        return False
    plain = {n for n in normalize_numbers(strip_money(claim))
             if not (n.isdigit() and int(n) < 10)}
    return plain <= normalize_numbers(cited)


def _entities(claim: str) -> List[str]:
    """Capitalized words that are not the first word of a sentence."""
    found: List[str] = []
    for sentence in _sentences(claim) or [claim]:
        words = _WORDS.findall(sentence)
        for w in words[1:]:
            if w[0].isupper() and len(w) > 2 and w.lower() not in {"the", "and", "for"}:
                found.append(w.lower())
    return list(dict.fromkeys(found))


def _best_window(claim_tokens: set, cited_sentences: Sequence[str]) -> str:
    """The cited sentence (plus its neighbor) that shares the most content words."""
    best, best_score = "", -1
    for i, sentence in enumerate(cited_sentences):
        window = " ".join(cited_sentences[i:i + 2])
        score = len(claim_tokens & set(tokenize(window)))
        if score > best_score:
            best, best_score = window, score
    return best


def _polarity_conflict(claim: str, window: str, whole: str = "") -> bool:
    cw = {w.lower() for w in _WORDS.findall(claim)}
    ww = {w.lower() for w in _WORDS.findall(window)}
    if bool(cw & _NEGATORS) != bool(ww & _NEGATORS):
        return True

    def opposed(xw: set) -> bool:
        for group_a, group_b in _OPPOSITES:
            if (cw & group_a and not cw & group_b and xw & group_b and not xw & group_a) or \
               (cw & group_b and not cw & group_a and xw & group_a and not xw & group_b):
                return True
        return False

    # The best-matching sentence may not be the one that holds the decisive word (an
    # "approved" in the last sentence of minutes), so also compare with the whole cited
    # text, but only when the whole text uses one side of the pair and never the other.
    return opposed(ww) or (bool(whole) and opposed({w.lower() for w in _WORDS.findall(whole)}))


def verify_claim(claim: str, cited_texts: Sequence[str],
                 cfg: GroundingConfig = DEFAULT_GROUNDING_CONFIG) -> ClaimVerdict:
    cited = " ".join(cited_texts)
    claim_tokens = set(tokenize(claim))
    if not claim_tokens or not cited.strip():
        return ClaimVerdict("unsupported", reasons=["no content to compare"])
    cited_tokens = set(tokenize(cited))
    coverage = len(claim_tokens & cited_tokens) / len(claim_tokens)
    reasons: List[str] = []

    figures_ok = _figures_ok(claim, cited)
    if not figures_ok:
        reasons.append("a figure is not in the cited text")

    unmatched: List[str] = []
    if cfg.check_entities:
        cited_words = {w.lower() for w in _WORDS.findall(cited)}
        unmatched = [e for e in _entities(claim) if e not in cited_words]
        if unmatched:
            reasons.append("name not in the cited text: " + ", ".join(unmatched[:3]))

    conflict = False
    if cfg.check_polarity:
        window = _best_window(claim_tokens, _sentences(cited))
        conflict = _polarity_conflict(claim, window, cited)
        if conflict:
            reasons.append("negation or opposite wording differs from the cited sentence")

    if len(claim_tokens) < cfg.min_content_tokens:
        reasons.append("too short to judge by word overlap")
        label = "uncertain" if coverage >= cfg.supported_coverage else "unsupported"
    elif coverage < cfg.uncertain_coverage:
        reasons.append(f"only {coverage:.0%} of the statement's words appear in the cited text")
        label = "unsupported"
    elif coverage < cfg.supported_coverage or not figures_ok or unmatched or conflict:
        if coverage < cfg.supported_coverage:
            reasons.append(f"partial match ({coverage:.0%} of words)")
        label = "uncertain"
    else:
        label = "supported"
    if len(claim_tokens) < cfg.min_content_tokens and label == "unsupported" and not reasons:
        reasons.append("no match")
    return ClaimVerdict(label, coverage, figures_ok, unmatched, conflict, reasons)


def verify_text(text: str, cited_texts: Sequence[str],
                cfg: GroundingConfig = DEFAULT_GROUNDING_CONFIG) -> ClaimVerdict:
    """Verify a multi-sentence statement: the verdict is the weakest sentence's.

    A single sentence is checked whole. Sentences with fewer than ``min_content_tokens``
    content words (such as "Yes." or a date) are skipped so they cannot drag a verdict."""
    sentences = _sentences(text)
    if len(sentences) <= 1:
        return verify_claim(text, cited_texts, cfg)
    verdicts = [verify_claim(s, cited_texts, cfg) for s in sentences
                if len(set(tokenize(s))) >= cfg.min_content_tokens]
    if not verdicts:
        return verify_claim(text, cited_texts, cfg)
    worst = min(verdicts, key=lambda v: (_RANK[v.label], v.coverage))
    out = ClaimVerdict(worst.label, min(v.coverage for v in verdicts),
                       all(v.figures_ok for v in verdicts),
                       list(dict.fromkeys(e for v in verdicts for e in v.unmatched_entities)),
                       any(v.polarity_conflict for v in verdicts),
                       list(dict.fromkeys(r for v in verdicts for r in v.reasons)))
    return out
