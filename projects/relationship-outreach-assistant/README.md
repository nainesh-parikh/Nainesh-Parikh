# Relationship Outreach Assistant

A local-first Python CLI for relationship-building during a professional job search. Designed as a portfolio project for practical workflow automation, data modeling, and responsible human-in-the-loop AI/automation.

## What it does

- Accepts manually entered contact context and produces a customizable introductory draft.
- Records outreach stages: draft → sent → replied → referral or closed.
- Reminds you of unanswered outreach after seven days.
- Prevents duplicate name/organization entries and premature referral labeling.
- Keeps contact data in a local SQLite database under your home directory.
- Never logs in to LinkedIn, scrapes profiles, sends messages, or requests credentials.

## Quick start

Python 3.9+; standard library only.

```bash
python outreach.py self-test
python outreach.py add --name "Alex Example" --organization "Example Systems" --angle "ERP data quality" --channel linkedin
python outreach.py list
# Only after you have manually sent the message:
python outreach.py status 1 sent
python outreach.py list --due
```

All examples are fictional. Do not commit the SQLite database or real contact data. A draft is not proof of sending; only update status when you have evidence. Review and personalize every draft before sending. A referral is a relationship outcome, not the first message's goal.

## Technical design

SQLite enforces unique name/organization pairs, valid stages, and parameterized inputs. The workflow layer prevents unsupported stage transitions; the CLI exposes the local database through small commands. The self-test covers draft generation, duplicate protection, follow-up timing, invalid transitions, referral recording and clearing follow-up reminders.

## Next milestones

- Date-stamped daily check-ins and status history.
- Local dashboard and weekly conversion metrics.
- Template selection and context-aware drafts, using only user-provided information.
- Integration tests and export with explicit privacy safeguards.

No automatic external messages or unauthorized platform integrations are planned.
