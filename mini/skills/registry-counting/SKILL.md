---
name: registry-counting
description: Count and filter FAIRsharing records correctly. Load it whenever an answer depends on a number or a filtered set ("how many…", "which…").
allowed-tools: fairsharing_search_records fairsharing_get_record
---

# Counting FAIRsharing records

People act on these numbers, so an answer that quietly counts a narrower set misleads them
even when every listed record is real.

1. **State the scope in one line** before the answer: registry, record type, filters,
   status. Example: "Scope: Standard registry, query 'microarray', any status."
2. **Report the true total**, from `fairsharing_search_records`' "records found" line.
   Never count the rows on one page of results.
3. **Keep every filter from the question in every count.** Dropping one silently changes
   the answer.
4. **When you list examples from a bigger set**, say "showing N of TOTAL" and how to get
   the rest (the next `page`).
5. **Cite each record with the URL the tool returned.** Never build a URL from a numeric id.

This is a short example skill. The mini server puts it in its instructions; the full server
ships four longer ones in `src/fairsharing_mcp/skills/` and loads them with `fairsharing_get_skill`.
