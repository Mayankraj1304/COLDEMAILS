# Reach — thoughtful startup outreach

A local-first cold-email research and tracking tool focused on Indian startups. It helps a job seeker turn a confirmed background into explainable founder matches, short personalized drafts, and a follow-up tracker.

## Features

- Manual profile entry or rule-based extraction from text-based PDF/DOCX CVs. Review and confirm every extracted detail.
- A ranked pool of Indian startup leaders, with visible match points for skills, interests, and location.
- Public source links and explicit gaps in each profile.
- Editable email drafts based on profile facts, with the fact used shown to the user.
- Outreach statuses: Draft, Sent, Opened, Replied, Follow-up due, Meeting booked, and No response.
- Email syntax and DNS MX checks. MX does not prove a mailbox exists.
- Guessed address patterns labelled guessed/unverified and never marked as verified.

Stack: React + Vite, FastAPI, SQLite. Matching and email generation use simple rules; no LLM API key is required.

## Run locally

Requires Python 3.10+ and Node.js 20+.

1. From the project root, create local settings:

   Copy-Item .env.example .env

2. In a PowerShell terminal:

   cd backend
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   uvicorn app.main:app --reload --port 8000

   On macOS/Linux, activate with source .venv/bin/activate. API docs: http://localhost:8000/docs

3. In a second terminal:

   cd frontend
   npm install
   npm run dev

   Open http://localhost:5173. First API start creates data/app.db and loads the seed CSV.

## Deploy a protected demo

The project can be hosted as a Vite frontend on Vercel and a FastAPI backend on Render. The backend requires `APP_ACCESS_TOKEN` in production; all API routes except `/api/health` reject requests without it. The frontend asks for that password when opened and keeps it in memory only. Use a long random value with at least 32 ASCII characters. Do not put the token in Git or in a `VITE_` variable. The app is a single-user MVP: it stores one profile and its outreach records.

1. Push this repository to GitHub.
2. In Render, sync the Blueprint from the repository. It provisions a free Render Postgres database for profiles, drafts, and outreach. Set a private value for `APP_ACCESS_TOKEN` in the Render service environment; the service returns 503 on protected routes until a valid value of at least 32 ASCII characters is set. Render Free Postgres is for prototypes: it expires 30 days after creation, has no backups, and its data must be exported or the database upgraded before expiry.
3. In Vercel, import the same repository and set the project root to `frontend`. Set `VITE_API_BASE_URL` to the Render service's HTTPS origin (for example, `https://your-service.onrender.com`), then deploy. The Render CORS configuration allows Vercel-hosted origins; set `CORS_ORIGINS` to the exact frontend origin if you use a custom domain.
4. Open the Vercel URL and enter the same `APP_ACCESS_TOKEN` value. Check `/api/health` on the Render URL for `{"status":"ok"}`.

The free Render web service can spin down when idle, so the first request after inactivity may take a while. The blueprint creates free resources only; it does not select a paid plan.

## Test-mode safety

TEST_MODE defaults to ON when missing, empty, or unrecognized. API send requests always replace the requested recipient with TEST_RECIPIENT; no UI or API setting can change it. When TEST_MODE=false, sending is disabled. Every attempt (sent, blocked, or failed) is written to send_log. The UI shows test mode and the configured inbox.

To enable a test send, set TEST_RECIPIENT to your own address in .env, then configure SMTP_USERNAME and SMTP_APP_PASSWORD (Gmail app password, if using Gmail) and restart the API. Do not use a founder address as the test inbox. Sending to real recipients is not implemented.

## Data and founder email research

Seed data: backend/app/seed/startups.csv (13 Indian companies, 18 public leadership records). Each row has a company and person source URL. Unknown education and work history are left blank rather than invented. This is a starting sample, not a continuously maintained directory.

