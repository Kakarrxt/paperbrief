# Sources and packs

## Packs

`paperbrief packs` lists the built-in packs; `paperbrief sources list --pack NAME` shows their feeds; `paperbrief sources check` fetches every feed once.

| Pack | What it covers |
|---|---|
| `biomed` | Nature, Science, Cell, Nature Medicine/Biotechnology/Methods/Genetics, Cell Press journals, eLife, PLOS Biology, Nature Communications, Science Advances, bioRxiv |
| `cancer` | Nature Cancer, Cancer Cell, Cancer Discovery, JCO, Nature Reviews Cancer and Clinical Oncology, npj Precision Oncology, bioRxiv/medRxiv oncology |
| `comp-path` | npj Digital Medicine, Nature Biomedical Engineering, Medical Image Analysis, IEEE TMI, Lancet Digital Health, Modern Pathology, arXiv eess.IV, bioRxiv/medRxiv pathology and imaging |
| `neuroscience` | Nature Neuroscience, Nature Reviews Neuroscience, Neuron, Journal of Neuroscience, bioRxiv neuroscience, arXiv q-bio.NC |
| `ml` | arXiv cs.LG/stat.ML/cs.CV/cs.AI/cs.CL, Hugging Face trending, Nature Machine Intelligence, JMLR |
| `cs` | arXiv systems, databases, security, software engineering, programming languages, HCI; Communications of the ACM |
| `chemistry` | Nature Chemistry, Nature Catalysis, Chem, JACS, Angewandte Chemie, ChemRxiv |
| `physics` | Nature Physics, PRL, PRX, Reviews of Modern Physics, arXiv cond-mat, quant-ph, astro-ph, hep |
| `earth` | Nature Geoscience, Nature Climate Change, GRL, AGU Advances, EarthArXiv, arXiv ao-ph/geo-ph |
| `social-science` | Nature Human Behaviour, American Sociological Review, SocArXiv, Science Advances |
| `economics` | American Economic Review, QJE, Econometrica, NBER working papers, arXiv econ |
| `psychology` | Psychological Science, Nature Reviews Psychology, Nature Human Behaviour, PsyArXiv |

Monthly journals often have no new papers on a given day; that is normal.

## Adding sources

```yaml
sources:
  journals: ["Nature Physics", "0002-8282"]           # by name (first Crossref match) or ISSN
  feeds:
    - {name: Lab blog, type: rss, url: "https://example.org/feed.xml"}
    - {name: arXiv robotics, type: arxiv, categories: [cs.RO], filter: true}
    - {name: medRxiv epidemiology, type: rxiv, server: medrxiv, categories: [epidemiology]}
    - {name: Spatial omics (OpenAlex), type: openalex, query: "spatial transcriptomics"}
    - {name: OpenAlex field 17, type: openalex, filters: ["primary_topic.field.id:17"]}
    - {name: PubMed sepsis, type: pubmed, query: "sepsis[Title] AND machine learning"}
    - {name: SSRN, type: crossref, prefix: "10.2139", filter: true}
    - {name: HF trending, type: huggingface, min_upvotes: 20, top: 5}
```

**Finding feeds:**
- **Nature journals:** `https://www.nature.com/<code>.rss`, where `<code>` is the short name in the journal's URL.
- **Cell Press:** `https://www.cell.com/<journal>/inpress.rss`.
- **Science family:** `https://www.science.org/action/showFeed?type=etoc&feed=rss&jc=<code>`.
- **Elsevier (ScienceDirect):** `https://rss.sciencedirect.com/publication/science/<ISSN without dash>`.
- **Any journal without RSS:** use `journals:`, which reads Crossref.
- **Preprint servers on Crossref:** use their DOI prefix (`crossref` + `prefix`). Examples: ChemRxiv `10.26434`, PsyArXiv `10.31234`, SocArXiv `10.31235`, EarthArXiv `10.31223`, SSRN `10.2139`.

Some publishers block scripts (they answer 403 or a challenge page). `sources check` shows those; use `journals:` (Crossref) for them instead.

## Contributing a pack

Add `src/paperbrief/packs/<name>.yaml` with a `description` and `feeds`, run `paperbrief sources check --pack <name>`, and open a pull request. See [CONTRIBUTING.md](../CONTRIBUTING.md).
