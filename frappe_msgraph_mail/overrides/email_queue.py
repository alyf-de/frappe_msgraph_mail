from email.parser import BytesParser
from email.policy import SMTP
from email.utils import getaddresses, parseaddr

import json

import frappe
from frappe import _
from frappe.email.doctype.email_queue import email_queue
from frappe.email.doctype.email_queue.email_queue import SendMailContext
from frappe.utils import get_datetime, now_datetime

from frappe_msgraph_mail.graph.client import GraphMailClient, GraphMailError
from frappe_msgraph_mail.graph.throttle import GraphMailThrottle


class GraphEmailQueueMixin:
	def send(self, smtp_server_instance=None, frappe_mail_client=None, force_send=False):
		if not self.can_send_now() and not force_send:
			return
		account = self.get_email_account(raise_error=True)
		if not account.uses_graph():
			return super().send(smtp_server_instance, frappe_mail_client, force_send)

		# Recheck under a row lock: OAuth refresh and the send context can commit internally.
		frappe.db.get_value("Email Queue", self.name, "name", for_update=True)
		self.reload()
		if self.msgraph_delivery_uncertain:
			self.update_status(status="Error", commit=True)
			frappe.throw(_("Check Sent Items. Use Retry Sending only if this email was not delivered."))
		if not self.can_send_now() and not force_send:
			return
		if self.send_after and get_datetime(self.send_after) > now_datetime():
			return
		if retry_at := GraphMailThrottle(account.email_id).retry_at():
			self._defer_graph_send(retry_at)
			return

		with GraphSendMailContext(self) as context:
			context.email_account_doc = account
			batches = self._graph_recipient_batches()
			client = None
			for recipients in batches:
				message = self._build_graph_message(context, recipients)
				if not frappe.in_test or frappe.flags.testing_email:
					client = client or GraphMailClient(account)
					if context.defer_if_throttled():
						return
					self._send_graph_message(client, message)
				else:
					frappe.flags.sent_mail = message
				for recipient in recipients:
					recipient.update_db(status="Sent")
					recipient.status = "Sent"
				context.sent_to_atleast_one_recipient = True
				self.msgraph_delivery_uncertain = 0
				self.update_db(msgraph_delivery_uncertain=0, commit=True)

	def _defer_graph_send(self, retry_at, error=None):
		self.update_status(
			status="Partially Sent" if any(row.is_mail_sent() for row in self.recipients) else "Not Sent",
			send_after=retry_at,
			error=error,
			commit=True,
		)

	def _graph_recipient_batches(self):
		recipients = [row for row in self.recipients if not row.is_mail_sent()]
		if self.show_as_bcc is None:
			frappe.throw(
				_("Recreate this email queue entry so its To, Cc and Bcc recipients can be preserved.")
			)
		# email_read_tracker_url is not an Email Queue field; core reads it the same way.
		personalized = "<!--unsubscribe_url-->" in self.message or self.get("email_read_tracker_url")
		if self.expose_recipients == "header" and not personalized:
			return [recipients] if recipients else []
		# Graph uses MIME headers as its envelope; personalized messages need one recipient.
		return [[recipient] for recipient in recipients]

	def _build_graph_message(self, context, recipients):
		message = BytesParser(policy=SMTP).parsebytes(context.build_message(recipients[0].recipient))
		cc = {address.casefold() for _, address in getaddresses([self.show_as_cc or ""])}
		bcc = {address.casefold() for _, address in getaddresses([self.show_as_bcc or ""])}
		addresses = {"To": [], "Cc": [], "Bcc": []}
		for recipient in recipients:
			address = parseaddr(recipient.recipient)[1].casefold()
			header = "Bcc" if address in bcc else "Cc" if address in cc else "To"
			addresses[header].append(recipient.recipient)
		for header, values in addresses.items():
			del message[header]
			if values:
				message[header] = ", ".join(values)
		return message.as_bytes()

	def _send_graph_message(self, client, message):
		# Persist before POST so a lost response cannot cause an automatic duplicate send.
		self.msgraph_delivery_uncertain = 1
		self.update_db(msgraph_delivery_uncertain=1, commit=True)
		try:
			client.send(message)
		except GraphMailError as error:
			if not error.uncertain:
				self.msgraph_delivery_uncertain = 0
				self.update_db(msgraph_delivery_uncertain=0, commit=True)
			raise


class GraphSendMailContext(SendMailContext):
	def __enter__(self):
		self.deferred_until = None
		return super().__enter__()

	def defer_if_throttled(self):
		self.deferred_until = GraphMailThrottle(self.email_account_doc.email_id).retry_at()
		return bool(self.deferred_until)

	def get_receivers_str(self):
		if self.queue_doc.expose_recipients != "footer":
			return ""
		bcc = {address.casefold() for _, address in getaddresses([self.queue_doc.show_as_bcc or ""])}
		to = [address for address in self.queue_doc.to if parseaddr(address)[1].casefold() not in bcc]
		message = f"This email was sent to {', '.join(to)}"
		if self.queue_doc.cc:
			message += f" and copied to {', '.join(self.queue_doc.cc)}"
		return message

	def __exit__(self, exc_type, exc_val, exc_tb):
		if not exc_type and self.deferred_until:
			self.queue_doc._defer_graph_send(self.deferred_until)
			return
		if exc_type and self.queue_doc.msgraph_delivery_uncertain:
			self.queue_doc.update_status(status="Error", error=str(exc_val), commit=True)
			self.notify_failed_email()
			return
		if isinstance(exc_val, GraphMailError) and exc_val.status_code == 429:
			retry_at = GraphMailThrottle(self.email_account_doc.email_id).defer(exc_val.retry_after)
			self.queue_doc._defer_graph_send(retry_at, error=str(exc_val))
			return True
		return super().__exit__(exc_type, exc_val, exc_tb)


@frappe.whitelist()
def retry_sending(queues: str | list[str]):
	if isinstance(queues, str):
		queues = json.loads(queues)

	email_queue.retry_sending(queues)
	# Users cannot edit Email Queue, so Retry Sending confirms that an uncertain email was not delivered.
	frappe.db.set_value(
		"Email Queue",
		{"name": ("in", queues), "status": "Not Sent"},
		"msgraph_delivery_uncertain",
		0,
	)
