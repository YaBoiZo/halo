"""Windows Halo must not look at: password managers, banks and sign-in pages. By title only."""
import re

_PRIVATE_TITLE = re.compile(
    r"\b(?:1password|bitwarden|keepass(?:xc)?|lastpass|dashlane|keeper|enpass|roboform"
    r"|password(?:s)?|vault|bank(?:ing)?|checking account|credit card|paypal|venmo|chase"
    r"|wells fargo|log ?in|sign ?in)\b", re.I)


def is_private_title(title: str) -> bool:
    return _PRIVATE_TITLE.search(title) is not None
