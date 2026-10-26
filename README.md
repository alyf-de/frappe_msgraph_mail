### Frappe Msgraph Mail

Microsoft Graph Integration for Frappe and ERPNext

### Installation

You can install this app using the [bench](https://github.com/frappe/bench) CLI:

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch version-16
bench install-app frappe_msgraph_mail
```

### First incoming synchronization

**Initial Sync Count** limits the number of historical emails imported from the Inbox, newest first.
With **ALL**, the limit includes read and unread emails. With **UNSEEN**, only unread emails count.
The limit and the start time remain in the synchronization cursor across pages and worker restarts.

Historical emails are emails received before the first synchronization starts.
They create Communication records and attachments, but do not trigger auto-replies, forwarding, unread notifications, or **Append To** documents.
They do not link to business documents. This rule also applies when you retry a failed historical email.
Custom hooks on Communication still run.

Emails received after the start time use the normal account settings, even during the first synchronization.
They do not consume the historical limit.
Later changes to older emails do not import them again or bypass the limit.
This also excludes older emails moved into the Inbox after the first synchronization.

Graph still scans the remaining metadata to obtain a complete delta cursor. The app does not download the skipped MIME content.
See [Microsoft's delta synchronization documentation](https://learn.microsoft.com/en-us/graph/delta-query-messages).

Existing cursors keep their previous incremental behavior. Clearing **Graph Incoming Sync Cursor** starts a new bounded import.
Changing **Initial Sync Count** does not restart an import already in progress.

### Failed incoming emails

Microsoft Graph receives each email separately. If download or processing fails, the app stores the failure in **Unhandled Email** and continues.
The entry contains the Graph message ID, the error, and the MIME content if the download succeeded.
MIME content is stored as Base64 in a JSON envelope to preserve the original bytes.
The synchronization cursor advances only after each email is processed or its failure is stored.

To retry, open the entry in **Unhandled Email** and select **Retry Email**.
You need read access to the entry and write access to its **Email Account**.
The retry uses the saved MIME content or downloads the message again if no content was saved.
A successful retry removes the entry. A failed retry updates the error and keeps the entry.
Graph failures remain available beyond the standard log retention period. A deleted message that still returns HTTP 404 remains a failure.

### Contributing

This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/frappe_msgraph_mail
pre-commit install
```

Pre-commit is configured to use the following tools for checking and formatting your code:

- ruff
- eslint
- prettier
- pyupgrade

### License

mit
