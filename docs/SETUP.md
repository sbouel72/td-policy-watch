# Setup and maintenance

How to run TD Policy Watch, add topics and track more bills. It runs on GitHub every six hours, so no computer needs to be on.

## Install (15 minutes, one-time)

1. **Create a repo** (or use an existing one, e.g. under your `sbouel72`
   GitHub account) — private is fine, this doesn't need to be public.

2. **Add these files to the repo root:**
   - `td-global-policy-watch.py`
   - `state/bills-config.json` (pre-loaded with SB 381)
   - `.github/workflows/td-policy-watch.yml` (rename `td-policy-watch.yml`
     and put it at that exact path — GitHub only picks up workflows there)

3. **Commit and push.** That's it — no secrets to configure. GitHub
   automatically provides `GITHUB_TOKEN` inside Actions; the workflow uses it
   both to commit state back and to open issues.

4. **Enable Issues** on the repo if they're off (Settings → Features → Issues).
   This is how you get notified — GitHub emails you (per your notification
   settings) whenever an issue is opened, no extra setup needed on your end.

5. **First run:** go to the Actions tab → "TD Global Policy Watch" →
   "Run workflow" to trigger it manually and confirm it works, rather than
   waiting for the schedule. Expect a large first-run digest (everything is
   "new" with no prior state) — this settles down to only true deltas from
   the second run onward.

## Adding more jurisdictions or topics

Edit `JURISDICTIONS` (hl/gl pairs) or `TOPICS` (a label and a Google News
query) at the top of `td-global-policy-watch.py`, commit, push. Quote exact
phrases in queries. The script limits every search to the past 14 days.
If a new topic uses words the headline filter doesn't know, add them to
`RELEVANT` in the same file, or its stories will be dropped.

## Adding a new tracked bill (Tier 2)

Edit `state/bills-config.json`:
```json
{"bill_id": "...", "label": "...", "jurisdiction": "US-CA"}
```
Only `US-CA` (leginfo-pattern) is implemented right now. A new jurisdiction
(e.g. US federal via Congress.gov, UK via parliament.uk, Australia via
aph.gov.au) needs its own fetch function added to the script — flag which
one you want next and it can be built the same way SB 381 was.

## Checking in without waiting for a notification

The latest digest is always at `latest-digest.md` in the repo — readable
any time, on any device, without running anything.

## Reducing noise

If a topic/jurisdiction combo produces mostly junk, either tighten the query
(more specific phrase) or add a pattern to `NOISE_PATTERNS` in the script.
`RELEVANT` does the opposite job: a headline must match it to be kept. If a
story you expected is missing, check that list first. Run
`python3 test_digest.py` after changing either one.
