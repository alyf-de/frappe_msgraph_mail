from datetime import timedelta

import frappe
from frappe.utils import now_datetime


class GraphMailThrottle:
	def __init__(self, email_id):
		self.key = f"msgraph_mail:send_throttle:{email_id.casefold()}"

	def retry_at(self):
		state = self._state()
		if state and state["retry_at"] > now_datetime():
			return state["retry_at"]

	def defer(self, retry_after):
		# Concurrent workers must not shorten an existing mailbox cooldown.
		with frappe.cache.lock(frappe.cache.make_key(f"{self.key}:lock"), timeout=10):
			state = self._state()
			delay = retry_after or min(state.get("delay", 30) * 2, 3600)
			retry_at = now_datetime() + timedelta(seconds=delay)
			if state:
				retry_at = max(retry_at, state["retry_at"])
			frappe.cache.set_value(
				self.key,
				{"retry_at": retry_at, "delay": delay},
				expires_in_sec=max(3600, int((retry_at - now_datetime()).total_seconds()) + 3600),
			)
			return retry_at

	def _state(self):
		return frappe.cache.get_value(self.key, use_local_cache=False) or {}
