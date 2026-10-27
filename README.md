### Frappe Msgraph Mail

Send and receive mail through Microsoft Graph instead of SMTP and IMAP. Use one **Email Account** per mailbox.

### Installation

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch version-16
bench install-app frappe_msgraph_mail
```

### Microsoft Entra ID

Register an app in Entra ID. Grant at least **Mail.Read** and **Mail.Send** on Microsoft Graph. Add a redirect URI that matches your Frappe site (see **Connected App** below).

### Connected App (Frappe)

Create a **Connected App** on the site (Integrations). Enter the Entra **Client ID**, **Client Secret**, and authorization or token endpoints for Microsoft. Set **Redirect URI** to the value shown on the form and register the same URI in Entra.

In the **Scopes** table on the **Connected App**, add one row per scope:

1. `https://graph.microsoft.com/Mail.Read`
2. `https://graph.microsoft.com/Mail.Send`
3. `offline_access`

Use this **Connected App** on each **Email Account** that uses Graph.

### Email Account

Set **Mail Transport** to **Microsoft Graph** and select the **Connected App**. Set **Email ID** to the mailbox address and **Connected User** to the user who authorizes the account. Authorize OAuth on the account. Turn on **Enable Outgoing** and/or **Enable Incoming** as needed.

Incoming mail syncs the Inbox only. **Initial Sync Count** limits the first historical import. Failures appear in **Unhandled Email** (**Retry Email**).

### Shared mailbox

- **Entra ID:** delegated permissions **Mail.Read.Shared** and **Mail.Send.Shared**.
- **Exchange:** the authorizing user needs **Full Access** and **Send As** on the shared mailbox.
- **Connected App** scopes: `https://graph.microsoft.com/Mail.Read.Shared`, `https://graph.microsoft.com/Mail.Send.Shared`, `offline_access`.
- **Email Account:** **Email ID** is the shared address, **Connected User** is the user with the permissions above.

### Limitations

- **Inbox only.** No IMAP folders, no other mail folders through Graph in this app.
- **Outgoing size.** Send uses one `sendMail` request with the base64-encoded MIME body. Microsoft Graph limits this request to 4 MB, so an email including attachments can be about 3 MB. Larger emails fail before sending. There is no large-attachment upload session.
- **Incoming size.** Each message is downloaded in one request (`/$value` RFC822). Very large mail can fail on timeout or Graph limits. There is no chunked download.

### License

MIT
