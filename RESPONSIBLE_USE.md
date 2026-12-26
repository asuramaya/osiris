# Responsible use

Osiris has two uses. Pointed at **your own work** (projects, decisions, commits) it is project memory
and raises none of the concerns below. Pointed at the **public record** it produces claims about real
people and organizations, and that is powerful in both directions: what exposes a fraud can also be
used to harass someone. This page is about that second use. Read it before you use Osiris that way.

## Intended use

Osiris is for **authorized investigation, journalism, due diligence, compliance, and
research** on the public record. It is *not* for stalking, harassment, doxxing, or
building a profile of a private individual to intimidate or endanger them.

If you publish or act on what Osiris surfaces, **you are responsible for verifying it.**
Osiris surfaces and *sources* the public record; it does not adjudicate truth.

## Two safeguards

1. **Only public data.** Osiris reads open, published sources and shows nothing that was not already
   public. Every claim can be traced to its source, so it can be checked, defended or withdrawn. That
   only works if you read claims together with their source and confidence, and verify before you
   publish.
2. **Open sources, no data brokers.** Almost every source needs no key (Etherscan does). They are
   aimed at companies, filings, sanctions and wallets, but public records name private people too. Do
   not use it to profile them, and do not add data-broker or surveillance sources.

## Accuracy is not optional

The results contain mistakes: the same company under two spellings, a place guessed wrongly. Knowing
where a claim came from makes errors
**auditable, not absent.** Read the evidence tiers and the sources. A claim graded
*speculative* or *co-occurrence* is a lead to verify, not a fact to publish. A merge you
didn't confirm is a hypothesis. Treating Osiris output as ground truth is misuse.

## What it does on your computer

Osiris does not change your repositories by itself. On your click in the console it saves, creates or
renames a file in an agent's folder, and it starts, stops or restarts an agent. What an agent then
does is governed by that agent program's own permissions.

**Waking an agent for mail.** With `OSIRIS_TRIGGER_ENABLED=true` (off by default) Osiris may start or
resume a Claude session in a project that has unread mail. It is limited for each project and by a
lifetime number of attempts for each message, and every wake is recorded in the table `agent_wakes`.
If you do not want that, leave it off; everything else works without it.

## Data-source licenses (read before commercial use)

Osiris is AGPL-3.0, but the **data each source provides has its own license**, and those
travel with the data, not with this code. The notable ones:

| Source | License / terms | Note |
|--------|-----------------|------|
| **OpenSanctions** | **CC-BY-NC 4.0 (non-commercial)** | ⚠️ Commercial use requires a paid license from OpenSanctions. This is the sharpest edge — if you use the sanctions/PEP base commercially, get a license. |
| SEC EDGAR | U.S. public domain | Fair-access User-Agent expected. |
| GLEIF (LEI) | CC0 | Open. |
| Wikidata | CC0 | Open. |
| CourtListener (Free Law Project) | Permissive; API terms apply | Respect rate limits. |
| ClinicalTrials.gov | U.S. public domain | — |
| OrgBook BC | Open Government Licence – BC | — |
| Etherscan | API Terms of Service | User-supplied key; you accept their ToS. |

Verify the current terms of any source yourself before relying on them — licenses change,
and this table is guidance, not legal advice. **Continuous/automated collection** (the
monitoring capability) raises additional rate-limit and ToS obligations: respect the
per-origin rate limits Osiris enforces, and don't disable them.

## No warranty

Osiris is provided as-is, without warranty of any kind. The authors are not liable for how
it is used or for decisions made from its output. See [`LICENSE`](LICENSE).
