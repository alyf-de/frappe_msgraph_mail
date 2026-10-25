import frappe
from frappe import _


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
			# QueueBuilder asks for SMTP before dispatching through Email Queue.send.
			return None
		return super().get_smtp_server()

	def _validate_graph_oauth(self, account):
		if account.auth_method != "OAuth" or not account.connected_app:
			frappe.throw(_("Select OAuth and a Microsoft Graph Connected App on the Email Account."))
		if not account.backend_app_flow and not account.connected_user:
			frappe.throw(_("Select the Connected User for OAuth authentication."))
