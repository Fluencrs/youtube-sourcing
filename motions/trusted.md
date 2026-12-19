# Motion: Trusted creators

Creators post from their own channels and their own audience is the asset. Usage rights (the right
to run the content as an ad from their account) are part of every Trusted deal. The numbers for this
motion are in `motions/trusted.yml`; this file is the judgment. The brand's own settings in
`config/<slug>.yml` win over anything here.

## Before a Trusted run

1. Read the brand's settings: `python doctor.py --explain <slug>`. Check the size tiers they work
   with (`tiers`), their markets and competitors.
2. Run: `./run_brand.sh <slug>`. Runs keep their files in `out/<slug>/<date>` and `crm/<slug>`.

## Size and price tier

Followers decide the tier; median organic views decide the price tier, never above the follower tier.

| Tier | Followers | View floor (median organic) |
|---|---|---|
| Nano | 500 - 10,000 | 1,000 |
| Micro | 10,000 - 100,000 | 3,000 |
| Mid | 100,000 - 250,000 | 20,000 |
| Macro | 250,000 - 1,000,000 | 50,000 |
| Mega | 1,000,000+ | 200,000 |

A creator under 1,000 views fails Trusted. A creator priced below their follower tier (the note says
"micro by followers, views at nano level: price as nano") is still a good Trusted creator: price them
at the tier their views support. There is never a maximum on views.

## What makes a good Trusted creator

- **Comments decide quality.** Questions and specific comments from real accounts outweigh views. A
  thin or generic sample is a reason for caution, never for a high score.
- **The audience is in the market.** Geography is the audience, not the creator's address: a creator
  who moved abroad can still have a home-market audience. Flag it, do not reject on the move alone.
- **Organic views, not boosted ones.** Boosted posts are left out of the median. Always tell the two
  apart before quoting a number.
- **Competitor work is the strongest signal.** Keep, flag exclusivity, and ask about it outright in
  the first email (`ask_exclusivity`). Lapsed beats active; four or more paid posts for one brand
  means the brand kept paying.
- **Referral and affiliate links are a positive signal**: they already earn commission from brands
  they like. Only a link page packed with deals (eight or more) reads as saturated, with high rates.
- **One person is one creator.** Report a creator once, with every verified handle.
- **Reach never rescues fit.**
- **Another kind of deal may fit better.** "UGC" in the bio, a brand's partner tag on the profile, or a
  creator too small for a paid post but with a real, engaged niche audience: say so in the vetting note.

## Sponsored posts below the organic median

Normal, often because nobody boosted them. Not a warning and no score penalty. On a clear pattern
(three or more sponsored posts at under 60% of the organic median) the note carries a price note:
anchor the rate to the sponsored median rather than the organic one. Use it as a fair, data-backed
point in the rate conversation, never as an aggressive one.

## Contact

- **Email first, never email only.** Every drafted creator gets the email draft. Without an accepted
  address it is marked "no email found, needs sourcing": find the address before sending. Never guess
  one.
- **From macro tier up**, the contact is the creator's management. An accepted management address is
  used; without one, find the manager before outreach.

## The first email

- Load the operator's voice skill before writing a single line.
- No numbers in a first email: no rate, no fee, no usage-rights window. Keep the scope soft and the
  close low-pressure.
- Reference the entry post, and a second relevant one when there is one. Never a competitor-sponsored
  post. Write observations only from what was actually read.
- **Usage rights are not raised in the first email.** They come up in the negotiation; the vetting
  note says how to handle them at the creator's price tier (nano and micro: inside the fee; mid: their
  own line per 30 days; macro and mega: separately, usually with the manager).

## Per platform

| | TikTok | Instagram | YouTube |
|---|---|---|---|
| Usage rights | Spark Ads code | partnership ad rights | ad rights on the integration |
| No email found | DM version as the fallback | DM version as the fallback | no DMs: the channel's contact options or another platform as a last resort |
| Platform signal | | story highlights: a sign they use stories, where a tracked link converts best | long-form and Shorts are judged apart, never mixed |
