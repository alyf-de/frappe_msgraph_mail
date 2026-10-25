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
        ]
    }