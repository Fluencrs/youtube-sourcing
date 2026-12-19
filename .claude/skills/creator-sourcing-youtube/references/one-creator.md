# One creator on demand

For a quick "is this one creator a fit for my brand?", without a full run.

```bash
.venv/bin/python check_creator.py --brand <slug> <@handle or YouTube link> [--json] [--budget 50]
```

1. **Worked with before**: this copy has no CRM connection, so the answer reads "unknown (no CRM snapshot)".
2. **This engine's gates** on that one channel, the same as in a run: the channel record, the upload history when the channel is in the size band and the market, and every free gate. No search and no paid comment check. API units come out of today's free quota, as in a run. A time budget (50 seconds) keeps the answer to about a minute; past it, the reply says which checks are still open.
3. **One reply**: the verdict and why, median views, whether an email was found and up to three flags. `--json` gives the same as fields.

A link for another platform is not checked here: the reply says so. Read only: nothing is drafted, marked seen or sent. A creator worth approaching goes through a normal run and Stage 5, which writes the vetting note and the draft.
