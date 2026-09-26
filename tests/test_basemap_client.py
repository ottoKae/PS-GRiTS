"""Offline checks for the API key's shared HTTP origin boundary."""

import unittest
from email.message import Message
from unittest.mock import patch
from urllib.request import Request

from psgrits.core import PlanetClient, _SafeRedirect


class PlanetClientOriginTests(unittest.TestCase):
    def test_json_authentication_requires_strict_planet_origin(self):
        client = PlanetClient("test-secret")
        with patch.object(client, "_request", side_effect=lambda request, *args, **kwargs: request) as send:
            for url in ("https://api.planet.com/test", "https://api.planet.com:443/test"):
                request = client.json("GET", url)
                self.assertEqual(request.get_header("Authorization"), "api-key test-secret")
            allowed_calls = send.call_count
            for url in ("https://api.planet.com:8443/test", "https://delivery.example/test",
                        "http://api.planet.com/test", "https://user@api.planet.com/test",
                        "https://user:password@api.planet.com/test", "https://api.planet.com:invalid/test"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    client.json("GET", url)
            self.assertEqual(send.call_count, allowed_calls)

    def test_download_authentication_is_not_sent_to_other_origins(self):
        client = PlanetClient("test-secret")
        with patch.object(client, "_request", side_effect=lambda request, *args, **kwargs: request) as send:
            for url in ("https://api.planet.com/file", "https://api.planet.com:443/file"):
                self.assertEqual(client.open_download(url).get_header("Authorization"), "api-key test-secret")
            for url in ("https://api.planet.com:8443/file", "https://delivery.example/file"):
                self.assertIsNone(client.open_download(url).get_header("Authorization"))
            allowed_calls = send.call_count
            for url in ("http://delivery.example/file", "https://user@delivery.example/file",
                        "https://user:password@api.planet.com/file", "https://delivery.example:invalid/file"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    client.open_download(url)
            self.assertEqual(send.call_count, allowed_calls)

    def test_redirect_retains_authentication_only_on_planet_https_origin(self):
        handler = _SafeRedirect()
        source = Request("https://api.planet.com/file", headers={"Authorization": "api-key test-secret"})
        source.add_unredirected_header("Authorization", "api-key test-secret")
        for url in ("https://api.planet.com/next", "https://api.planet.com:443/next"):
            redirected = handler.redirect_request(source, None, 302, "Found", Message(), url)
            self.assertEqual(redirected.get_header("Authorization"), "api-key test-secret")
        for url in ("https://delivery.example/next", "https://api.planet.com:8443/next"):
            redirected = handler.redirect_request(source, None, 302, "Found", Message(), url)
            self.assertNotIn("Authorization", redirected.headers)
            self.assertNotIn("Authorization", redirected.unredirected_hdrs)
        for url in ("http://api.planet.com/next", "http://delivery.example/next",
                    "https://user@api.planet.com/next", "https://user:password@delivery.example/next"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                handler.redirect_request(source, None, 302, "Found", Message(), url)


if __name__ == "__main__":
    unittest.main()
