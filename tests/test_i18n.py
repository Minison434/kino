# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""Interface language by locale: English by default, Russian under a Russian locale. YouTube hl/gl."""
import os
import string
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import i18n  # noqa: E402


def env(**kw):
    clean = {k: v for k, v in os.environ.items() if k not in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE")}
    clean.update(kw)
    return mock.patch.dict(os.environ, clean, clear=True)


def fields(text):
    return sorted(f for _, f, _, _ in string.Formatter().parse(text) if f is not None)


class LanguageTest(unittest.TestCase):
    def test_english_by_default(self):
        for kw in ({}, {"LANG": "C"}, {"LANG": "de_DE.UTF-8"}, {"LC_ALL": "C.UTF-8", "LANG": "ru_RU.UTF-8"}):
            with env(**kw):
                self.assertEqual(i18n.tr("Cancel"), "Cancel", kw)

    def test_russian_under_russian_locale(self):
        for kw in ({"LANG": "ru_RU.UTF-8"}, {"LC_MESSAGES": "ru_UA.UTF-8", "LANG": "en_US.UTF-8"}):
            with env(**kw):
                self.assertEqual(i18n.tr("Cancel"), "Отмена", kw)
                self.assertEqual(i18n.tr("YouTube refused, open it in the browser or try later"),
                                 "YouTube отказал, откройте в браузере или попробуйте позже")

    def test_views(self):
        with env(LANG="en_US.UTF-8"):
            self.assertEqual(i18n.views_text(1234567), "1,234,567 views")
        with env(LANG="ru_RU.UTF-8"):
            self.assertEqual(i18n.views_text(1234567), "1 234 567 просмотров")

    def test_youtube_locale(self):
        for value, want in (("uk_UA.UTF-8", ("uk", "UA")), ("de_DE@euro", ("de", "DE")), ("fr", ("fr", "US")),
                            ("C", ("en", "US")), ("C.UTF-8", ("en", "US")), ("POSIX", ("en", "US")),
                            ("", ("en", "US"))):
            with env(LANG=value):
                self.assertEqual(i18n.youtube_locale(), want, value)

    def test_translations_keep_placeholders(self):
        for en, ru in i18n.RU.items():
            self.assertEqual(fields(ru), fields(en), en)


if __name__ == "__main__":
    unittest.main()
