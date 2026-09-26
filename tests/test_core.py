import io
import unittest
from urllib.error import HTTPError, URLError
from unittest.mock import Mock, patch

from psgrits.core import API, PlanetAPIError, PlanetClient


class PlanetRetryTest(unittest.TestCase):
    def test_unknown_post_is_sent_once_but_get_remains_retryable(self):
        for method in ("POST", "GET"):
            for failure in ("connection", 503, 429):
                with self.subTest(method=method, failure=failure):
                    client = PlanetClient("offline-fixture")
                    url = API + "/compute/ops/orders/v2"
                    error = (URLError("accepted before connection loss") if failure == "connection"
                             else HTTPError(url, failure, "unavailable", {}, io.BytesIO(b"{}")))
                    client.opener = Mock()
                    client.opener.open.side_effect = [error, io.BytesIO(b'{"id":"second"}')]
                    with patch("psgrits.core.time.sleep") as sleep:
                        if method == "POST":
                            with self.assertRaises((PlanetAPIError, RuntimeError)):
                                client.json(method, url, {"name": "same-name"})
                            self.assertEqual(client.opener.open.call_count, 1)
                            sleep.assert_not_called()
                        else:
                            self.assertEqual(client.json(method, url)["id"], "second")
                            self.assertEqual(client.opener.open.call_count, 2)
                            sleep.assert_called_once()


if __name__ == "__main__":
    unittest.main()
