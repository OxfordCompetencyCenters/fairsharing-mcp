---
name: resource-evaluation
description: Evaluate, compare, look up or choose FAIRsharing databases, repositories and standards, including when a named resource cannot be found: FAIR characteristics (identifiers, access, licences, versioning, preservation, certification such as CoreTrustSeal), which standards a database implements, adoption of a standard, ranking candidate repositories for a use case. Load it for "how FAIR is X", "X vs Y", "which repository should I use", "who adopts standard Z".
allowed-tools: fairsharing_get_database_quality_profile fairsharing_compare_databases_quality fairsharing_assess_database_indicators fairsharing_compare_records fairsharing_compare_multiple_records fairsharing_find_standards_for_database fairsharing_find_databases_for_standard fairsharing_analyze_standard_adoption fairsharing_get_standard_quality_profile
---

# Evaluating and comparing resources

Users choose where to deposit data, or which standard to adopt, from these answers. They
must be able to tell what FAIRsharing records apart from what this assistant estimated.

## Recorded facts vs our estimates (most important)
Several tools return computed scores or grades: "FAIR score", "quality score", "adoption
health", "maturity", "Excellent/Good". **FAIRsharing does not publish these.** They are this
assistant's heuristic estimates from record fields. In answers:
- Lead with the **recorded facts**: identifier schemes, access conditions, licences,
  versioning, data curation, preservation policy, certifications and badges, the number of
  policies recommending it, the standards implemented.
- Give a computed score only if it helps, always labelled as an estimate, e.g. "our
  heuristic estimate, not a FAIRsharing rating". Never say "FAIRsharing rates X 81%".

## Workflow
1. **Resolve each named resource exactly** (`fairsharing_resolve_identifier` or a search).
   Search exactly the term the user typed before expanding an abbreviation in your head:
   one acronym can match a database and an unrelated ontology, and expanding it first
   hides the other match. If several records match, list them and answer for the likeliest
   one, saying which you chose. Say which one you mean, or ask. If a named resource doesn't
   exist in FAIRsharing, say so plainly and never describe an imagined one. Then help the
   user anyway: search the subject or keywords in its name and offer the closest real
   records (the main repositories for that subject), with
   links.
2. Get each resource's fields (`fairsharing_get_record`, or the quality profile for its
   indicators). Use "not recorded" for empty fields; don't infer.
3. **Relationships:** `fairsharing_list_associations` for implemented standards,
   recommending policies (incoming `recommends`) and collections. Report the totals.
4. **Check statuses**, and flag deprecated resources and links to deprecated standards
   (e.g. a repository still listed as implementing a deprecated format).
5. **Comparison table:** resources as columns, criteria as rows, cells holding recorded
   values. Then a recommendation that follows from the user's stated needs, with the
   reasons.

## Deliverable
The comparison table of recorded facts, statuses flagged, any estimates clearly marked, and
a short recommendation tied to the user's criteria.
