# Lobbying Mapper

Map lobbying and influence relationships around Finnish legislative cases using open government data.

Given a legislative project (e.g. a government proposal), this tool collects data from multiple public registers, resolves entities across them, and produces an influence graph showing who lobbied whom, through which channels, and what they said in public consultations.

## What it does

Pick a Finnish legislative case by its project code (e.g. `YM057:00/2023`) and one or more organizations of interest. The tool will:

1. **Fetch the legislative case** from [Hankeikkuna](https://hankeikkuna.fi) (government project register) — project metadata, milestones, working groups
2. **Fetch lobbying activities** from [Avoimuusrekisteri](https://avoimuusrekisteri.fi) (transparency register) — which organizations lobbied on the topic, who they contacted, through which methods
3. **Fetch consultation responses** from [Lausuntopalvelu](https://lausuntopalvelu.fi) (consultation service) — who responded, what they said, full answer texts
4. **Build an influence graph** linking organizations, lobbying targets, consultation respondents, and the legislative proposal
5. **Resolve entities** across data sources — the same organization may appear as a lobbying registrant (by Y-tunnus) and a consultation respondent (by person name). The tool matches them using business IDs, name matching, and answer text analysis
6. **Generate an interactive HTML report** with a network visualization (Cytoscape.js), organization profiles, consultation details, and a project timeline

## Example output

The report is a self-contained HTML file you can open in any browser. It includes:

- Key statistics (organizations tracked, consultation respondents, lobbying activities)
- Interactive network graph with click-to-inspect detail panel showing full texts
- Organization lobbying profiles with topic relevance highlighting
- Consultation round summary
- Project timeline with milestones

## Data sources

All data comes from public Finnish government APIs. No authentication required.

| Source | What it provides | License |
|--------|-----------------|---------|
| [Hankeikkuna](https://api.hankeikkuna.fi) | Legislative projects, milestones, working groups | CC BY 4.0 |
| [Avoimuusrekisteri](https://public.api.avoimuusrekisteri.fi) | Lobbying registrations, activity notifications, contact targets | CC BY 4.0 |
| [Lausuntopalvelu](https://www.lausuntopalvelu.fi) | Consultation proposals, participants, questions, answers | Public |

See `references/api-reference.md` for endpoint details and data models.

## Usage

### Prerequisites

Python 3.12+ and the following packages:

```bash
pip install requests networkx
```

### Quick start

```bash
# 1. Fetch case metadata
python3 scripts/fetch_case.py --tunnus "YM057:00/2023" --data-dir data/YM057-00-2023/

# 2. Fetch lobbying activities for specific organizations
python3 scripts/fetch_lobbying.py \
  --orgs "MTK,Energiateollisuus ry" \
  --project-codes "YM057:00/2023" \
  --keywords "alueidenkäyttölaki" \
  --data-dir data/YM057-00-2023/

# 3. Fetch consultation responses (can be slow — thousands of answers)
python3 scripts/fetch_consultation.py \
  --search "alueidenkäyttölaki" \
  --data-dir data/YM057-00-2023/

# 4. Build the influence graph
python3 scripts/build_graph.py \
  --data-dir data/YM057-00-2023/ \
  --orgs "MTK,Energiateollisuus ry"

# 5. Generate the HTML report
python3 scripts/render_report.py --data-dir data/YM057-00-2023/

# 6. (Optional) Export for Gephi or other tools
python3 scripts/export_graph.py \
  --graph data/YM057-00-2023/output/graph.json \
  --format all
```

### As an AI agent skill

This tool was built as a skill for [Claude Code](https://docs.anthropic.com/en/docs/claude-code). The `SKILL.md` file contains structured instructions that an AI agent can follow to run the full pipeline. Place it in your agent's skills directory and ask it to "map lobbying around [law name]".

## Determinism and inference

The pipeline is designed to be as deterministic as possible — most steps are scripted and produce the same output given the same input. However, some steps involve heuristics or require human/AI judgment.

### Fully deterministic

- **Data fetching** (steps 1–3) — API calls with fixed parameters, no interpretation. Same query always returns the same data (modulo register updates).
- **Graph construction** — Nodes and edges are created mechanically from the fetched JSON. No filtering or scoring decisions.
- **Topic relevance: project code matching** — When `contactTopicProject.projectId` matches the target project code, it's an exact string comparison.
- **Graph export** — Conversion to GraphML/GEXF/Cytoscape JSON is a mechanical format transformation.
- **Report rendering** — HTML generation from graph data is deterministic. The Cytoscape.js layout uses a deterministic algorithm (fcose), though node positions may vary slightly between runs.

### Heuristic / requires judgment

- **Organization search** — Finding organizations in Avoimuusrekisteri uses substring matching and fuzzy string similarity (SequenceMatcher, threshold 0.75). This can produce false positives (e.g. "Meriteollisuus" matching a search for "Energiateollisuus") or miss organizations with unexpected name variants.
- **Topic relevance: keyword matching** — The secondary filter matches free-text topic descriptions against user-provided keywords. Choosing the right keywords is a judgment call, and the matching is simple substring search — no stemming, no synonyms.
- **Entity resolution: answer text scanning** — Linking consultation respondents to organizations by scanning the first 500 characters of their answer for org names. This exploits a Finnish convention ("X ry kiittää mahdollisuudesta lausua...") but is not guaranteed to work for all respondents.
- **Entity resolution: fuzzy name matching** — Fallback matching between org names and participant names using string similarity (threshold 0.7).
- **Choosing which organizations and keywords to track** — The initial selection of target organizations and search keywords is not automated. When used as an AI agent skill, the agent decides these based on the user's request and its understanding of the legislative context.
- **Focused graph extraction** — The report filters the full graph to show only focus organizations and their direct connections. This editorial decision about what to show vs. hide affects how the influence network is perceived.

## Known shortcomings

- **Entity resolution is heuristic.** Linking consultation respondents to organizations relies on scanning the opening of their answer text for org names (e.g. "Energiateollisuus ry kiittää mahdollisuudesta lausua..."). This is a Finnish convention but not universal — some respondents don't identify their organization in the text, and some submit as individuals.

- **Lausuntopalvelu doesn't expose organization names.** The API only provides person names (`FirstName`, `LastName`) for consultation participants, not their organizational affiliation. This is the root cause of the entity resolution challenge above.

- **MTK regional branch noise.** Organizations like MTK have ~15 regional branches, all matching the search term "MTK". This creates redundant entity resolution links (every regional branch links to the same respondent). The graph handles it but the visualization can be cluttered.

- **Avoimuusrekisteri doesn't reliably link activities to specific legislation.** Lobbying activity notifications have an optional `contactTopicProject` field, but organizations are not required to fill it in — and many don't. When the project code is present, we get an exact match. When it's missing, we fall back to keyword matching on free-text topic descriptions, which is imprecise. Activities that describe their topic in vague or unexpected terms will be missed. This is a fundamental data quality limitation of the register itself.

- **No Eduskunta data yet.** Parliamentary data (committee hearings, expert statements, plenary debates) is not yet integrated. This requires an HE number (government proposal number) which is assigned late in the legislative process.

- **Consultation search can be imprecise.** Finding the right Lausuntopalvelu proposal requires a keyword search or a known proposal UUID. The search API sometimes returns unexpected results.

- **Single-case scope.** Each run analyzes one legislative case. Cross-case analysis (e.g. "show me everything MTK lobbied on in 2024") requires multiple runs and manual synthesis.

## Future development

- **Positional analysis** — Use NLP/LLM to classify consultation responses as support/oppose/amend and extract key arguments
- **Eduskunta integration** — Expert statements and committee hearing records from the parliament's open data API
- **Person register** — Track individual experts who appear across lobbying notifications, consultation responses, and parliamentary hearings
- **Coalition detection** — Apply community detection algorithms to identify advocacy coalitions from the influence graph
- **Temporal analysis** — Timeline visualization showing how influence activities map to legislative phases
- **Cross-case analysis** — Compare influence patterns across multiple legislative cases
- **LLM-driven topic classification** — Replace keyword matching with semantic classification for more accurate activity-to-case linking

## Attribution

When publishing results based on this tool, include:

- "Valtiontalouden tarkastusvirasto, Avoimuusrekisterin tietoaineisto, CC BY 4.0"
- "Lausuntopalvelu.fi, Oikeusministeriö"
- "Valtioneuvoston hankeikkuna, CC BY 4.0"
- "Eduskunnan avoin data, CC BY 4.0" (when used)

## License

MIT
