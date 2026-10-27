NOT_GRAPH = "doc.msgraph_transport !== 'Microsoft Graph'"
USES_SYNC_OPTIONS = "eval:doc.use_imap || doc.msgraph_transport === 'Microsoft Graph'"

# SMTP and IMAP/POP3 settings that do not apply to Graph accounts.
SERVER_FIELDS = (
	"smtp_server",
	"smtp_port",
	"use_tls",
	"use_ssl_for_outgoing",
	"no_smtp_authentication",
	"dsn_notify_type",
	"use_imap",
	"incoming_port",
	"email_server",
	"use_ssl",
	"use_starttls",
	"validate_ssl_certificate",
)


def get_property_setters():
	return {
		"Email Account": [
			*[(fieldname, "depends_on", f"eval:{NOT_GRAPH}") for fieldname in SERVER_FIELDS],
			("imap_folder", "depends_on", f"eval:{NOT_GRAPH} && doc.use_imap"),
			("email_sync_option", "depends_on", USES_SYNC_OPTIONS),
			("initial_sync_count", "depends_on", USES_SYNC_OPTIONS),
		]
	}
