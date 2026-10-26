import base64
import json

import frappe
from frappe import _
from frappe.utils import add_days, nowdate

from frappe_msgraph_mail.graph.receive import UNHANDLED_GRAPH_UID, GraphMailReceiver


class GraphUnhandledEmailMixin:
	@frappe.whitelist(methods=["POST"])
	def retry_msgraph_email(self) -> bool:
		# Document RPC can supply fields from the browser. Retry only the stored message.
		self.reload()
		self.check_permission("read")
		if self.uid != UNHANDLED_GRAPH_UID:
			frappe.throw(_("This is not a Microsoft Graph email."))

		account = frappe.get_doc("Email Account", self.email_account)
		account.check_permission("write")
		if not account.enable_incoming or account.get("msgraph_transport") != "Microsoft Graph":
			frappe.throw(_("Enable Microsoft Graph incoming email on this Email Account before retrying."))

		payload = json.loads(self.raw)
		if payload.get("version") != 1:
			frappe.throw(_("Unsupported Microsoft Graph email retry format."))
		message = {"id": self.message_id, "seen_status": payload["seen_status"]}
		message["initial_sync"] = payload.get("initial_sync", False)
		raw_message = (
			base64.b64decode(payload["mime"], validate=True) if payload["mime"] is not None else None
		)
		return GraphMailReceiver(account).receive_message(message, raw_message)

	@staticmethod
	def clear_old_logs(days=30):
		# Graph failures are pending work and must survive the standard log retention period.
		unhandled = frappe.qb.DocType("Unhandled Email")
		frappe.qb.from_(unhandled).delete().where(
			(unhandled.creation < add_days(nowdate(), -days))
			& (unhandled.uid.isnull() | (unhandled.uid != UNHANDLED_GRAPH_UID))
		).run()
