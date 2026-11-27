| case | hits | violations | status | note |
|---|---:|---:|---|---|
| no filter (baseline) | 100 | 0 | applied |  |
| equals visibility=hr_only | 25 | 0 | applied |  |
| notEquals visibility!=manager_chain | 100 | 0 | applied |  |
| in doc_type in [goals, peer_feedback] | 100 | 0 | applied |  |
| notIn doc_type not in [review, one_on_one] | 100 | 0 | applied |  |
| andAll doc_type=review and subject in [e058, e041] | 19 | 0 | applied |  |
| orAll subject=e058 or author=e033 | 100 | 0 | applied |  |
| startsWith doc_id e04 | 0 | 0 | error | An error occurred (ValidationException) when calling the Retrieve operation: STARTS_WITH operation type is not supported for S3 Vectors |
| stringContains doc_id 'goals' | 0 | 0 | error | An error occurred (ValidationException) when calling the Retrieve operation: STRING_CONTAINS operation type is not supported for S3 Vectors |
| exact, manager e005 (4 clauses) | 100 | 0 | applied | q001; unfiltered: 72/100 denied |
| exact, director e003 (4 clauses) | 100 | 0 | applied | q002; unfiltered: 41/100 denied |
| exact, hr_partner e002 (5 clauses) | 100 | 0 | applied | q003; unfiltered: 30/100 denied |
| exact, subject e017 (3 clauses) | 66 | 0 | applied | q004; unfiltered: 67/100 denied; all 66 visible chunks returned |
| exact, peer e043 (3 clauses) | 66 | 0 | applied | q005; unfiltered: 87/100 denied; all 66 visible chunks returned |
| exact, other_manager e014 (4 clauses) | 100 | 0 | applied | q018; unfiltered: 92/100 denied |
| overrideSearchType HYBRID | 0 | 0 | error | An error occurred (ValidationException) when calling the Retrieve operation: HYBRID search type is not supported for search operation on index KHMQZRSY9Z. Retry |
