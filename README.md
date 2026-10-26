### Frappe Msgraph Mail

Microsoft Graph Integration for Frappe and ERPNext

### Installation

You can install this app using the [bench](https://github.com/frappe/bench) CLI:

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch version-16
bench install-app frappe_msgraph_mail
```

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
