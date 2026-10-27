import base64
import json
from time import monotonic

import frappe
from frappe.email.receive import InboundMail, SentEmailInInboxError
from rq.timeouts import JobTimeoutException

from frappe_msgraph_mail.graph.client import GraphMailClient, GraphMailError

UNHANDLED_GRAPH_UID = "Microsoft Graph"
RECEIVE_TIME_BUDGET = 60
RECEIVE_LOCK_TIMEOUT = 360


def continue_receive(email_account: str):
	account = frappe.get_doc("Email Account", email_account)
	if account.enable_incoming and account.get("msgraph_transport") == "Microsoft Graph":
		GraphMailReceiver(account).receive()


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
		lock = frappe.cache.lock(
			frappe.cache.make_key(f"msgraph_receive:{self.account.name}"), timeout=RECEIVE_LOCK_TIMEOUT
		)
		if not lock.acquire(blocking=False):
			return
		try:
			# Discard the snapshot from loading the account before acquiring the lock.
			frappe.db.commit()
			self.account.reload()
			has_more = self._receive_pages()
		except GraphMailError as error:
			if error.status_code in (401, 403):
				# Core disables the account and notifies System Managers after repeated failures.
				self.account.handle_incoming_connect_error(description=str(error))
			raise
		finally:
			lock.release()

		self.account.set_failed_attempts_count(0)

		if has_more:
			frappe.enqueue(
				continue_receive,
				queue="short",
				enqueue_after_commit=True,
				job_name=f"pull_from_email_account|{self.account.name}",
				email_account=self.account.name,
			)

	def _receive_pages(self):
		deadline = monotonic() + RECEIVE_TIME_BUDGET
		cursor = self.account.msgraph_incoming_cursor
		while True:
			messages, cursor, has_more = self.client.get_incoming_messages(cursor)
			pending = self._receive_page(messages, deadline)
			if pending:
				state = json.loads(cursor)
				state["pending"] = {"messages": pending, "has_more": has_more}
				cursor = json.dumps(state)
				has_more = True
			self.account.db_set("msgraph_incoming_cursor", cursor, update_modified=False)
			frappe.db.commit()
			if not has_more or monotonic() >= deadline:
				return has_more

	def _receive_page(self, messages, deadline):
		received_ids = self._received_message_ids(messages)
		for index, message in enumerate(messages):
			is_wanted = self.account.email_sync_option != "UNSEEN" or message["seen_status"] != "SEEN"
			# Delta also reports read/flag changes; skip the MIME download for known emails.
			is_received = message.get("internet_message_id") in received_ids
			if is_wanted and not is_received:
				self.receive_message(message)
				# Each message must be processed or durably stored before advancing the page.
				frappe.db.commit()

			if monotonic() >= deadline:
				return messages[index + 1 :]
		return []

	def _received_message_ids(self, messages) -> set[str]:
		message_ids = [
			message["internet_message_id"] for message in messages if "internet_message_id" in message
		]
		if not message_ids:
			return set()

		return set(
			frappe.get_all(
				"Communication",
				filters={
					"email_account": self.account.name,
					"sent_or_received": "Received",
					"message_id": ("in", message_ids),
				},
				pluck="message_id",
			)
		)

	def receive_message(self, message: dict, raw_message: bytes | None = None) -> bool:
		try:
			if raw_message is None:
				raw_message = self.client.get_mime(message["id"])
			self._process(
				raw_message, message["seen_status"], initial_sync=message.get("initial_sync", False)
			)
		except SentEmailInInboxError:
			frappe.db.rollback()
		except JobTimeoutException:
			raise
		except Exception as error:
			# Keep the cursor so the next run retries instead of parking every message as unhandled.
			if isinstance(error, GraphMailError) and error.affects_mailbox:
				raise
			reason = frappe.get_traceback()
			frappe.db.rollback()
			failure = self._store_failure(message, raw_message, reason)
			frappe.log_error(
				title="Microsoft Graph email could not be processed",
				message=reason,
				reference_doctype="Unhandled Email",
				reference_name=failure.name,
			)
			return False

		frappe.db.delete("Unhandled Email", self._failure_filters(message))
		return True

	def _process(self, raw_message: bytes, seen_status: str, initial_sync: bool = False):
		mail_class = InitialSyncMail if initial_sync else InboundMail
		mail = mail_class(raw_message, self.account, uid=-1, seen_status=seen_status)
		communication = mail.process()
		if not initial_sync and communication and mail.flags.is_new_communication:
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
				"initial_sync": message.get("initial_sync", False),
				"mime": mime,
			}
		)
		failure.save(ignore_permissions=True)
		return failure

	def _failure_filters(self, message: dict) -> dict:
		return {
			"email_account": self.account.name,
			"uid": UNHANDLED_GRAPH_UID,
			"message_id": message["id"],
		}


class InitialSyncMail(InboundMail):
	"""Store the first import without creating or updating business documents."""

	def reference_document(self):
		return None

	def _create_reference_document(self, doctype):
		return None

	def is_notification(self):
		# Suppress unread notifications for the historical import.
		return True
