### Frappe Msgraph Mail

Send and receive mail through Microsoft Graph instead of SMTP and IMAP. Use one **Email Account** per mailbox.

### Installation

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch version-16
bench install-app frappe_msgraph_mail
```

Run **short** workers and Redis.

### Microsoft Entra ID

Register an app in Entra ID and connect it as a Frappe **Connected App**. Grant at least **Mail.Read** and **Mail.Send** on Microsoft Graph (with admin consent).

In the **Connected App**, add these scopes:

1. `https://graph.microsoft.com/Mail.Read`
2. `https://graph.microsoft.com/Mail.Send`
3. `offline_access`

### Email Account

Set **Mail Transport** to **Microsoft Graph**, select the **Connected App**, and authorize OAuth. Set **Email ID** to the mailbox address. Turn on **Enable Outgoing** and/or **Enable Incoming** as needed.

Incoming mail syncs the Inbox only. **Initial Sync Count** limits the first historical import. Failures appear in **Unhandled Email** (**Retry Email**).

### License

MIT
