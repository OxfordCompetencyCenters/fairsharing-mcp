---
name: policy-dmp
description: Answer questions about funder, journal and publisher data policies and data management plans: what a policy requires, which repositories or standards it recommends, comparing several policies, a DMP that must satisfy more than one policy, compliance checks, policy versions and parent/child policies. Load it for any question that names a funder, a journal or a policy, or mentions a DMP.
allowed-tools: fairsharing_assess_dmp_compliance fairsharing_check_policy_database_compliance fairsharing_find_compliant_standards fairsharing_analyze_policy_mandates fairsharing_detect_policy_conflicts fairsharing_compare_policies_by_country fairsharing_trace_policy_impact fairsharing_find_referencing_records
---

# Policies and data management plans

Researchers use these answers to write DMPs that a funder will check. The two costly
mistakes are claiming a policy recommends something it doesn't, and softening a
requirement ("required" becoming "encouraged").

## Workflow
1. **Find the exact policy record for every policy named.** Search the Policy registry.
   Funders and journals often have several records: an old and a current version of a
   policy, a journal policy and its publisher's overarching policy, a programme and its
   successor (which may not be catalogued yet). If the requested one doesn't
   exist, say so and name the closest record you used instead.
2. **Read the requirements** with `fairsharing_get_policy_details`: data sharing, DMP
   (required? pre- or post-award?), data availability statement, licences, preservation,
   costs. **Quote the policy's own level** (required, encouraged, suggested, not covered).
   Do not upgrade or downgrade it.
3. **Get the complete recommendation lists** with `fairsharing_list_associations`
   (outgoing `recommends`, registry Database and then Standard). Report the total. If a
   policy **extends** a parent policy, check the parent too, and say which list comes from
   which record.
4. **If a policy recommends nothing, say so plainly** ("this policy record links to 0 databases
   and 0 standards"). Then you may suggest suitable resources (for example
   ones recommended by other policies for that data type), clearly labelled *not* this
   policy's recommendation.
5. **Check the status of every recommended resource.** Flag deprecated or uncertain ones.
   A DMP should not name a deprecated repository.
6. **Several policies:** build a table with the policies as columns and the requirements
   as rows, then the repositories and standards that satisfy **all** of them for each data
   type, and the gaps or conflicts.

## Boundaries
FAIRsharing records summarise policies. They are not the legal text. For "can they take my
grant back" questions, explain what the record says and point to the funder's own policy
document and grants office. Do not give legal advice.

## Deliverable
For each policy: record name and link, its requirements at their stated level, and its
recommended resources with total and statuses. For several policies, a combined table plus
a short "what to put in your DMP" list, each item traceable to a policy.
