import os
import unittest
from unittest.mock import patch
from urllib.request import Request

from evolab import ai_gateway, egress


def allowed(url, region):
    env = {"EVOLAB_OPENAI_REGION": region} if region is not None else {}
    with patch.dict(os.environ, env, clear=False):
        if region is None:
            os.environ.pop("EVOLAB_OPENAI_REGION", None)
        try:
            egress._validate(Request(url, data=b"{}", method="POST"), "openai")
            return True
        except egress.EgressBlocked:
            return False


class OpenAIRegionTests(unittest.TestCase):
    def test_default_uses_global_host(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("EVOLAB_OPENAI_REGION", None)
            self.assertEqual(ai_gateway._endpoint("openai", "responses"), "https://api.openai.com/v1/responses")

    def test_eu_region_uses_eu_host(self):
        with patch.dict(os.environ, {"EVOLAB_OPENAI_REGION": "EU"}):
            self.assertEqual(ai_gateway._endpoint("openai", "responses"), "https://eu.api.openai.com/v1/responses")

    def test_unknown_region_is_refused(self):
        with patch.dict(os.environ, {"EVOLAB_OPENAI_REGION": "gb"}):
            with self.assertRaises(ai_gateway.GatewayRefused):
                ai_gateway._endpoint("openai", "responses")

    def test_egress_allows_only_the_configured_regional_host(self):
        with self.assertLogs("evolab.egress", level="WARNING"):
            self.assertTrue(allowed("https://eu.api.openai.com/v1/responses", "eu"))
            self.assertFalse(allowed("https://api.openai.com/v1/responses", "eu"))
            self.assertFalse(allowed("https://us.api.openai.com/v1/responses", "eu"))
            self.assertTrue(allowed("https://api.openai.com/v1/responses", None))
            self.assertFalse(allowed("https://eu.api.openai.com/v1/responses", None))
            self.assertFalse(allowed("https://eu.api.openai.com/v1/files", "eu"))


if __name__ == "__main__":
    unittest.main()
