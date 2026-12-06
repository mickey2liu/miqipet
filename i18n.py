"""The interface's language.

The text in the code is Chinese, and it is also the key: tr("…") looks the text up in the table of the
language in use and returns it as it is when there is none (so Chinese needs no table). A table is
web/locales/<lang>.js, one file read by this module and loaded by the pages (web/i18n.js).

    tr("打开设置…")                      a string shown to the user
    tr("已切到 {0}", name)                with values: {0}, {1}… as str.format takes them
    N_("待命")                            in a table built at import: marks the text, tr() it where it is shown

tools/check.py makes sure every text has its translation in every table.
"""

from __future__ import annotations

import json
import os
import re
import sys

LANGS = {"zh": "中文", "en": "English"}   # what the settings page offers besides "auto", each under its own name
SOURCE = "zh"                             # the language the code is written in
LANG_ENV = "MIQIPET_LANG"                 # zh / en: wins over the preference (the smoke tests look for Chinese titles)

_language = None      # the language in use; None until set_language() or the first tr()
_table: dict = {}


def system_language() -> str:
    """The first language of the system's list that we have, the source language for Chinese, else English."""
    names = []
    try:
        if sys.platform == "darwin":
            from Foundation import NSLocale
            names = [str(n) for n in NSLocale.preferredLanguages()]
        elif sys.platform == "win32":
            import ctypes
            names = ["zh" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x04 else "en"]
        else:
            for key in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
                names += [n for n in os.environ.get(key, "").split(":") if n]
    except Exception:   # noqa: BLE001  no answer from the system: English
        pass
    for name in names:
        code = re.split(r"[-_.@]", name.lower())[0]
        if code in LANGS:
            return code
        if code not in ("c", "posix", ""):
            return "en"
    return "en"


def read_table(lang: str) -> dict:
    """web/locales/<lang>.js: a JavaScript assignment whose right side is JSON."""
    import core
    try:
        source = (core.BASE / "web" / "locales" / f"{lang}.js").read_text(encoding="utf-8")
        return json.loads(source[source.index("= {") + 2:source.rindex("}") + 1])
    except (OSError, ValueError):
        return {}


def set_language(preference: str | None = "auto") -> str:
    """Takes the preference ("auto" or one of LANGS) and returns the language now in use."""
    global _language, _table
    forced = os.environ.get(LANG_ENV)
    lang = forced if forced in LANGS else preference if preference in LANGS else system_language()
    _table = {} if lang == SOURCE else read_table(lang)
    _language = lang
    return lang


def language() -> str:
    return _language or set_language()


def tr(text: str, *values) -> str:
    if _language is None:
        set_language()
    text = _table.get(text, text)
    return text.format(*values) if values else text


def N_(text: str) -> str:
    return text


def page_query(*flags: str) -> str:
    """The query of a page's address: the given flags and the language, for web/i18n.js."""
    return "?" + "&".join([*flags, f"lang={language()}"])
