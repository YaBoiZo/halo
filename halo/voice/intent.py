"""Local 'is the request finished?' check on a partial transcript. No LLM, no I/O.

Errs toward "not yet": a false early end cuts you off, a late one only costs the old wait.
"""
import re


_IMPERATIVE = re.compile(
    r"^(?:open|close|maximi[sz]e|minimi[sz]e|restore|snap|launch|play|search|type|write|"
    r"go\s+to|bring|focus|show\s+desktop|turn|pause|skip|press|move|pull|put)\b",
    re.I,
)
_QUESTION = re.compile(
    r"^(?:what|what's|whats|why|how|when|where|who|which|did|do|does|is|are|was|were|"
    r"should|would|will)\b",
    re.I,
)
def _bare_sentence(sentence: str) -> str:
    """Strip a spoken lead-in so the verb sits at the start."""
    text = sentence.strip()
    previous = None
    while text and text != previous:
        previous = text
        text = re.sub(r"^(?:hey|ok|okay|alright|alrighty|yo|um|uh)[,!\s]+", "", text, count=1, flags=re.I)
        text = re.sub(r"^(?:hey[,!\s]+)?(?:halo|hallo|hello)[,!\s]+", "", text, count=1, flags=re.I)
        text = re.sub(r"^(?:please|can you|could you|would you|will you|just)\s+", "", text, count=1, flags=re.I)
    return text.strip()


def _is_command(sentence: str) -> bool:
    return bool(_IMPERATIVE.match(_bare_sentence(sentence)))


def _is_question(sentence: str) -> bool:
    return bool(_QUESTION.match(_bare_sentence(sentence)))


# A sentence ending on one of these is still going.
_DANGLING = frozenset({
    "and", "or", "but", "so", "um", "uh", "erm", "hmm", "the", "a", "an", "to", "of", "for",
    "with", "in", "on", "at", "by", "from", "that", "which", "who", "if", "when", "while",
    "because", "unless", "although", "though", "whether", "like", "is", "are", "was", "were",
    "my", "your", "his", "her", "its", "our", "their", "about", "into", "than", "then", "not",
    "just", "also",
})
# Whole requests that are complete on their own.
_ONE_WORD = frozenset({
    "stop", "pause", "resume", "cancel", "yes", "no", "next", "back", "mute", "unmute",
    "thanks", "goodbye",
})
# Long sentences always wait for the full pause; the grammar check is too loose for them.
MAX_WORDS = 14


_FILLED = re.compile(r"(?:[\s,.;-]+(?:um+|uh+|erm|hmm+))+[\s,.;-]*$", re.I)
_OPEN_END = re.compile(r"\b(?:the|a|an|my|your|his|her|their|our|and|or|but|to|of|for|with|into|from|because|if|than)[\s,.;-]*$", re.I)


def unfinished(text: str) -> str:
    """The start of a sentence stopped halfway through ("click YouTube in the, uh..."), without the filler. Else ""."""
    said = _FILLED.sub("", (text or "").strip())
    if len(said.split()) < 2 or said.endswith(("?", "!")):
        return ""
    return said.rstrip(" ,.;-") if said != text.strip() or _OPEN_END.search(said) else ""


def is_complete(text: str) -> bool:
    raw = (text or "").strip()
    words = re.findall(r"[a-z0-9']+", raw.lower())
    if not words or len(words) > MAX_WORDS:
        return False
    if len(words) == 1:
        return words[0] in _ONE_WORD
    if words[-1] in _DANGLING or raw.endswith((",", "...", "-")):
        return False
    if raw[-1] in ".!?":
        return True
    # no punctuation: only a clear command or question counts ("open" + pause is not done)
    return _is_command(raw) or _is_question(raw)
