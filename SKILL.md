---
name: lobbying-mapper
description: Map lobbying and influence relationships around Finnish legislative cases. Use when asked to analyze who influenced a law, map advocacy coalitions, track lobbying activities, or build influence graphs for Finnish legislation. Collects data from Hankeikkuna (government projects), Avoimuusrekisteri (transparency register), and Lausuntopalvelu (consultation service), then builds a typed graph database. Triggers on phrases like "map lobbying", "influence graph", "who lobbied", "advocacy coalition", "transparency analysis", "legislative influence".
---

# Lobbying Mapper

Map influence relationships around Finnish legislative cases by collecting data from public APIs and building typed graphs.

## Workflow

### 1. Identify the case

Get the **tunnus** (project code) from the user, e.g. `YM057:00/2023`. If only a law name is given, search Hankeikkuna:

```bash
python3 scripts/fetch_case.py --tunnus "YM057:00/2023" --data-dir data/lobbying/YM057-00-2023/
```

This fetches project metadata, milestones, and working group members. Check if an HE number exists (needed for Eduskunta data later).

### 2. Fetch lobbying activities

```bash
python3 scripts/fetch_lobbying.py \
  --orgs "MTK,Energiateollisuus ry" \
  --project-codes "YM057:00/2023,YM074:00/2023" \
  --keywords "alueidenkäyttölaki" \
  --data-dir data/lobbying/YM057-00-2023/
```

- Searches Avoimuusrekisteri for matching organizations (exact + fuzzy name match)
- Fetches activity notifications per org (by Y-tunnus)
- **Primary filter**: matches `contactTopicProject.projectId` against given project codes (exact match)
- **Secondary filter**: keyword match on free-text topic fields (for topics without a project code)
- Each topic is tagged with relevance: `direct` (project code match), `related` (keyword match), or `none` (skipped)
- Note: MTK has ~15 regional branches; the script finds them all
- Use `--include-all-activities` to skip filtering and get full org lobbying profiles

### 3. Fetch consultation responses

```bash
python3 scripts/fetch_consultation.py \
  --search "alueidenkäyttölaki" \
  --orgs "MTK,Energiateollisuus ry" \
  --data-dir data/lobbying/YM057-00-2023/
```

Or with a known proposal ID:
```bash
python3 scripts/fetch_consultation.py \
  --proposal-id "e92c21ba-a798-43a0-9fe1-1ba4b63ca95c" \
  --data-dir data/lobbying/YM057-00-2023/
```

- Fetches proposal, participants, questions, and answers from Lausuntopalvelu
- Answer texts are saved for future positional analysis
- Use `--skip-answers` for faster runs when answers aren't needed

### 4. Build the influence graph

```bash
python3 scripts/build_graph.py \
  --data-dir data/lobbying/YM057-00-2023/ \
  --orgs "MTK,Energiateollisuus ry"
```

- Combines all data sources into a typed node/edge graph
- Resolves entities across sources (Y-tunnus + fuzzy name matching)
- Output: `data/lobbying/YM057-00-2023/output/graph.json`

### 5. Export for analysis/visualization

```bash
python3 scripts/export_graph.py \
  --graph data/lobbying/YM057-00-2023/output/graph.json \
  --format all
```

Formats: `graphml` (Gephi/yEd), `gexf` (Gephi), `cytoscape` (web viz), `all`

### 6. Generate HTML report

```bash
python3 scripts/render_report.py \
  --data-dir data/lobbying/YM057-00-2023/
```

Produces a self-contained `report.html` with:
- Case summary and key stats
- Interactive network graph (Cytoscape.js, focused on target orgs)
- Organization lobbying profiles with highlighted topics
- Consultation round details
- Project timeline

The graph is filtered to show only focus organizations and their direct connections (targets, proposal, milestones). Open in any browser.

## Graph Schema

### Node types
| Type | Description | Key props |
|------|-------------|-----------|
| `proposal` | Legislative case | tunnus, status, phase, he_number |
| `organization` | Lobbying org | company_id (Y-tunnus) |
| `ministry` | Government ministry | — |
| `consultation` | Consultation round | deadline, participants_count |
| `participant` | Consultation respondent | responded, answer_count |
| `event` | Project milestone | event_type, phase, start, end |
| `person` | Working group member | role, organization |
| `lobbying_target` | Contacted institution | — |

### Edge types
| Type | From → To | Source |
|------|-----------|--------|
| `authored` | ministry → proposal | Hankeikkuna |
| `has_milestone` | proposal → event | Hankeikkuna |
| `working_group_member` | person → proposal | Hankeikkuna |
| `lobbied` | organization → proposal | Avoimuusrekisteri |
| `contacted` | organization → lobbying_target | Avoimuusrekisteri |
| `has_consultation` | proposal → consultation | Lausuntopalvelu |
| `invited` | consultation → participant | Lausuntopalvelu |
| `responded` | participant → consultation | Lausuntopalvelu |
| `same_entity` | organization → participant | Entity resolution |

## Data directories

- Raw data: `data/lobbying/<case-slug>/`
- Graph output: `data/lobbying/<case-slug>/output/`

## Dependencies

Install via uv: `requests`, `networkx`, `openpyxl` (future)

```bash
uv pip install requests networkx openpyxl
```

## API reference

See `references/api-reference.md` for endpoint details, data models, and attribution requirements.

## Attribution

Always include when publishing results:
- "Valtiontalouden tarkastusvirasto, Avoimuusrekisterin tietoaineisto, CC BY 4.0"
- "Lausuntopalvelu.fi, Oikeusministeriö"
- "Valtioneuvoston hankeikkuna, CC BY 4.0"
- "Eduskunnan avoin data, CC BY 4.0" (when used)

## TODO / Future

- **Topic relevance filtering**: Currently keyword-based. Future: LLM-driven topic classification to match lobbying activities to specific bills
- **Positional analysis**: Analyze consultation response texts to extract org positions (support/oppose/amend)
- **Eduskunta integration**: Expert statements + committee hearings (requires HE number)
- **Person register**: Track individual experts across lobbying, consultations, and hearings
- **Temporal analysis**: Timeline visualization of influence across legislative phases
- **Web visualization**: Interactive graph viewer (Cytoscape.js or D3.js)
- **Coalition detection**: Network analysis to identify advocacy coalitions (community detection algorithms)
