# Accounts for the local pilot

Run `python manage.py migrate` after updating the app. An existing administrator keeps both owner and lead access. An existing staff member keeps lead and owner access. A reviewer assigned to one campaign can still review that campaign without becoming a lead.

## Joining the pilot

Open **Sign up**, choose a role and enter your full name and email address. Select **Send verification code**. In the same browser enter the eight-digit code from your inbox, choose a password and select **Create account**. Only then is an account or lead request created. Use your verified email and password to sign in.

Existing users can enter their old username in the email field until they verify an address under **Account → Sign-in and recovery**. Verification switches the portal to email-only sign-in for that account. It preserves the account ID, permissions, assigned campaigns and review history. Full names can be edited under **Account** without changing sign-in details. People can share a name.

Django keeps an internal username for authentication, audit exports and approval records. Existing identifiers are preserved. New accounts receive an automatically generated identifier. Use this stable identifier for internal approval records even when someone changes their email or name.

Codes expire after 10 minutes. There are five attempts per code. Wait one minute to request another code, then use the newest email. Delivery and retry limits use the app cache. Configure a shared cache before using multiple server processes.

| Choice | Available immediately | After administrator approval |
| --- | --- | --- |
| Campaign owner | Create briefs, run discovery and contact shortlisted creators | No approval needed |
| Pilot lead | Check the request in Account | Review evidence, publish shortlists and view pilot reports |
| Both roles | Campaign owner tools | Owner and lead tools together |

An owner can use **Account → Request lead access**. A lead can use **Account → Add owner access**. The same login keeps both sets of tools. After approval, open Campaigns to see the publication queue and your own campaigns.

## Approving a lead

An administrator signs in and opens **Account → Lead requests**. Confirm the applicant’s identity through an independent channel. Email verification establishes inbox access only. Choose **Approve lead** or **Decline**. Approval grants staff access across the pilot. Only superusers can decide requests. Applicants can see the result in Account. A declined request requires administrator follow-up.

## Recovery

Users with missing or unverified addresses see a reminder after signing in. Follow it to **Account → Sign-in and recovery**. Enter the address and your current password, then confirm the emailed code. The existing sign-in method stays in place until verification succeeds. A replacement email becomes the only sign-in and recovery address upon verification. Previously saved addresses remain available for resets and are marked unverified until confirmed.

**Change password** keeps the current session signed in. **Forgot password?** requests a one-use link valid for one hour. Someone who forgot their password and never saved an address needs help from the local administrator. After confirming the person's identity, the operator can run `python manage.py changepassword USERNAME` in the project environment. The user should then sign in, set their own password and verify a recovery address.

When `EMAIL_HOST` is empty, new registrations and address changes pause because local files cannot prove inbox access. Existing password reset messages are local files. On Windows open `%LOCALAPPDATA%\Shortlist\mail`. The fallback on other systems is `~/.local/share/Shortlist/mail`. Treat each link as private and delete the message after use. The operator should confirm the requester’s identity first.

For inbox delivery set `EMAIL_HOST`, `EMAIL_PORT` (default 587), `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` and `DEFAULT_FROM_EMAIL` in the ignored `.env` and restart the web server. Use a provider that supports STARTTLS and a stable `DJANGO_SECRET_KEY`. A link created on localhost opens on the machine running the app.

Keep this pilot on a trusted local machine. Verified owners can start discovery that consumes provider quota. Before opening registration to the public, restrict enrollment, apply request and usage limits and configure a reachable HTTPS origin.
