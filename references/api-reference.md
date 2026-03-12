# API Reference for Finnish Legislative Lobbying Data

## 1. Hankeikkuna (Government Project Register)

**Base URL:** `https://api.hankeikkuna.fi/api/v2`
**Auth:** None | **License:** CC BY 4.0

### Endpoints
- `POST /kohteet/haku` — Search projects
  - Body: `{"tunnus": ["YM057:00/2023"], "size": 5}` or `{"teksti": "search term"}`
  - Key fields: `tunnus` (array), `teksti` (free text), `tyyppi` (HANKE/LAINSAADANTO/TOIMIELIN/STRATEGIA), `tila` (SUUNNITTEILLA/KAYNNISSA/PAATTYNYT), `size` (1-10000)
- `GET /kohteet/uuid/{uuid}` — Get project detail

### Response structure
Project contains: `tunnus`, `nimi` (fi/sv/en), `kuvaus`, `tila`, `valmisteluvaihe`, `etapit` (milestones), `jasenet` (members), `asettaja` (setter ministry), `heNumero` (HE number if assigned)

---

## 2. Avoimuusrekisteri (Transparency Register)

**Base URL:** `https://public.api.avoimuusrekisteri.fi`
**Auth:** None | **License:** CC BY 4.0 | **Rate limits:** Light use only

### Endpoints
- `GET /open-data-register-notification` — All org registrations
- `GET /open-data-register-notification/company/{companyId}` — By Y-tunnus
- `GET /open-data-activity-notification` — All activity notifications (large, slow)
- `GET /open-data-activity-notification/company/{companyId}` — By Y-tunnus
- `GET /open-data-activity-notification/term/{termId}` — By reporting term
- `GET /open-data-target/targets` — All lobbying targets (ministries, parliament)
- `GET /open-data-term` — Current reporting term
- `GET /open-data-term/all` — All terms

### Activity notification structure
```json
{
  "companyId": "Y-tunnus",
  "companyName": "...",
  "topics": [{
    "activityType": "direct|indirect|support",
    "contactTopicOther": "free text topic",
    "contactTopicProject": "project reference",
    "contactedTargets": [{
      "contactedTargetId": 1234,
      "contactMethods": ["meeting", "mail", "phone", "event"]
    }]
  }]
}
```

### Attribution
"Valtiontalouden tarkastusvirasto, Avoimuusrekisterin tietoaineisto, CC BY 4.0"

---

## 3. Lausuntopalvelu (Consultation Service)

**Base URL:** `https://www.lausuntopalvelu.fi/api/v1/Lausuntopalvelu.svc`
**Protocol:** OData v2.0 (returns XML) | **Auth:** None

### Endpoints
- `GET /Proposals` — List/search proposals
  - `$filter=substringof('keyword',Name)` — Search by name
  - `$orderby=PublishedOn desc` — Sort
  - `$top=N&$skip=N` — Pagination
- `GET /Proposals(guid'{id}')` — Single proposal
- `GET /Proposals(guid'{id}')/Participants` — Invited respondents
- `GET /Proposals(guid'{id}')/Questions` — Consultation questions
- `GET /Proposals(guid'{id}')/Answers` — Submitted responses
- `GET /Proposals(guid'{id}')/Reports` — Published reports

### Key fields
- Proposal: `Id` (GUID), `Name`, `Goals`, `Deadline`, `OrganizationName`
- Participant: `Id`, `FirstName`, `LastName`, `Email`, `RespondingStarted/Ended`
- Answer: `ParticipantId`, `QuestionId`, `TextAnswer`, `AttachedTextAnswer`

---

## 4. Eduskunta (Parliament) — future use

**Base URL:** `https://avoindata.eduskunta.fi/api/v1`
**Auth:** None | **License:** CC BY 4.0

### Endpoints
- `GET /tables/VaskiData/rows` — Parliamentary documents (filter by column)
- `GET /tables/SaliDBAanestys/rows` — Voting records
- Expert statements: Excel downloads only (not via API)

### Query pattern
```
/tables/{table}/rows?columnName=X&columnValue=%keyword%&page=0&perPage=10
```

Use `%25` for wildcard `%` in URLs.
