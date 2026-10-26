import base64
import json

import frappe
from frappe.email.receive import InboundMail, SentEmailInInboxError

from frappe_msgraph_mail.graph import GraphMailClient

UNHANDLED_GRAPH_UID = "Microsoft Graph"


class GraphMailReceiver:
	def __init__(self, account):
		self.account = account
		self._client = None

	@property
	def client(self):
		if self._client is None:
			self._client = GraphMailClient(self.account)
		return self._client

	def receive(self):
		messages, cursor = self.client.get_incoming_messages(self.account.msgraph_incoming_cursor)
		for message in messages:
			if self.account.email_sync_option == "UNSEEN" and message["seen_status"] == "SEEN":
				continue

			self.receive_message(message)
			# Each message must be processed or durably stored before advancing the page.
			frappe.db.commit()

		self.account.db_set("msgraph_incoming_cursor", cursor, update_modified=False)

	def receive_message(self, message: dict, raw_message: bytes | None = None) -> bool:
		try:
			if raw_message is None:
				raw_message = self.client.get_mime(message["id"])
			self._process(raw_message, message["seen_status"])
		except SentEmailInInboxError:
			frappe.db.rollback()
		except Exception:
			reason = frappe.get_traceback()
			frappe.db.rollback()
			self._store_failure(message, raw_message, reason)
			return False

		frappe.db.delete("Unhandled Email", self._failure_filters(message))
		return True

	def _process(self, raw_message: bytes, seen_status: str):
		mail = InboundMail(raw_message, self.account, uid=-1, seen_status=seen_status)
		communication = mail.process()
		if communication and mail.flags.is_new_communication:
			if self.account.enable_auto_reply:
				self.account.send_auto_reply(communication, mail)
			communication.send_email(is_inbound_mail_communcation=True)

	def _store_failure(self, message: dict, raw_message: bytes | None, reason: str):
		filters = self._failure_filters(message)
		name = frappe.db.get_value("Unhandled Email", filters)
		failure = (
			frappe.get_doc("Unhandled Email", name)
			if name
			else frappe.get_doc({"doctype": "Unhandled Email", **filters})
		)
		failure.reason = reason
		# Preserve MIME bytes exactly, including invalid encodings and binary attachments.
		mime = base64.b64encode(raw_message).decode("ascii") if raw_message is not None else None
		if name and raw_message is None:
			mime = json.loads(failure.raw)["mime"]
		failure.raw = json.dumps(
			{
				"version": 1,
				"seen_status": message["seen_status"],
				"mime": mime,
			}
		)
		failure.save(ignore_permissions=True)

	def _failure_filters(self, message: dict) -> dict:
		return {
			"email_account": self.account.name,
			"uid": UNHANDLED_GRAPH_UID,
			"message_id": message["id"],
		}
