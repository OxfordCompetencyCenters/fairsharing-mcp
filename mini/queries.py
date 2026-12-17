"""The GraphQL queries. Mirrors src/fairsharing_mcp/queries.py.

A query names exactly the fields we want back. Maintainers: id and username only, never their
email address, which is private account data.
"""

SEARCH_QUERY = """query ($q: String, $registry: [String!], $page: Int, $perPage: Int) {
  searchFairsharingRecords(q: $q, fairsharingRegistry: $registry, page: $page, perPage: $perPage) {
    totalCount records { id name registry doi } } }"""

RECORD_QUERY = """query ($id: ID!) { fairsharingRecord(id: $id) {
  id name registry status doi maintainers { id username }
  recordAssociations { recordAssocLabel linkedRecord { id name } } } }"""

GRAPH_QUERY = "query ($id: Int!) { fairsharingGraph(id: $id) { data } }"
