import base64

from frappe.tests import UnitTestCase

from erp_ai.oauth_compat import _decode_basic


def b64(text):
	return base64.b64encode(text.encode()).decode()


class TestOAuthCompat(UnitTestCase):
	def test_decodes_client_credentials(self):
		self.assertEqual(_decode_basic(b64("abc123:s3cret")), ("abc123", "s3cret"))
		# RFC 6749 2.3.1: parts are form-urlencoded, and the secret may contain ":"
		self.assertEqual(_decode_basic(b64("a%20b:x%3Ay:z")), ("a b", "x:y:z"))

	def test_rejects_malformed_values(self):
		for value in ("not base64!", b64("no-colon"), b64(":secret-only"), ""):
			self.assertIsNone(_decode_basic(value), value)
