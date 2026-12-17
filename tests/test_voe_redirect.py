import unittest

from streams.providers.hosters import voe_redirect

VOE_REDIRECT_PAGE = """<!DOCTYPE html><html><head><title>Redirecting...</title></head><body><script>
if (typeof localStorage !== 'undefined') {
    window.location.href = 'https://loritrainingstate.com/e/e0evcstollhw';
} else {
    window.location.href = 'https://loritrainingstate.com/e/e0evcstollhw';
}
</script></body></html>"""


VOE_REDIRECT_PAGE_BARE = """<!DOCTYPE html><html><head><title>Redirecting...</title></head><body><script>
window.location.href = 'https://allisonargueworker.com/nljrbuyopkfd';
</script></body></html>"""


class VoeRedirectTests(unittest.TestCase):
    def test_follows_the_redirect_page_to_the_mirror(self):
        self.assertEqual(
            voe_redirect(VOE_REDIRECT_PAGE, "https://voe.sx/e/e0evcstollhw"),
            "https://loritrainingstate.com/e/e0evcstollhw",
        )

    def test_follows_the_new_bare_redirect_page(self):
        self.assertEqual(
            voe_redirect(VOE_REDIRECT_PAGE_BARE, "https://voe.sx/nljrbuyopkfd"),
            "https://allisonargueworker.com/nljrbuyopkfd",
        )

    def test_rejects_a_bare_redirect_for_another_code(self):
        self.assertIsNone(voe_redirect(VOE_REDIRECT_PAGE_BARE, "https://voe.sx/otrocodigo"))

    def test_ignores_other_files_and_real_player_pages(self):
        self.assertIsNone(voe_redirect(VOE_REDIRECT_PAGE, "https://voe.sx/e/otrocodigo"))
        self.assertIsNone(voe_redirect("<html>" + "x" * 6000 + "</html>", "https://voe.sx/e/e0evcstollhw"))


if __name__ == "__main__":
    unittest.main()
