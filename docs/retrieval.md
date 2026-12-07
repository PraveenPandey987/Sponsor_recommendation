# Taxonomy and semantic retrieval experiment

E7 issue [#43](https://github.com/PraveenPandey987/Sponsor_recommendation/issues/43) measures whether semantic retrieval surfaces relevant creators beyond the existing Track B searches. All reference videos, relevance labels, reviewed evidence and search responses in this experiment are synthetic. The scoring package is the existing E3 test fixture.

## Propose and confirm a product profile

Run these commands from the repository root in the project environment.

```sh
python manage.py retrieval_experiment draft contracts/retrieval/seller.json
python manage.py retrieval_experiment draft contracts/retrieval/seller.json --gemini
```

The first command uses the local taxonomy subset. The second uses the configured `GEMINI_API_KEY` and `GEMINI_MODEL` to send the seller's inputs and permitted categories to Gemini Flash. An assistant-generated draft includes the actual model version reported by the provider (or requested model when absent) and the prompt version. Supply JSON strings for `description`, `price` including currency, and `buyer`. Optional seller-provided problem, activity, languages and translated phrases take precedence over suggestions. Missing problem or activity appears as JSON null.

The command prints editable brief details. Through the existing authenticated brief API, the owner can merge desired fields into a new draft (`POST /api/briefs/`) or edit their existing draft (`PATCH /api/briefs/{id}/`). Replace or clear any taxonomy associations with a `taxonomy` object. The existing approval endpoint (`POST /api/briefs/{id}/approve/`) validates the full brief and taxonomy IDs and versions. Discovery uses that approved revision and its owner-edited search phrases. Generating suggestions alone creates no brief, run or approval.

| Included source | Pinned version | Example ID and category |
|---|---|---|
| [Google Product Taxonomy](https://www.google.com/basepages/producttype/taxonomy-with-ids.en-US.txt) | 2021-09-21 | 2526 Facial Cleansers |
| [IAB Ad Product Taxonomy](https://github.com/InteractiveAdvertisingBureau/Taxonomies/blob/main/Ad%20Product%20Taxonomies/Ad%20Product%20Taxonomy%202.0.tsv) | 2.0 | 1244 Skin Care |
| [IAB Content Taxonomy](https://github.com/InteractiveAdvertisingBureau/Taxonomies/blob/main/Content%20Taxonomies/Content%20Taxonomy%203.0.tsv) | 3.0 | 559 Skin Care |

The repository pins the listed editions and a small selection of categories for cleansers and sunscreen in `pilot/product_profiles.py`. IDs outside the subset receive no mapping. An owner can retain an empty mapping.

## Replay the comparison

```sh
python manage.py retrieval_experiment replay contracts/retrieval/reference.json --scales contracts/e3/fixture_profile.json
```

For each brief, the baseline regenerates the application's buyer-language problem and activity queries and replays their recorded video IDs. The variant keeps those hits and adds videos from the same language pool whose concept vectors have cosine similarity ≥0.70 to a query. The offline reference encoder maps English and Hindi synonyms to six fixed concepts. Version `multilingual-concept-v1` and a SHA-256 digest pin the vocabulary and threshold. Every result carries its creator ID, originating buyer-language query and kind. Each semantic hit also carries the model version and cosine. Relevance labels are read *after* retrieval.

| Reference brief | Language | Pool | Baseline relevant / retrieved | Variant relevant / retrieved | Additional relevant | Additional irrelevant |
|---|---|---:|---:|---:|---|---|
| Cleanser | English | 4 | 1/1 | 2/3 | en-paraphrase | en-oil-paint |
| Cleanser | Hindi | 3 | 1/1 | 2/2 | hi-paraphrase | — |
| Workstation ergonomics | English | 3 | 1/1 | 2/3 | desk-en-forearm | desk-en-showcase |
| Workstation ergonomics | Hindi | 2 | 1/1 | 2/2 | desk-hi-key | — |

Oil paint shares vocabulary with oily skin. Keyboard lighting shares vocabulary with desk work. Both illustrate how a relevant concept match can produce an irrelevant video. The four English/Hindi additions labeled relevant exercise paraphrase retrieval in this small pool. Real enrollment data and independent labels would be needed to estimate pilot discovery value.

The experiment separately runs both sets of retrieved creators through the existing E3 `rank_candidates` function on the supplied frozen assessments and reviews. Across four shared scored creators, the reproduced scores rounded to two decimals were 34.91 in Bucket 1 and 68.54 in Bucket 2. Each complete component breakdown matched across the two runs. Additional retrieved videos can enter review through the usual qualification process. Semantic similarity contributes zero ranking points.
