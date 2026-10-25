import base64
from urllib.parse import quote

import frappe
import requests
from frappe import _


class GraphMailError(frappe.ValidationError):
	def __init__(self, message, uncertain=False):
		super().__init__(message)
		self.uncertain = uncertain


class GraphMailClient:
	def __init__(self, account):
		self.url = f"https://graph.microsoft.com/v1.0/users/{quote(account.email_id, safe='')}/sendMail"
		self.token = account.get_access_token()
		if not self.token:
			frappe.throw(_("No OAuth access token is available. Authorize API access on the Email Account."))

	def send(self, message: bytes):
		try:
			response = requests.post(
				self.url,
				headers={"Authorization": f"Bearer {self.token}", "Content-Type": "text/plain"},
				data=base64.b64encode(message),
				timeout=(10, 30),
				allow_redirects=False,
			)
		except requests.RequestException:
			raise GraphMailError(
				_("The Graph request failed. Check Sent Items before retrying; the email may have been accepted."),
				uncertain=True,
			) from None

		if response.status_code != 202:
			messages = {
				401: _("Graph rejected the OAuth token (401). Check Graph scopes and authorize again."),
				403: _("Graph denied access (403). Check Mail.Send permission and mailbox access."),
				429: _("Graph rate limit reached (429). Wait before trying again."),
			}
			raise GraphMailError(
				messages.get(response.status_code)
				or _("Graph did not confirm acceptance (HTTP {0}). Check the mailbox and Sent Items.").format(
					response.status_code
				),
				uncertain=response.status_code >= 500,
			)
