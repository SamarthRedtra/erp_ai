"""Make Frappe's OAuth token endpoint accept client_secret_basic.

Frappe advertises ``client_secret_basic`` in /.well-known/oauth-authorization-server, but its request
auth (frappe.auth.validate_auth) reads every ``Authorization: Basic`` header as an API key:secret pair
and rejects the request before the token endpoint runs. OAuth clients that follow the advertised
metadata (for example a claude.ai custom connector registered with a client secret) then fail at the
last step of sign-in.

This before_request hook runs before validate_auth. Only on the token and revocation endpoints, and
only when the Basic credentials are a real OAuth Client's ID and secret, it moves them into the form
body (client_secret_post, which Frappe handles) and removes the header. API-key logins are untouched.
"""

import base64
import binascii
import hmac
from urllib.parse import unquote_plus

import frappe
from werkzeug.datastructures import ImmutableMultiDict, MultiDict

OAUTH_CLIENT_ENDPOINTS = {
	"/api/method/frappe.integrations.oauth2.get_token",
	"/api/method/frappe.integrations.oauth2.revoke_token",
}


def accept_client_secret_basic():
	request = getattr(frappe.local, "request", None)
	if not request or request.method != "POST" or request.path not in OAUTH_CLIENT_ENDPOINTS:
		return

	scheme, _, value = (request.headers.get("Authorization") or "").partition(" ")
	if scheme.lower() != "basic" or not value:
		return
	credentials = _decode_basic(value.strip())
	if not credentials:
		return
	client_id, client_secret = credentials

	stored = frappe.db.get_value("OAuth Client", client_id, "client_secret")
	if not stored or not hmac.compare_digest(stored, client_secret):
		return  # not an OAuth client (or wrong secret): leave the header for normal auth to judge

	form = MultiDict(request.form)
	form["client_id"] = client_id
	form["client_secret"] = client_secret
	request.__dict__["form"] = ImmutableMultiDict(form)  # werkzeug caches .form; get_token reads it
	frappe.form_dict.client_id = client_id
	frappe.form_dict.client_secret = client_secret
	request.environ.pop("HTTP_AUTHORIZATION", None)  # request.headers is a live view of environ


def _decode_basic(value):
	try:
		decoded = base64.b64decode(value, validate=True).decode()
	except (binascii.Error, UnicodeDecodeError, ValueError):
		return None
	client_id, sep, client_secret = decoded.partition(":")
	if not sep or not client_id:
		return None
	# RFC 6749 section 2.3.1: both parts are form-urlencoded before base64
	return unquote_plus(client_id), unquote_plus(client_secret)
