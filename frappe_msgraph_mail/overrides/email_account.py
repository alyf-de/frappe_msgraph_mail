import frappe
from frappe import _
from frappe.email.doctype.email_account.email_account import pull_from_email_account
from frappe.email.receive import InboundMail
from frappe.utils.background_jobs import enqueue, get_jobs

from frappe_msgraph_mail.graph import GraphMailClient


class GraphEmailAccountMixin:
	def validate(self):
		if self._uses_graph():
			self.auth_method = "OAuth"
			self.use_imap = 0
			self._validate_graph_oauth(self)
		return super().validate()

	def validate_smtp_conn(self):
		if self._uses_graph_for_outgoing():
			return self._validate_graph_oauth(self)
		return super().validate_smtp_conn()

	def get_smtp_server(self):
		if self._uses_graph_for_outgoing():
			# QueueBuilder asks for SMTP before dispatching through Email Queue.send.
			return None
		return super().get_smtp_server()

	def get_incoming_server(self, in_receive=False, email_sync_rule="UNSEEN"):
		if self._uses_graph_for_incoming():
			# Email Account.validate() checks this before Graph get_inbound_mails() takes over.
			return None
		return super().get_incoming_server(in_receive, email_sync_rule)

	def receive(self):
		if not self._uses_graph_for_incoming():
			return super().receive()

		self._msgraph_pending_cursor = None
		result = super().receive()
		if self._msgraph_pending_cursor:
			self.db_set("msgraph_incoming_cursor", self._msgraph_pending_cursor, update_modified=False)
		return result

	def get_inbound_mails(self) -> list[InboundMail]:
		if not self._uses_graph_for_incoming():
			return super().get_inbound_mails()

		messages, cursor = GraphMailClient(self).get_incoming_messages(self.msgraph_incoming_cursor)
		self._msgraph_pending_cursor = cursor
		return [
			InboundMail(message["raw_message"], self, uid=-1, seen_status=message["seen_status"])
			for message in messages
			if self.email_sync_option != "UNSEEN" or message["seen_status"] != "SEEN"
		]

	def _validate_graph_oauth(self, account):
		if account.auth_method != "OAuth" or not account.connected_app:
			frappe.throw(_("Select OAuth and a Microsoft Graph Connected App on the Email Account."))
		if not account.backend_app_flow and not account.connected_user:
			frappe.throw(_("Select the Connected User for OAuth authentication."))

	def _uses_graph(self):
		return self.get("msgraph_transport") == "Microsoft Graph"

	def _uses_graph_for_outgoing(self):
		return self.enable_outgoing and self._uses_graph()

	def _uses_graph_for_incoming(self):
		return self.enable_incoming and self._uses_graph()


@frappe.whitelist()
def pull_emails(email_account: str) -> None:
	frappe.has_permission("Email Account", "read", throw=True)

	job_name = f"pull_from_email_account|{email_account}"
	queued_jobs = get_jobs(site=frappe.local.site, key="job_name")[frappe.local.site]
	if job_name in queued_jobs:
		frappe.msgprint(_("Emails are already being pulled from this account."))
		return

	account = frappe.get_doc("Email Account", email_account)
	if account.enable_incoming and account.get("msgraph_transport") == "Microsoft Graph":
		enqueue(
			pull_from_email_account,
			"short",
			event="all",
			job_name=job_name,
			email_account=email_account,
		)
		return

	pull_from_email_account(email_account)
