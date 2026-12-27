# Accounts for the local pilot

Run `python manage.py migrate` after updating the app. An existing administrator keeps both owner and lead access. An existing staff member keeps lead and owner access. A reviewer assigned to one campaign can still review that campaign without becoming a lead.

## Joining the pilot

Open **Sign up** from the sign-in page, choose a role and enter a username, recovery email and password. Sign in with your username.

| Choice | Available immediately | After administrator approval |
| --- | --- | --- |
| Campaign owner | Create briefs, run discovery and contact shortlisted creators | No approval needed |
| Pilot lead | Check the request in Account | Review evidence, publish shortlists and view pilot reports |
| Both roles | Campaign owner tools | Owner and lead tools together |

An owner can use **Account → Request lead access**. A lead can use **Account → Add owner access**. The same login keeps both sets of tools. After approval, open Campaigns to see the publication queue and your own campaigns.

## Approving a lead

An administrator signs in and opens **Account → Lead requests**. Confirm the applicant’s username and identity through an independent channel. Email addresses are self-reported. Choose **Approve lead** or **Decline**. Approval grants staff access across the pilot. Only superusers can decide requests. Applicants can see the result in Account. A declined request requires administrator follow-up.

## Recovery

Use **Account** to add or update a recovery email using the current password. **Change password** keeps the current session signed in. **Forgot password?** on the sign-in page requests a one-use link valid for one hour. Users without an email who have lost access need help from the local administrator.

When `EMAIL_HOST` is empty, reset messages are local files. On Windows open `%LOCALAPPDATA%\Shortlist\mail`. The fallback on other systems is `~/.local/share/Shortlist/mail`. Treat each link as private and delete the message after use. The operator should confirm the requester’s identity first.

For inbox delivery set `EMAIL_HOST`, `EMAIL_PORT` (default 587), `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` and `DEFAULT_FROM_EMAIL` in the ignored `.env` and restart the web server. Use a provider that supports STARTTLS and a stable `DJANGO_SECRET_KEY`. A link created on localhost opens on the machine running the app.

Keep this pilot on a trusted local machine. Signup opens owner access immediately, including discovery that can consume provider quota. Before opening registration to the public, restrict enrollment or add email verification and usage controls, apply request limits and configure a reachable HTTPS origin.
