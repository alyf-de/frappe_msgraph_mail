from urllib.parse import quote

import frappe
import requests
from frappe import _
from frappe.utils import validate_email_address


class GraphEmailAccountMixin:
	def validate(self):
		if self.enable_outgoing and self.get("msgraph_transport") == "Microsoft Graph":
			self.auth_method = "OAuth"
			self._validate_graph_oauth(self)
		return super().validate()

	def validate_smtp_conn(self):
		if self.get("msgraph_transport") == "Microsoft Graph":
			return self._validate_graph_oauth(self)
		return super().validate_smtp_conn()

	def get_smtp_server(self):
		if self.get("msgraph_transport") == "Microsoft Graph":
			frappe.throw(_("Microsoft Graph does not use an SMTP server."))
		return super().get_smtp_server()

	@frappe.whitelist(methods=["POST"])
	def send_graph_test_email(self, recipient: str, subject: str, message: str):
		frappe.only_for("System Manager")
		# Document RPC can contain unsaved fields. Use the stored OAuth configuration.
		account = frappe.get_doc("Email Account", self.name)
		account.check_permission("write")
		self._validate_graph_test_account(account)
		recipient = self._validate_graph_test_address(recipient)
		mailbox = self._validate_graph_test_address(account.email_id)
		if not subject.strip() or not message.strip():
			frappe.throw(_("Subject and message are required."))

		token = account.get_access_token()
		if not token:
			frappe.throw(_("No OAuth access token is available. Authorize API access on the Email Account."))

		try:
			response = requests.post(
				f"https://graph.microsoft.com/v1.0/users/{quote(mailbox, safe='')}/sendMail",
				headers={"Authorization": f"Bearer {token}"},
				json={
					"message": {
						"subject": subject,
						"body": {"contentType": "Text", "content": message},
						"toRecipients": [{"emailAddress": {"address": recipient}}],
					},
				},
				timeout=(10, 30),
				allow_redirects=False,
			)
		except requests.RequestException:
			frappe.throw(
				_(
					"The Graph request failed. The email may already have been accepted. "
					"Check Sent Items and the recipient mailbox before sending again."
				)
			)

		if response.status_code != 202:
			self._raise_graph_test_error(response.status_code)

		return {"status": "accepted"}

	def _validate_graph_test_account(self, account):
		if getattr(account, "msgraph_transport", None) != "Microsoft Graph" or not account.enable_outgoing:
			frappe.throw(_("Enable Outgoing and select Microsoft Graph before sending a Graph test email."))
		self._validate_graph_oauth(account)

	def _validate_graph_oauth(self, account):
		if account.auth_method != "OAuth" or not account.connected_app:
			frappe.throw(_("Select OAuth and a Microsoft Graph Connected App on the Email Account."))
		if not account.backend_app_flow and not account.connected_user:
			frappe.throw(_("Select the Connected User for OAuth authentication."))

	def _validate_graph_test_address(self, address):
		address = (address or "").strip()
		validated = validate_email_address(address, throw=True)
		if not validated or validated != address or "," in validated:
			frappe.throw(_("Enter exactly one email address without a display name."))
		return validated

	def _raise_graph_test_error(self, status_code):
		if status_code == 401:
			frappe.throw(_("Graph rejected the OAuth token (401). Check Graph scopes and authorize again."))
		if status_code == 403:
			frappe.throw(_("Graph denied access (403). Check Mail.Send permission and mailbox access."))
		if status_code == 429:
			frappe.throw(_("Graph rate limit reached (429). Wait before trying again."))
		frappe.throw(
			_(
				"Graph did not confirm acceptance (HTTP {0}). "
				"Check the mailbox UPN and Sent Items before sending again."
			).format(status_code)
		)
