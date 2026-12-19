"""Password rules for owners, managers and other staff (residents keep their own, see ensure_password_allowed).

Their password opens every resident's data, so it must be long, and not one that people, or this
product's own documentation and sample data, use everywhere.
"""
import re
from typing import Iterable, Optional

from app.core.exceptions import BadRequestError

STAFF_MIN_LENGTH = 10
STAFF_MAX_LENGTH = 128
MIN_OWN_LETTERS = 4

TOO_EASY = ("That password is too easy to guess. Try three unrelated words, and don't build it from your name, "
            "email, phone number or the PG's name.")

_COMMON = (
    "administrator temporary password qwertyuiop asdfghjkl iloveyou superman bangalore bengaluru changeme sunshine princess "
    "football baseball starwars zxcvbnm letmein welcome manager kitchen default cricket computer internet whatever "
    "trustno passwd qwerty asdfgh zxcvbn master monkey dragon shadow secret origin living resident abcdefghij abcdefgh abcdef "
    "super smart group owner admin login guest hello india house staff user pass test demo temp root home abcd abc qaz wsx edc pgs pg"
).split()
_LOOKALIKES = str.maketrans("@4301!5$7", "aaeoiisst")


def _own_letters(text: str, words: Iterable[str]) -> int:
    """Letters left once the well-known words are taken out."""
    text = re.sub(r"[\W\d_]", "", text)
    for word in sorted(words, key=len, reverse=True):
        text = text.replace(word, " ")
    return len(text.replace(" ", ""))


def staff_password_problem(password: str, known: Iterable[Optional[str]] = ()) -> Optional[str]:
    """What is wrong with the password, in words for the person choosing it, or None if it is fine.
    `known` is what others know about them: name, email, phone, username."""
    if len(password) < STAFF_MIN_LENGTH:
        return f"Use at least {STAFF_MIN_LENGTH} characters."
    if len(password) > STAFF_MAX_LENGTH:
        return f"Use at most {STAFF_MAX_LENGTH} characters."
    words = set(_COMMON)
    for value in filter(None, known):
        words |= {w for w in re.split(r"[\W\d_]+", value.lower().split("@")[0]) if len(w) > 2}
    text = password.lower()
    core = re.sub(r"^[\W\d_]+|[\W\d_]+$", "", text).translate(_LOOKALIKES)
    if len(set(text)) < 5 or min(_own_letters(text, words), _own_letters(core, words)) < MIN_OWN_LETTERS:
        return TOO_EASY
    return None


def ensure_staff_password(password: str, known: Iterable[Optional[str]] = ()) -> None:
    problem = staff_password_problem(password, known)
    if problem:
        raise BadRequestError(problem)
