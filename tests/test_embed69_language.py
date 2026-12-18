import json
import unittest
from unittest import mock

from streams import cancel
from streams.providers import embed69


def _page(groups):
    data = [
        {"video_language": lang, "sortedEmbeds": [{"servername": s, "link": f"{lang}:{s}"} for s in servers]}
        for lang, servers in groups
    ]
    return (
        "const LINK_CHALLENGE = 'c'; const LINK_SALT = 's';\n"
        f"let dataLink = {json.dumps(data)}; let other = 1;"
    )


PAGE = _page([("LAT", ["vidhide", "voe"]), ("ESP", ["vidhide", "voe"]), ("SUB", ["vidhide", "voe"])])


class Embed69LanguageTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(embed69, "_decrypt_aes", side_effect=lambda link, key: link)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _links(self, lang, page=PAGE):
        token = cancel.audio_language.set(lang)
        try:
            return embed69._decrypt_embeds(page)
        finally:
            cancel.audio_language.reset(token)

    def test_latino_never_mixes_castellano_or_original_audio(self):
        # Bug real (Peter Rabbit): al caer un candidato latino el reproductor
        # saltaba al grupo SUB y la película seguía en inglés.
        self.assertEqual(self._links("es-MX"), [("vidhide", "LAT:vidhide"), ("voe", "LAT:voe")])

    def test_castellano_uses_only_the_esp_group(self):
        self.assertEqual(self._links("es-ES"), [("vidhide", "ESP:vidhide"), ("voe", "ESP:voe")])

    def test_subtitled_uses_only_the_sub_group(self):
        self.assertEqual(self._links("sub"), [("vidhide", "SUB:vidhide"), ("voe", "SUB:voe")])

    def test_other_languages_get_nothing(self):
        self.assertEqual(self._links("fr"), [])

    def test_missing_language_group_gives_no_links(self):
        only_sub = _page([("SUB", ["vidhide"])])
        self.assertEqual(self._links("es-MX", only_sub), [])
        self.assertEqual(self._links("es-ES", _page([("LAT", ["vidhide"])])), [])


if __name__ == "__main__":
    unittest.main()
