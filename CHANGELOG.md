# Changelog

## 0.2.1 - 2026-12-20

- **Install as a Claude Code plugin:** `/plugin install youtube-creator-sourcing --marketplace Fluencrs/youtube-sourcing`.
  The plugin's `get-started` skill copies the agent into `~/youtube-sourcing`, runs the setup and
  tells you how to open the folder. Downloading or cloning works as before.
- README: the product name, YouTube Creator Sourcing Agent, and a link to the setup guide with pictures.

## 0.2.0 - 2026-12-19

The engine now runs like the one Fluencrs uses for its own clients. The onboarding is unchanged:
drop your website, the keyless quick start, the free API key, rehearsal mode and calibration work as
before, and your `config/<slug>.yml` keeps working.

- **New home:** the repository moved to [Fluencrs/youtube-sourcing](https://github.com/Fluencrs/youtube-sourcing).
  The old address redirects.
- **Search memory:** every run remembers what each search found. The best searches are read a page
  deeper, new ones are always tried, worn-out ones rest for 30 days, and the run report shows the yield
  of every search. Stored as local files under `~/creator-sourcing/search/`.
- **Vetting rules about the person:** account vetoes, regulated advisers (flag, reject or allow),
  journalists, brand-safety presets, an expat flag, keyword-bait comments. Referral and affiliate links
  now count as a positive signal; only a link page with 8 or more deals reads as saturated.
- **One person is one creator:** a creator found under two accounts is reported once, with every
  verified handle.
- **Size and price tiers, usage rights and the first email** come from the Trusted defaults
  (`motions/trusted.yml`); anything in your config wins. `doctor.py --explain <slug>` shows every value
  and where it came from.
- **City and country** on every contact row, and caption detection for Danish, Norwegian, Finnish and
  stronger Dutch.
- **Check one creator:** `check_creator.py --brand <slug> <@handle or link>` gives a fit verdict on one
  channel in about a minute, read only.
- **Steadier runs:** every answer from a provider is read to a size cap, so a slow server can't hang a
  run, and a run with no new creator after the free gates stops before the paid comment check.
- **More tests**, including a replay check that runs the gates on a recorded made-up run in CI.

## 0.1.1 - 2026-10-18

- **Repository setup to match our other public repositories:** security policy, contributing
  guide, code of conduct, issue and pull request templates, CI with tests and a leak scan on every
  push, and a protected `main` branch.
- **Tests** (`tests/`): the skill's size limits, the config template, the permission rules, the
  git-ignore rules, key validation, seed import parsing, lateral search planning and the
  audience-geography estimate. They run offline.
- The skill's API key walkthrough and rehearsal mode moved into `references/` so the skill stays
  under the 500-line Agent Skills limit; the procedure is unchanged.

## 0.1.0 - 2026-10-18

First public release.

- **Setup in four levels, the simplest first:** a website and nothing else (keyless), then a free
  YouTube API key, a brand pack (ICPs, guidelines, what works), and your 5-10 best videos with
  their results. Each level can come before the first run or after it.
- **Discovery:** searches for the moments the product matters, reviews of competitors, and lateral
  searches from your best videos: their real titles and lookalikes of the creators who made them.
  An optional transcript mode adds variations written from the transcripts.
- **Cheapest checks first:** niche, subscriber band, country, activity, median views by format,
  sponsorship history across 50 uploads, a published email (never guessed), and a comment check.
- **Audience geography:** an estimate of where each creator's audience is, from commenter
  countries, comment times and local words, with a confidence and a target you set.
- **Vetting and drafts:** Claude writes a verdict with reasons and a first message that refers to
  the creator's own video. Nothing is ever sent.
- **Calibration:** a 20-minute review after the first run turns your corrections into settings and
  vetting rules.
- **Safety:** keys pasted privately with `set_key.py`, never visible to Claude; creator text
  treated as untrusted; everything stays on your machine.