Email sample: data/founder_email_sample.csv. It lists ten public company leaders: one address is listed on the official NSE member directory for Zerodha, five rows show illustrative first@domain guesses, and four say no direct address was found on the reviewed source page. The public listing is recorded as found but its mailbox deliverability remains unverified. Guessed addresses were generated for illustration; they were not found on a public page or verified. Each email result has its own source URL. The listing is on [NSE's Zerodha member page](https://enit.nseindia.com/MemDirWeb/brokerDetailPage_Beta?h_MemType=members&memID=2516&memName=ZERODHA+BROKING+LIMITED).

For real research, start with company contact, press, leadership, or careers pages, then public founder posts and event bios. A public Git commit email can sometimes be found on a person's GitHub activity, but it may not be a business inbox. Pattern inference such as first@, first.last@, and f.last@ produces hypotheses only. Enrichment providers such as Hunter or Apollo can provide additional data subject to their plans and terms. Prefer a warm introduction or official recruiting/contact route when no personal business address is public.

The demo email-check endpoint checks syntax and attempts a DNS MX lookup. SMTP mailbox probing is deliberately not performed: it can be blocked, greylisted, rate-limited, or masked by catch-all domains. MX shows a domain may receive email, not that one mailbox exists. A third-party verifier adds a signal, not certainty. Preserve source, provider, result, timestamp, and confidence separately; suppress invalid, unknown, catch-all, and risky results. See data/email_check_demo_output.json for a real endpoint result against the publicly listed Zerodha address: syntax passed, but DNS was unavailable in this runtime, so the result correctly remains unknown rather than claiming a working mailbox.

## Estimated cost per 1,000 founder records

Illustrative USD estimates, not quotes. Assumptions: one researched record and finder lookup per founder, one verification per returned address, and up to one test message each. Address yield assumed at 35% / 60% / 80% (350 / 600 / 800 candidate addresses). Research time is valued at $20/hour and includes checking identities and sources, cleanup, suppression, and personalization.

| Item | Low | Likely | High | Assumption |
|---|---:|---:|---:|---|
| Finding/enrichment | $0 | $34 | $104 | Public research/free tier; Hunter Starter month; Hunter Growth month |
| Verification | $0 | $39 | $99 | Syntax/MX only; ZeroBounce 2,000-credit minimum; ZeroBounce ONE month |
| Sending infrastructure | $0 | $17 | $56 | Existing mailbox/domain; one Workspace mailbox + domain allowance; five mailboxes + larger domain allowance |
| Researcher time | $700 | $1,600 | $3,200 | 35 / 80 / 160 hours × $20/hour |
| Total | $700 | $1,690 | $3,459 | Excludes tax, FX, and extra enrichment |

Hunter currently lists Free (50 credits/month), Starter ($34/month), and Growth ($104/month). ZeroBounce lists a 2,000-credit minimum for $39 and ZeroBounce ONE at $99/month or $79/month billed annually. Google Workspace Business Starter's annual-plan reference price is $7/user/month in the US and ₹540/user/month in India; the table adds a rough domain allowance of $10–$21/year. Check current pages before budgeting: [Hunter](https://hunter.io/pricing/), [ZeroBounce](https://zerobounce.net/docs/frequently-asked-questions/billing-and-payments/how-is-pricing-determined-for-email-verification), [Google Workspace](https://knowledge.workspace.google.com/admin/billing/compare-flexible-and-annual-fixed-term-payment-plans). Prices, local currency, taxes, and domain rates change. Authenticate SPF, DKIM, and DMARC. This is an infrastructure estimate, not a recommendation to send unsolicited bulk email; the demo sends only to the test recipient.

If the target is 1,000 verified mailboxes rather than 1,000 founders, finder cost grows with the inverse of the address yield. A bounce rate cannot be promised. Suppress invalid and risky results, begin with a small batch, monitor hard bounces and complaints, and pause if quality degrades. Do not send to guesses or catch-all addresses.

## Privacy and demo

The app stores one local profile and professional public facts. It does not scrape LinkedIn or send CVs to an LLM. Drafts include a clear opt-out. Keep outreach low-volume and relevant, respect source terms and robots rules, and review intended use against the applicable Indian DPDP framework and other laws. This project is not legal advice. See the [Digital Personal Data Protection Rules, 2025 Gazette](https://egazette.gov.in/WriteReadData/2025/267650.pdf).

MVP workflow: sign in with the private app password; add and confirm a profile; explore ranked matches and score signals; open a person's source-linked profile; create, edit, save, and reopen a draft; test-send only to the configured inbox when SMTP is configured; update outreach status and notes; inspect syntax/MX results. MX does not establish that an individual mailbox exists. Real-recipient sending is not implemented.

To check seed-source completeness after editing, run python -m app.seed.validate_startups from the backend directory. This validates the curated CSV format and source links without crawling websites.

## Limits and next steps

Single-user local demo; no authentication. Scanned PDF OCR is not included. Extraction is heuristic and requires review. Seed records need periodic manual verification. Before deployment, add migrations, tests, pagination, better parsing, retention/delete controls, and legal/privacy review. Any future production sending should keep opt-out suppression and the test-only boundary.

