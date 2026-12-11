---
name: curation-audit
description: Audit FAIRsharing records the way a curator would: who maintains records (maintainer IDs and users), records with no claimed maintainer, deprecated records still recommended or linked, stale records not updated for years, collection health checks, and registry hygiene to-do lists. Load it for any question about maintenance, maintainers, curation, deprecation impact or auditing a collection.
allowed-tools: fairsharing_get_users fairsharing_find_orphan_records fairsharing_find_deprecated_resources fairsharing_analyze_deprecation_impact fairsharing_audit_metadata_completeness fairsharing_batch_audit_metadata fairsharing_find_referencing_records fairsharing_filter_records_by_date
---

# Curation audits

Curators act on these audits: they email maintainers and fix links. A record missed
because only the first page was read, or a deprecated link left unflagged, is a
maintenance problem that stays hidden.

## Workflow
1. **Enumerate the full set.** For a collection, use `fairsharing_get_collection_contents`
   and page until you have every member. Say "N of N members checked".
2. **Fetch details in batches** with `fairsharing_get_records_batch` (up to 60 IDs per
   call). Each record carries `status`, `updated_at`, `maintainer_count` and
   `maintainer_ids`.
3. **Maintainers.** `maintainer_count = 0` means *no claimed maintainer*. To identify
   maintainers, pass their IDs to `fairsharing_get_users`: username, ORCID, whether the
   account is **deactivated**, and what else they maintain. A record whose only maintainers
   are deactivated is effectively unmaintained. No email addresses are available; don't
   promise them.
4. **Deprecation impact.** For each deprecated record, find what still points to it
   (`fairsharing_find_referencing_records`, or incoming `fairsharing_list_associations`):
   policies that still recommend it, databases that still claim to implement a deprecated
   standard. **Name them**: "database D is still recommended by journal policies P and Q". These names are the actionable findings; a count
   alone is not. If there are too many records to check, check the most-referenced first
   and say how many you checked.
5. **Staleness.** Report `updated_at`, and flag records not updated within a threshold you
   state (for example more than 3 years).

## Deliverable
- A table with one row per record: name and link, registry and type, status, maintainers
  (count, or "none claimed"), last updated, and issues.
- Totals per issue.
- A prioritised to-do list, e.g. "contact the maintainers of X", "ask policy P to replace
  deprecated D", "claim record R".
