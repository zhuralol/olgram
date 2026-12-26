"""Telegram language codes in the form the database keeps them: `pt-br` is stored as `pt_BR`."""
import typing as ty


def language_tag(code: ty.Optional[str]) -> str:
    """Stored form of a language code; `"None"` if there is no code"""
    if not code:
        return "None"
    language, *subtags = code.split("-")
    return "_".join([language, *map(_format_subtag, subtags)])


def language_base(code: ty.Optional[str]) -> str:
    """Language without a region or a script: `pt` for `pt-br`"""
    return code.split("-")[0].lower() if code else ""


def _format_subtag(subtag: str) -> str:
    if subtag.isalpha() and len(subtag) == 2:  # region
        return subtag.upper()
    if subtag.isalpha() and len(subtag) == 4:  # script
        return subtag.title()
    return subtag
