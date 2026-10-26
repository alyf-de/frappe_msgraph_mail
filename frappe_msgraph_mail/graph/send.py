"""Outgoing mail through Microsoft Graph.

Planned extraction from Email Queue overrides:

- Build RFC822 MIME for Graph envelope (To/Cc/Bcc batches, personalized sends).
- Call GraphMailClient.send with consistent error and uncertain-delivery handling.
- Large attachments: upload session / chunked send when MIME exceeds Graph limits.

Until then, sending stays in overrides/email_queue.py.
"""
