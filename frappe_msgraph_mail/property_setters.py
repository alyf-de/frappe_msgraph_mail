def get_property_setters():
    return {
        "Email Account": [
            (
                "smtp_server",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph'",
            ),
            (
                "smtp_port",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph'",
            ),
            (
                "use_tls",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph'",
            ),
            (
                "use_ssl_for_outgoing",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph'",
            ),
            (
                "no_smtp_authentication",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph'",
            ),
            (
                "dsn_notify_type",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph'",
            ),
            (
                "use_imap",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph'",
            ),
            (
                "imap_folder",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph' && doc.use_imap",
            ),
            (
                "incoming_port",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph'",
            ),
            (
                "email_server",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph'",
            ),
            (
                "use_ssl",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph'",
            ),
            (
                "use_starttls",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph'",
            ),
            (
                "validate_ssl_certificate",
                "depends_on",
                "eval:doc.msgraph_transport !== 'Microsoft Graph'",
            ),
            (
                "email_sync_option",
                "depends_on",
                "eval:doc.use_imap || doc.msgraph_transport === 'Microsoft Graph'",
            ),
            (
                "initial_sync_count",
                "depends_on",
                "eval:doc.use_imap || doc.msgraph_transport === 'Microsoft Graph'",
            ),
        ]
    }