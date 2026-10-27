import base64
import json
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from math import ceil
from urllib.parse import quote, unquote, urlencode, urlparse

import frappe
import requests
from frappe import _
from frappe.utils import get_string_between

PULL_BATCH_SIZE = 25
GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
INBOX_DELTA_URL_SUFFIX = "/mailFolders/inbox/messages/delta"
REQUEST_TIMEOUT = (10, 30)
# Graph rejects sendMail requests over 4 MB; the base64 body leaves about 3 MB for the MIME message.
MAX_SEND_BODY_SIZE = 4 * 1024 * 1024


class GraphMailError(frappe.ValidationError):
	def __init__(self, message, uncertain=False, status_code=None, retry_after=None):
		super().__init__(message)
		self.uncertain = uncertain
		self.status_code = status_code
		self.retry_after = retry_after

	@property
	def affects_mailbox(self) -> bool:
		"""Network, auth, throttling and server errors hit every message, not just this one."""
		return self.status_code is None or self.status_code in (401, 403, 429) or self.status_code >= 500


class GraphMailClient:
	def __init__(self, account):
		self.account = account
		self.mailbox_url = f"{GRAPH_BASE_URL}/users/{quote(account.email_id, safe='')}"
		self.token = account.get_access_token()
		if not self.token:
			raise GraphMailError(
				_("No OAuth access token is available. Authorize API access on the Email Account."),
				status_code=401,
			)

	def send(self, message: bytes):
		body = base64.b64encode(message)
		if len(body) > MAX_SEND_BODY_SIZE:
			raise GraphMailError(
				_("The email is too large for Microsoft Graph ({0} MB, about 3 MB allowed).").format(
					round(len(message) / 1024 / 1024, 1)
				)
			)

		try:
			response = requests.post(
				f"{self.mailbox_url}/sendMail",
				headers={**self._auth_headers(), "Content-Type": "text/plain"},
				data=body,
				timeout=REQUEST_TIMEOUT,
				allow_redirects=False,
			)
		except requests.ConnectTimeout:
			# The connection was never established, so Graph cannot have received the email.
			raise GraphMailError(_("Could not connect to Microsoft Graph.")) from None
		except requests.RequestException:
			raise GraphMailError(
				_(
					"The Graph request failed. Check Sent Items before using Retry Sending; the email may have been accepted."
				),
				uncertain=True,
			) from None

		if response.status_code != 202:
			self._raise_http_error(response, "Mail.Send", uncertain=response.status_code >= 500)

	def get_incoming_messages(self, cursor: str | None) -> tuple[list[dict], str, bool]:
		url = self._sync_url(cursor)
		state = json.loads(cursor) if cursor else self._initial_sync_state()
		if pending := state.pop("pending", None):
			return pending["messages"], json.dumps(state), pending["has_more"]

		page = self._get_json(url)
		next_url = page.get("@odata.nextLink") or page.get("@odata.deltaLink")
		if not next_url:
			raise GraphMailError(_("Graph returned no synchronization cursor."))

		self._validate_graph_url(next_url)
		messages = self._build_messages(page.get("value", []), state.get("received_after"))
		if "initial_sync" in state:
			messages = self._limit_initial_messages(messages, state["initial_sync"])
		else:
			messages = [message for message in messages if not message.get("initial_sync")]
		has_more = bool(page.get("@odata.nextLink"))
		if not has_more:
			state.pop("initial_sync", None)
		state.update(version=1, url=next_url)
		return messages, json.dumps(state), has_more

	def _initial_sync_state(self) -> dict:
		try:
			value = self.account.initial_sync_count
			count = int(100 if value in (None, "") else value)
			if count < 0:
				raise ValueError
		except (TypeError, ValueError):
			raise GraphMailError(_("Initial Sync Count must be a non-negative integer.")) from None
		return {
			"received_after": datetime.now(UTC).isoformat(),
			"initial_sync": {
				"remaining": count,
				"unseen_only": self.account.email_sync_option == "UNSEEN",
				"message_ids": [],
			},
		}

	def _limit_initial_messages(self, messages: list[dict], initial: dict) -> list[dict]:
		selected = []
		for message in messages:
			if initial["unseen_only"] and message["seen_status"] == "SEEN":
				continue
			if not message.get("initial_sync"):
				selected.append(message)
				continue
			if not initial["remaining"]:
				continue
			if message["id"] in initial["message_ids"]:
				continue
			selected.append(message)
			initial["message_ids"].append(message["id"])
			initial["remaining"] -= 1
		return selected

	def _sync_url(self, cursor: str | None) -> str:
		if not cursor:
			query = urlencode(
				{
					"$orderby": "receivedDateTime desc",
					"$select": "id,isRead,receivedDateTime,internetMessageId",
				}
			)
			return f"{self.mailbox_url}{INBOX_DELTA_URL_SUFFIX}?{query}"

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

	def _build_messages(self, items: list, received_after: str | None = None) -> list[dict]:
		messages = []
		cutoff = datetime.fromisoformat(received_after) if received_after else None
		for item in items:
			if "@removed" in item:
				continue

			message_id = item.get("id")
			if not message_id:
				continue

			message = {"id": message_id, "seen_status": "SEEN" if item.get("isRead") else "UNSEEN"}
			# Delta links created before internetMessageId was selected do not return it.
			if internet_message_id := item.get("internetMessageId"):
				message["internet_message_id"] = get_string_between("<", internet_message_id, ">")
			if cutoff:
				if not item.get("receivedDateTime"):
					raise GraphMailError(_("Graph returned a message without its received date."))
				if datetime.fromisoformat(item["receivedDateTime"]) < cutoff:
					message["initial_sync"] = True
			messages.append(message)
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
		raise GraphMailError(
			message,
			uncertain=uncertain,
			status_code=response.status_code,
			retry_after=self._retry_after(response) if response.status_code == 429 else None,
		)

	def _retry_after(self, response: requests.Response) -> int | None:
		value = response.headers.get("Retry-After")
		if not value:
			return None
		try:
			seconds = int(value)
			return max(1, seconds) if seconds >= 0 else None
		except ValueError:
			try:
				retry_at = parsedate_to_datetime(value)
				return max(1, ceil((retry_at - datetime.now(UTC)).total_seconds()))
			except (TypeError, ValueError, OverflowError):
				return None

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
