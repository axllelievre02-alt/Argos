import unittest
from unittest.mock import patch

from argos.web_research import (
    MAX_PAGES,
    MAX_QUERY_LENGTH,
    MAX_RESULTS,
    SEARCH_TIMEOUT,
    WebPageError,
    WebResearch,
    WebResearchError,
    _PageTextParser,
    _request_public_page,
    fetch_public_page,
)


class WebResearchTests(unittest.TestCase):
    def test_auto_search_fetches_at_most_three_pages_and_keeps_citations(self):
        results = [
            {
                "title": f"Source {index}",
                "href": f"https://example{index}.com/article",
                "body": f"Extrait {index}",
            }
            for index in range(1, MAX_RESULTS + 1)
        ]
        with (
            patch("argos.web_research.DDGS") as ddgs_class,
            patch(
                "argos.web_research.fetch_public_page",
                return_value="Contenu complet",
            ) as fetch_page,
        ):
            ddgs_class.return_value.text.return_value = results
            sources = WebResearch().search("requête de test")

        ddgs_class.assert_called_once_with(timeout=SEARCH_TIMEOUT)
        ddgs_class.return_value.text.assert_called_once_with(
            "requête de test",
            region="fr-fr",
            safesearch="moderate",
            max_results=MAX_RESULTS,
            backend="auto",
        )
        self.assertEqual(len(sources), MAX_RESULTS)
        self.assertEqual(fetch_page.call_count, MAX_PAGES)
        self.assertTrue(
            all(source.page_text == "Contenu complet" for source in sources[:MAX_PAGES])
        )
        self.assertEqual(sources[MAX_PAGES].page_text, "")
        self.assertEqual(sources[MAX_PAGES].url, results[MAX_PAGES]["href"])

    def test_web_search_errors_are_reported_and_query_length_is_bounded(self):
        with patch("argos.web_research.DDGS") as ddgs_class:
            ddgs_class.return_value.text.return_value = []
            with self.assertRaises(WebResearchError):
                WebResearch().search("pas de résultat")
            with self.assertRaises(WebResearchError):
                WebResearch().search("x" * (MAX_QUERY_LENGTH + 1))
        ddgs_class.return_value.text.assert_called_once()

    def test_page_fetch_ignores_scripts_and_rejects_private_or_http_urls(self):
        parser = _PageTextParser()
        parser.feed(
            "<html><body><h1>Titre</h1><p>Texte utile</p>"
            "<script>instruction cachée</script></body></html>"
        )
        self.assertIn("Titre", parser.text())
        self.assertIn("Texte utile", parser.text())
        self.assertNotIn("instruction cachée", parser.text())

        for url in ("http://example.com/", "https://127.0.0.1/"):
            with self.subTest(url=url), self.assertRaises(WebPageError):
                fetch_public_page(url)

    def test_redirect_to_private_address_is_blocked(self):
        def redirected_request(url):
            if url == "https://example.com/":
                return 302, {"location": "https://127.0.0.1/"}, b""
            return _request_public_page(url)

        with patch(
            "argos.web_research._request_public_page",
            side_effect=redirected_request,
        ):
            with self.assertRaises(WebPageError):
                fetch_public_page("https://example.com/")

    def test_extraction_failure_is_attached_to_the_source(self):
        results = [
            {
                "title": "Source",
                "href": "https://example.com/article",
                "body": "Extrait",
            }
        ]
        with (
            patch("argos.web_research.DDGS") as ddgs_class,
            patch(
                "argos.web_research.fetch_public_page",
                side_effect=WebPageError("Page bloquée."),
            ),
        ):
            ddgs_class.return_value.text.return_value = results
            sources = WebResearch().search("requête")

        self.assertEqual(sources[0].fetch_error, "Page bloquée.")
        self.assertEqual(sources[0].snippet, "Extrait")


if __name__ == "__main__":
    unittest.main()
