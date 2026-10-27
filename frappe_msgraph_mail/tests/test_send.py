from datetime import datetime, timedelta
from unittest.mock import MagicMock, Mock, patch

import requests
from frappe.tests import UnitTestCase

from frappe_msgraph_mail.graph.client import GraphMailError
from frappe_msgraph_mail.graph.throttle import GraphMailThrottle
from frappe_msgraph_mail.overrides.email_queue import GraphEmailQueueMixin, GraphSendMailContext


class QueueStub(GraphEmailQueueMixin):
	pass


class TestGraphSend(UnitTestCase):
	def setUp(self):
		self.now = datetime(2026, 10, 26, 12)
		self.enterContext(
			patch("frappe_msgraph_mail.graph.throttle.now_datetime", side_effect=lambda: self.now)
		)
		self.enterContext(
			patch("frappe_msgraph_mail.overrides.email_queue.now_datetime", side_effect=lambda: self.now)
		)
		self.enterContext(patch("frappe_msgraph_mail.overrides.email_queue.frappe.db", new=Mock()))
		self.enterContext(patch("frappe_msgraph_mail.overrides.email_queue.frappe.in_test", False))
		self.enterContext(
			patch("frappe.email.doctype.email_queue.email_queue.get_email_retry_limit", return_value=3)
		)
		self.notify = self.enterContext(patch.object(GraphSendMailContext, "notify_failed_email"))
		self.cache = self.enterContext(
			patch("frappe_msgraph_mail.graph.throttle.frappe.cache", new=MagicMock())
		)
		self.state = {}
		self.cache.get_value.side_effect = lambda key, **kwargs: self.state.get(key)
		self.cache.set_value.side_effect = lambda key, value, **kwargs: self.state.update({key: value})
		self.post = self.enterContext(patch("frappe_msgraph_mail.graph.client.requests.post"))
		self.account = Mock(email_id="sender@example.com")
		self.account.get.return_value = "Microsoft Graph"
		self.account.get_access_token.return_value = "access-token"

	def test_throttling_does_not_exhaust_delivery_retries(self):
		queue = self.queue()
		queue.retry = 3
		self.post.return_value = self.response(429, "120")

		queue.send()

		self.assertEqual(queue.status, "Not Sent")
		self.assertEqual(queue.retry, 3)
		self.assertEqual(queue.send_after, self.now + timedelta(seconds=120))
		self.assertEqual(queue.msgraph_delivery_uncertain, 0)
		self.assertFalse(queue.recipients[0].is_mail_sent())
		self.notify.assert_not_called()

	def test_eight_queued_mails_wait_for_mailbox_and_then_send(self):
		queues = [self.queue() for _ in range(8)]
		self.post.return_value = self.response(429, "120")
		for queue in queues:
			queue.send()
		self.post.assert_called_once()
		self.assertTrue(all(queue.status == "Not Sent" for queue in queues))
		self.assertTrue(all(queue.send_after == self.now + timedelta(seconds=120) for queue in queues))

		self.now += timedelta(seconds=119)
		for queue in queues:
			queue.send(force_send=True)
		self.post.assert_called_once()

		self.now += timedelta(seconds=1)
		self.post.return_value = self.response(202)
		for queue in queues:
			queue.send()
		self.assertEqual(self.post.call_count, 9)
		self.assertTrue(all(queue.status == "Sent" for queue in queues))
		self.assertTrue(all(queue.retry == 0 for queue in queues))

	def test_partial_delivery_resumes_only_unsent_recipients(self):
		queue = self.queue("one@example.com", "two@example.com", "three@example.com")
		self.post.side_effect = [self.response(202), self.response(429, "60")]
		queue.send()
		self.assertEqual(queue.status, "Partially Sent")
		self.assertEqual([row.status for row in queue.recipients], ["Sent", "Not Sent", "Not Sent"])
		self.now += timedelta(seconds=60)
		self.post.side_effect = None
		self.post.return_value = self.response(202)
		queue.send()
		self.assertEqual(queue.status, "Sent")
		self.assertEqual(self.post.call_count, 4)
		self.assertEqual(
			[call.args[1][0].recipient for call in queue._build_graph_message.call_args_list],
			["one@example.com", "two@example.com", "two@example.com", "three@example.com"],
		)

	def test_missing_retry_after_uses_exponential_backoff(self):
		queue = self.queue()
		self.post.return_value = self.response(429)
		for delay in (60, 120, 240, 480, 960, 1920, 3600, 3600):
			queue.send()
			self.assertEqual(queue.send_after, self.now + timedelta(seconds=delay))
			self.assertEqual(queue.retry, 0)
			self.now = queue.send_after

	def test_other_mailbox_can_send_during_cooldown(self):
		self.post.return_value = self.response(429, "120")
		self.queue().send()
		self.account.email_id = "other@example.com"
		self.post.return_value = self.response(202)
		queue = self.queue()
		queue.send()
		self.assertEqual(queue.status, "Sent")

	def test_concurrent_throttle_responses_do_not_shorten_cooldown(self):
		throttle = GraphMailThrottle(self.account.email_id)
		deadline = throttle.defer(120)
		self.now += timedelta(seconds=1)
		self.assertEqual(throttle.defer(10), deadline)
		self.assertEqual(GraphMailThrottle(self.account.email_id.upper()).retry_at(), deadline)
		self.cache.get_value.assert_called_with(throttle.key, use_local_cache=False)

	def test_concurrent_worker_cooldown_stops_remaining_recipients(self):
		queue = self.queue("one@example.com", "two@example.com")

		def send_first_recipient(*args, **kwargs):
			GraphMailThrottle(self.account.email_id).defer(120)
			return self.response(202)

		self.post.side_effect = send_first_recipient
		queue.send()

		self.post.assert_called_once()
		self.assertEqual(queue.status, "Partially Sent")
		self.assertEqual(queue.send_after, self.now + timedelta(seconds=120))
		self.assertEqual([row.status for row in queue.recipients], ["Sent", "Not Sent"])
		self.assertEqual(queue.msgraph_delivery_uncertain, 0)
		self.assertEqual(queue.retry, 0)

	def test_permanent_error_keeps_normal_retry_handling(self):
		queue = self.queue()
		self.post.return_value = self.response(403)
		with self.assertRaises(GraphMailError):
			queue.send()
		self.assertEqual(queue.retry, 1)
		self.assertIsNone(queue.send_after)
		self.cache.set_value.assert_not_called()

	def test_connect_timeout_keeps_normal_retry_handling(self):
		queue = self.queue()
		self.post.side_effect = requests.ConnectTimeout()

		with self.assertRaises(GraphMailError):
			queue.send()

		self.assertEqual(queue.msgraph_delivery_uncertain, 0)
		self.assertEqual(queue.status, "Not Sent")
		self.assertEqual(queue.retry, 1)

	def test_uncertain_delivery_is_not_retried(self):
		for failure in (self.response(503), requests.Timeout()):
			with self.subTest(failure=failure):
				queue = self.queue()
				self.post.side_effect = [failure]
				with self.assertRaises(GraphMailError):
					queue.send()
				self.assertEqual(queue.status, "Error")
				self.assertEqual(queue.msgraph_delivery_uncertain, 1)
				self.assertIsNone(queue.send_after)
				self.assertEqual(queue.retry, 0)
		self.cache.set_value.assert_not_called()
		self.assertEqual(self.notify.call_count, 2)

	def queue(self, *addresses):
		queue = QueueStub()
		queue.name = "test-queue"
		queue.status = "Not Sent"
		queue.retry = 0
		queue.send_after = None
		queue.msgraph_delivery_uncertain = 0
		queue.show_as_bcc = ""
		queue.expose_recipients = "footer"
		queue.message = "test message"
		queue.redact_message_after_send = False
		queue.recipients = []
		for address in addresses or ("recipient@example.com",):
			row = Mock(recipient=address, status="Not Sent")
			row.is_mail_sent.side_effect = lambda row=row: row.status == "Sent"
			queue.recipients.append(row)
		queue.can_send_now = lambda: queue.status in ("Not Sent", "Partially Sent")
		queue.get_email_account = Mock(return_value=self.account)
		queue.reload = Mock()
		queue.get = Mock(return_value=None)
		queue._build_graph_message = Mock(return_value=b"MIME")
		queue.update_db = Mock()
		queue.update_status = Mock(side_effect=lambda commit=False, **fields: queue.__dict__.update(fields))
		return queue

	def response(self, status, retry_after=None):
		return Mock(status_code=status, headers={"Retry-After": retry_after} if retry_after else {})
