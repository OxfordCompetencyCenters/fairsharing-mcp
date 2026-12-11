---
name: registry-counting
description: Count, filter and summarise FAIRsharing records correctly, e.g. "how many…", "which X are recommended", landscapes by subject or country, registry totals or dashboards, lists of deprecated or unmaintained records. Load it whenever an answer depends on a number or a filtered set, even if the user only asks for "the main ones".
allowed-tools: fairsharing_advanced_filter_records fairsharing_count_fair_records fairsharing_aggregate_by_field fairsharing_search_records_by_license fairsharing_filter_records_by_date fairsharing_get_records_by_organisation fairsharing_analyze_country_landscape fairsharing_search_subjects fairsharing_get_registries fairsharing_get_record_types fairsharing_find_deprecated_resources
---

# Counting and filtering FAIRsharing records

People act on these numbers: funders compare countries, curators size their workload. An
answer that quietly counts a narrower set, or reports one page as the whole, misleads them
even when every listed record is real.

## Before you search: decide the scope, then say it
- **Registries.** FAIRsharing has five: Standard, Database, Policy, Collection and
  **FAIRassist**. A "total" or "dashboard" includes all five unless the user narrows it.
- **"Repositories" vs "databases".** The Database registry has several record types:
  repository, knowledgebase, knowledgebase and repository, and others. Users often say
  "repositories" loosely. Use the whole Database registry by default, or give both numbers
  ("N databases, of which M are typed as repositories").
- **Write one line stating the scope** in the answer, for example: "Scope: Database registry,
  all record types, subject Genomics, any status." The reader can then see what was
  counted.

## Get exact totals
- **Start with the baseline.** Before any breakdown, give the total for the whole scope
  (e.g. "N databases tagged with this subject, M of them policy-recommended"), then the
  breakdown. A by-country or by-status table without its baseline can't be read as a share.
- Use `fairsharing_count_records` (or the `Total matching records` line of a search) for the
  number. Never count the rows on one page of results.
- **Do not use `fairsharing_get_statistics` for current totals.** Its summary is a cached
  snapshot that can be more than a year old. Count each registry live instead.
- For breakdowns (by country, subject, status, registry), run one count per value and
  present a table. `fairsharing_aggregate_by_field` helps for distributions. Keep **every
  filter from the question in every count**; dropping one silently changes the answer.
- When you list examples from a bigger set, say "showing N of TOTAL" and how to get the rest.

## What the filters mean (paraphrase carefully)
- `status`: `ready`, `in_development`, `uncertain` (curators could not confirm the resource
  is still active) and `deprecated` (no longer maintained or available).
- `is_recommended=true`: recommended by at least one policy record. It is not a quality
  verdict.
- `is_maintained=false`: **no claimed maintainer** on FAIRsharing. It does *not* mean the
  resource itself is unmaintained. Say "has no claimed maintainer".
- `is_approved`: approved by FAIRsharing curators.

## "Major", "main" or "most important" items: look them up, don't sample
When the user asks about the major policies, the main repositories or the most important
countries, decide what "major" means (e.g. most policy recommendations, largest funders,
top of a count by country), say so, and look those records up directly. Picking examples
from the first page of a filtered search misses the important ones whenever the list is
ordered by something else.

## Finish the job: make flagged items actionable
When you flag records (deprecated, no maintainer, recommended), the reader's next question
is "by whom?" or "what now?". Do the one extra lookup that answers it: for example, for a
deprecated database that is still recommended, name the recommending policies (incoming
`recommends` via `fairsharing_list_associations` or `fairsharing_find_referencing_records`).
If there are too many to check, check the most important ones, say which you checked, and
how to check the rest.

## Flag what the reader would want to know
- Name deprecated or uncertain records inside any list or count. Readers assume a list of
  recommended resources is a list of usable ones.
- Counts change daily. Say "as of today" rather than presenting a number as permanent.

## Deliverable
A scope line, the number(s), a table when there is a breakdown, examples flagged for
status, and one sentence on how the user can reproduce or extend the count.
