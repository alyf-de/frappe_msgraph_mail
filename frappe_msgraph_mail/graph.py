import base64
import json
from urllib.parse import quote, unquote, urlparse

import frappe
import requests
from frappe import _

PULL_BATCH_SIZE = 25
GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
INBOX_DELTA_URL_SUFFIX = "/mailFolders/inbox/messages/delta"
REQUEST_TIMEOUT = (10, 30)


class GraphMailError(frappe.ValidationError):
	def __init__(self, message, uncertain=False, status_code=None):
		super().__init__(message)
		self.uncertain = uncertain
		self.status_code = status_code


class GraphMailClient:
	def __init__(self, account):
		self.mailbox_url = f"{GRAPH_BASE_URL}/users/{quote(account.email_id, safe='')}"
		self.token = account.get_access_token()
		if not self.token:
			frappe.throw(_("No OAuth access token is available. Authorize API access on the Email Account."))

	def send(self, message: bytes):
		try:
			response = requests.post(
				f"{self.mailbox_url}/sendMail",
				headers={**self._auth_headers(), "Content-Type": "text/plain"},
				data=base64.b64encode(message),
				timeout=REQUEST_TIMEOUT,
				allow_redirects=False,
			)
		except requests.RequestException:
			raise GraphMailError(
				_(
					"The Graph request failed. Check Sent Items before retrying; the email may have been accepted."
				),
				uncertain=True,
			) from None

		if response.status_code != 202:
			self._raise_http_error(response, "Mail.Send", uncertain=response.status_code >= 500)

	def get_incoming_messages(self, cursor: str | None) -> tuple[list[dict], str, bool]:
		url = self._sync_url(cursor)
		state = json.loads(cursor) if cursor else {}
		if pending := state.pop("pending", None):
			return pending["messages"], json.dumps(state), pending["has_more"]

		page = self._get_json(url)
		next_url = page.get("@odata.nextLink") or page.get("@odata.deltaLink")
		if not next_url:
			raise GraphMailError(_("Graph returned no synchronization cursor."))

		self._validate_graph_url(next_url)
		messages = self._build_messages(page.get("value", []))
		return messages, json.dumps({"version": 1, "url": next_url}), bool(page.get("@odata.nextLink"))

	def _sync_url(self, cursor: str | None) -> str:
		if not cursor:
			return f"{self.mailbox_url}{INBOX_DELTA_URL_SUFFIX}"

		try:
			state = json.loads(cursor)
		except (TypeError, json.JSONDecodeError):
			raise GraphMailError(_("Invalid Graph synchronization cursor.")) from None

		if state.get("version") != 1 or not state.get("url"):
			raise GraphMailError(
				_(
					"Unsupported Graph synchronization cursor. Clear Graph Incoming Sync Cursor and pull again."
				)
			)

		url = state["url"]
		self._validate_graph_url(url)
		return url

	def _build_messages(self, items: list) -> list[dict]:
		messages = []
		for item in items:
			if item.get("@removed"):
				continue

			message_id = item.get("id")
			if not message_id:
				continue

			messages.append(
				{
					"id": message_id,
					"seen_status": "SEEN" if item.get("isRead") else "UNSEEN",
				}
			)
		return messages

	def get_mime(self, message_id: str) -> bytes:
		url = f"{self.mailbox_url}/messages/{quote(message_id, safe='')}/$value"
		return self._get(url, headers={"Accept": "message/rfc822"}).content

	def _get_json(self, url: str) -> dict:
		return self._get(url).json()

	def _get(self, url: str, headers: dict | None = None) -> requests.Response:
		self._validate_graph_url(url)
		request_headers = self._auth_headers()
		if headers:
			request_headers.update(headers)

		try:
			response = requests.get(
				url,
				headers=request_headers,
				timeout=REQUEST_TIMEOUT,
				allow_redirects=False,
			)
		except requests.RequestException:
			raise GraphMailError(_("The Graph request for incoming email failed.")) from None

		if not response.ok:
			self._raise_http_error(response, "Mail.Read")
		return response

	def _auth_headers(self) -> dict:
		return {
			"Authorization": f"Bearer {self.token}",
			"Prefer": f'IdType="ImmutableId", odata.maxpagesize={PULL_BATCH_SIZE}',
		}

	def _raise_http_error(self, response: requests.Response, permission: str, uncertain=False):
		message = self._error_message(response.status_code, permission) or _(
			"Graph request failed (HTTP {0})."
		).format(response.status_code)
		raise GraphMailError(message, uncertain=uncertain, status_code=response.status_code)

	def _validate_graph_url(self, url: str):
		parsed = urlparse(url)
		path = unquote(parsed.path)
		is_graph_host = parsed.scheme == "https" and parsed.netloc == "graph.microsoft.com"
		is_mail_path = path.startswith("/v1.0/users/") and "/messages" in path
		if not is_graph_host or not is_mail_path:
			raise GraphMailError(_("Graph returned an unexpected email synchronization URL."))

	def _error_message(self, status_code: int, permission: str) -> str | None:
		messages = {
			401: _("Graph rejected the OAuth token (401). Authorize the Email Account again."),
			403: _("Graph denied access (403). Check {0} permission and mailbox access.").format(permission),
			410: _(
				"The Graph synchronization cursor has expired. Clear Graph Incoming Sync Cursor and pull again."
			),
			429: _("Graph rate limit reached (429). Wait before trying again."),
		}
		return messages.get(status_code)
