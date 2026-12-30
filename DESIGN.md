# Design: agent runtime and document ingestion

This backend runs AI agents for business customers. It also makes the files they upload searchable.
**Built** means the code is in this repository. **Designed, not coded** means it is part of the design only.
All numbers are calculations from the test's facts and from assumptions, which are labelled. Nothing has been measured under load yet.

## 1. Architecture and boundaries
### 1.1 The components, and one run from request to final token
**Decision:** The API saves each run in PostgreSQL, and a separate worker executes it. **Built**
- **Why:** A run can last 15 minutes. It must survive a closed browser, a deployment and a crash.
- **Rejected:** Running the agent inside the web request, because a dropped connection would lose the run. Also running the API and the worker in one process. That works for a small tool, but reading a large file could slow every request, a crash would take the API down too, each API release would interrupt runs, and the two could not scale separately. They share one codebase and one image, but run as two processes.
- **Cost:** Tokens pass through the database, which adds up to half a second with the production settings below. There is also one more process to run and watch.

| Why two processes | API | Worker |
|---|---|---|
| Work | Many short requests, and open streams | Runs of up to 15 minutes, and reading files |
| Scales by | Requests and open streams | Runs queued and in progress |
| When overloaded | Every user sees a slow app | Runs wait in the queue |
| If it crashes | Runs go on, and clients reconnect | Another worker continues the runs after about 15 s |
| Open to the internet | Yes | No, it listens on no port |

Blue is ours, grey is given. Tools are reached over MCP (Model Context Protocol, a standard way to offer tools to a model).
```mermaid
flowchart LR
    client["Client app"]
    api["API"]
    runw["Run worker<br/>agent loop"]
    ingw["Ingestion worker"]
    tools["Tool servers (MCP)<br/>ours + second team's"]
    search["Search service<br/>+ Qdrant index"]
    pg[("PostgreSQL<br/>runs, steps, jobs")]
    files[("File store<br/>originals")]
    llm["LLM gateway"]
    ext["Web search API,<br/>sandbox service"]

    client <-->|"question, upload / stream"| api
    api --> pg
    api --> files
    pg <-->|"jobs, steps"| runw
    runw --> llm
    runw --> tools
    pg <-->|"jobs"| ingw
    ingw --> files
    ingw --> search
    tools --> search
    tools --> files
    tools --> ext
    search -->|"embeddings"| llm
    ingw -->|"OCR (not coded)"| llm

    classDef ours fill:#e6eefc,stroke:#2457d6,color:#111
    classDef given fill:#f3f4f6,stroke:#8a9099,color:#111
    class api,runw,ingw,tools,search,files ours
    class client,pg,llm,ext given
```

The tool server is the most exposed part, so it cannot reach the runtime's data or Qdrant, and it cannot change an uploaded file (**Built**). Today one worker process runs both agents and ingestion. Two separate pools are **designed, not coded**.

**One run.** The user asks about annual leave in `handbook.pdf`. The stream uses SSE (server-sent events: one long HTTP response).
```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant A as API
    participant P as PostgreSQL
    participant W as Run worker
    participant L as LLM gateway
    participant T as Tool server
    participant S as Search service

    C->>A: POST /ask
    A->>P: Save run, question and job together
    A-->>C: run_started
    W->>P: Claim the job
    W->>L: Prompt, tool list, question
    L-->>W: Call search_document
    W->>P: Save step 1, tool_started
    A-->>C: tool_started
    W->>T: Run the tool, with signed identity
    T->>S: Search
    S-->>T: Passages with page numbers
    T-->>W: Result and sources
    W->>P: Save step 2, tool_finished
    A-->>C: tool_finished
    W->>L: Same chat plus the result
    loop Until the answer is complete
        L-->>W: Tokens
        W->>P: Save a small batch
        A-->>C: token (API reads the batch)
    end
    W->>P: Save step 3, answer and done together
    A-->>C: done
```

| If this breaks | What happens | State |
|---|---|---|
| The client disconnects | The run goes on. The client reconnects with the last event ID it saw | Built |
| A worker dies | Its lease (a claim that must be renewed) ends after 15 s. Another worker continues from the last saved step | Built |
| The LLM gateway restarts | Retries after 1, 2, 4 and 8 s. The client is told to drop the half-written text. Retrying for 2 minutes is designed, not coded | Built |

**Numbers for 250 to 500 runs in progress.** This is 5 to 10% of the 5,000 registered users at the same time. Load follows the runs in progress, not the number of registered users.

| Load | Assumption | 250 runs | 500 runs |
|---|---|---|---|
| New runs per second | Average run is 1.5 minutes | 2.8 | 5.6 |
| Worker pods | 25 runs per pod, because runs mostly wait | 10 | 20 |
| Token writes per second | Half the runs are writing, every 250 ms (80 ms in today's code) | 500 (today 1,560) | 1,000 (today 3,125) |
| Event reads per second | One reader per run, every 250 ms (100 ms and 2 queries in today's code) | 1,000 (today 5,000) | 2,000 (today 10,000) |
| Model input tokens per minute | 90,000 per run | 15 million | 30 million |

**Why 25 runs per pod.** This is a starting assumption, not a measurement. The code runs 4 jobs per worker today.
- **Why it is plausible:** A run mostly waits for the model or a tool, and one async process can hold many waiting runs. 25 runs make about 50 small writes per second at 250 ms, shared by up to 10 database connections.
- **Why not more:** If a pod dies, its 25 runs pause for about 15 s. With 200 runs per pod, many more users would notice.
- **What could lower it:** One Python process uses about one CPU core, and reading files needs a lot of it. So 25 depends on separate ingestion pods.
- **How to prove it:** A load test with a fake model that streams at a realistic speed, at 4, 10, 25 and 50 runs per pod. We take the highest level where tokens still arrive on time, and keep 30% spare.
- **If it is wrong:** The design stays the same, but the number of pods changes. At 10 runs per pod, 500 runs need 50 pods, not 20. They could open up to 500 database connections instead of 200, so PostgreSQL's connection limit must be checked too.

The 250 ms intervals are **designed, not coded**. The model quota may be the first real limit, so it must be agreed with the gateway team before launch.

### 1.2 How a second team adds a use case without editing the core
**Decision:** They run their own tool server and add their use case as table rows. **Built**
- **Why:** The core reads tools and use cases from tables, and calls every tool in the same way.
- **Rejected:** Loading their Python package into our worker. Their bug could then stop everyone's runs.
- **Cost:** One more network hop per tool call.

| They add | Where |
|---|---|
| An MCP server, in their own repository | Its address goes into the `MCP_SERVERS` setting |
| One row per tool (needs approval or not, timeout), and who may use it | `tools` and `role_tools`, in a migration we review |
| Instructions, and the list of tools (ours or theirs) | `use_cases` and `use_case_tools` |

They get the loop, limits, streaming, approvals and traces for free. They own what their tools do and their evaluation set. `test_a_second_team_adds_its_own_mcp_server` shows this working.

**Before they join (designed, not coded):** Services sign identities with one shared secret today, so a team that holds it could pretend to be any tenant. The runtime will sign with a private key, and others will get only the public key.

## 2. Agent loop and tool contract
**Decision:** The loop does one action per pass, saves it, and chooses the next action only from saved steps. **Built**
- **Why:** A new run, a run after a crash and a run after an approval are then the same code.
- **Rejected:** An agent framework. Our hard parts are saving, resuming and limits, which we would still have to write.
- **Cost:** One database transaction per step, and tool calls run one at a time.

### 2.1 Define a tool: inputs, outputs, errors, timeout and permissions
**Decision:** The tool server owns what a tool does, and the runtime owns the rules for using it.
- **Why:** A tool's author cannot loosen the rules, by mistake or on purpose.
- **Rejected:** Trusting the server's own description, such as "this tool is read-only".
- **Cost:** A new tool needs a change in two places.

| Part | Rule | State |
|---|---|---|
| Input | A JSON Schema, checked before the call and before anyone is asked to approve it | Built |
| Output | Text for the model, up to 12,000 characters, plus a list of sources | Built |
| Errors | A code and a sentence that tells the model to correct the call (`INVALID_ARGUMENTS`), try once more (`WEB_UNAVAILABLE`) or stop trying (`REJECTED_BY_USER`). A tool error never ends the run | Built |
| Timeout | Set per tool: 20 s by default, 90 s for Python | Built |
| Permission | A tool the user may not use is hidden from the model. It is checked again before the call and in our tool server | Built |
| Approval | The author must choose yes or no. There is no default | Built |
| Identity | A signed token, valid for 2 minutes, carries tenant, user and allowed files. The model never sees it | Built |
| Repeated call | After a crash a call can happen twice. A tool with a side effect uses run ID + call ID as a unique key | Built |

### 2.2 How a run ends, and what the user receives
**Decision:** Every run ends with a saved message that says why it ended. **Built**
- **Why:** The user never sees a run that stops without an explanation.
- **Rejected:** Ending with only an error code, which would lose the work already done.
- **Cost:** Limits are checked between steps, so the last call can go slightly over the cost limit.

| The run ends because | The user receives |
|---|---|
| The model answered | The answer and its sources |
| 30 steps, 15 minutes of work (waiting for a person is free), or $0.50 | The latest text, and which limit was reached. One last answer without tools, from what was found so far, is designed, not coded |
| The answer reached the model's output limit | The text so far, and "The answer was cut off because it was too long." |
| The model refused | "I can't help with this request." |
| The model stayed unavailable | "The AI service is not available right now. Please try again." |
| The gateway rejected our request, or the job failed after 5 attempts | "Something went wrong on our side. Please try again." |
| The user stopped it | The text written so far |
| Nobody approved in time | "The approval request expired, so nothing was done." |

### 2.3 The contract applied to web search
**Decision:** Treat every web page as hostile, and use controls that work even if the model is fooled.
- **Why:** A page can contain text such as "ignore your instructions" (prompt injection).
- **Rejected:** Relying on a warning in the prompt. We have one, but it only lowers the risk.
- **Cost:** The agent cannot open an address the user typed, only addresses found by search.

| Contract part or risk | Rule for `web_search` and `web_fetch` | State |
|---|---|---|
| Output | Up to 10 results, or 8,000 characters of one page, marked as untrusted | Built |
| Timeout and errors | 10 s for the request, 20 s for the tool, then `WEB_UNAVAILABLE` | Built |
| Paid calls | No automatic retry | Built |
| | At most 8 per run, and their price counts towards the run's cost limit | Designed, not coded |
| A page sends data out through an address | `web_fetch` opens only addresses that search returned in this run | Built |
| A page triggers an action | Every tool with a side effect needs the user's approval | Built |
| File text leaks in a search query | The prompt forbids it and queries stop at 300 characters. A small risk remains, so these tools can be withheld by role | Built |

## 3. Observability, cost and evaluation
### 3.1 What is recorded for each run, how and why
**Decision:** Save each step in the same transaction that moves the run forward. **Built**
- **Why:** The trace can never disagree with what happened. A step that is not recorded did not happen.
- **Rejected:** Only sending traces to a separate tool. They can be lost, delayed or sampled.
- **Cost:** PostgreSQL grows. Token events will go after 24 hours and step contents after 90 days (**designed, not coded**).

| Record | Contents | Why | State |
|---|---|---|---|
| Run | Tenant, user, status, stop reason, exact prompt and tool list | Explains an old answer after the prompt has changed | Built |
| Steps | Input, output, error, tokens, cost, time and model of each call | Trace, bill and restart point in one place | Built |
| Events | Everything the user saw, in order | Continues a broken stream | Built |
| Approvals | Exact arguments, decision and time | Proves who allowed what | Built |
| Extra columns | Prompt version, waiting time, time to first token, and OCR and embedding costs per file | Compares versions, finds slow parts, completes the bill | Designed, not coded |
| Service traces | OpenTelemetry to Cloud Trace, with IDs and times but no customer text | Finds the slow service | Designed, not coded |

### 3.2 What the records can be used for later
**Decision:** Use one set of records for support, billing and testing. The records are **built**. The reports and alerts on them are **designed, not coded**.

| Use | How |
|---|---|
| Answer "why did it say that?" | Read the run's steps in order |
| Billing and spending caps | Add up cost by user, tenant and model |
| Find waste | Look for repeated searches and tools that often fail |
| Build the evaluation set | Take failed or badly rated runs, if the customer's contract allows it, and remove personal data |
| Alerts | Queue wait over 5 s, over 1% failed runs, or a 20-page file over 60 s |

### 3.3 Is a prompt or tool change safe to ship?
**Decision:** Each change must pass four gates, and security cases must pass every time.
- **Why:** A prompt can look better on one question and be worse on fifty others.
- **Rejected:** One average score. It hides a loss in Thai, or one leaked file.
- **Cost:** Real model calls for every change, and people to maintain the questions.
- **How:** Code checks the numbers. A second model judges text answers, and people check a sample of its judgements. With 200 questions, a change of 1 or 2 points is noise, so we read each case that passed before and fails now.

| Gate | What runs | Stops the change if | State |
|---|---|---|---|
| 1. Tests | A fake model with scripted replies: limits, errors, permissions, resume | Any test fails | Built |
| 2. Evaluation set | 200 questions per use case, old version against new | A security case fails, or nobody accepts a newly failed case | Designed, not coded |
| 3. Small release | 5% of conversations for a day, then 25%. The old version stays ready for a quick return | Failures, cost or bad ratings rise | Designed, not coded |
| 4. Full release | Everyone | The same alerts fire | Designed, not coded |

### 3.4 The monthly spending cap for each user
**Decision:** Reserve a run's full cost limit before it starts, in one database update. **Designed, not coded**
- **Why:** Ten runs started together would all pass a simple "spent so far" check.
- **Rejected:** Adding up costs at the end of the day. The money is already gone.
- **Cost:** Near the cap, a user can be refused although a small run would have fitted.
- **How:** The update succeeds only if `spent + reserved + run limit <= cap`. If not, the user is told when the cap resets. At the end, the real cost is booked and the rest is released. Today only the $0.50 limit per run is **built**.

## 4. Document ingestion for the Retrieval API
The Retrieval API has three parts: the ingestion worker makes a file searchable, Qdrant is the index, and the search service has the search endpoint that the agent's tools call. Uploads enter through the same API as questions, so sign-in and tenant checks are in one place. **Built**

### 4.1 From upload to searchable, and how each file type is handled
**Decision:** Text documents are indexed for search. Spreadsheets are not indexed: Python calculates from the real cells. **Built**
- **Why:** Search returns some rows, not all. A total built from it would look right and be wrong.
- **Rejected:** Turning spreadsheet rows into text and searching them.
- **Cost:** Two paths to maintain, and a sandbox start of about 2 s for each calculation.
```mermaid
flowchart LR
    up["Upload<br/>check type and size"] --> save[("Save original,<br/>file row and job")]
    save --> kind{"File type"}
    kind -->|"PDF with text,<br/>TXT, MD"| text["Read the text"]
    kind -->|"Scanned page,<br/>table, chart"| ocr["Read with a<br/>vision model"]
    kind -->|"Word,<br/>PowerPoint"| office["Read the<br/>file's XML"]
    kind -->|"Excel, CSV"| layout["Describe the layout:<br/>sheets, columns, totals"]
    text --> chunk["Split into chunks<br/>with their location"]
    ocr --> chunk
    office --> chunk
    chunk --> index[("Embed and save<br/>in Qdrant")]
    index --> ready(["Ready for<br/>questions"])
    layout --> ready

    classDef built fill:#e3f4ea,stroke:#1d7a45,color:#111
    classDef design fill:#fff4dc,stroke:#a86a00,color:#111,stroke-dasharray:5 3
    class up,save,kind,text,layout,chunk,index,ready built
    class ocr,office design
```

Green is **built**, yellow is **designed, not coded**.

| File type | Special handling | Source shown | State |
|---|---|---|---|
| PDF with text, TXT, MD | Read page by page, or by line. Older Thai encodings also work | Page or lines | Built |
| Scanned PDF | Decided for each page, because many files mix both. Today a fully scanned file is refused with a clear message, and single scanned pages are skipped | Page, marked "read by OCR" | Designed, not coded |
| Table or chart in a PDF | Table becomes a text table, and its numbers are checked against the page's text. Chart becomes a description | Page | Designed, not coded |
| Word, PowerPoint | Headings, text, tables, notes, and the numbers stored inside charts | Section or slide | Designed, not coded |
| Excel (`.xlsx`), CSV | Finds the header and total rows, so a total is not counted twice. Charts are ignored, because their numbers are in the cells | Sheet | Built |

**OCR (designed, not coded):** Use a vision model through the LLM gateway, which is already there and can read text, tables and charts.
- **Rejected for now:** Google Document AI. For Singapore, its [regions](https://docs.cloud.google.com/document-ai/docs/regions) page lists only a preview version, and its [languages](https://docs.cloud.google.com/document-ai/docs/languages) page says that version is not offered there.
- **Cost:** A vision model can invent text. So we mark these chunks and test on 100 Thai and English pages.

**A 20-page file ready in 1 minute.** This is the slow case, where every page is a scan:

| Stage | Assumption | Time |
|---|---|---|
| Wait for a worker, make page images | Two ingestion pods are always on | 4 s |
| Read 20 pages | 8 at a time, 8 s each, so 3 rounds | 24 s |
| Embed about 70 chunks and save them | 3 batches of up to 32, 1 s each, then 1 s to save | 4 s |
| **Total** | Leaves 28 s spare | **32 s** |

200 uploads in an 8-hour day is one every 2.4 minutes, so bursts matter more than the average. Two pods with 4 files each keep 8 uploads at once within the minute, if the gateway accepts 64 page reads at the same time (assumption). More pods start for larger bursts.

**The largest files.** The limits are 50 MB, checked at upload, and 200 pages for a PDF, checked when it is read. A file over a limit is refused with a message that names the limit. **Built**

A 200-page scan would take about 4 minutes, with the same assumptions as above (**designed, not coded**). The 1-minute target is for a typical 20-page file.

| Stage | Calculation | Time |
|---|---|---|
| Wait for a worker, start on the page images | Later images are made while earlier pages are read | 4 s |
| Read 200 pages | 8 at a time, 8 s each, so 25 rounds | 200 s |
| Embed about 700 chunks and save them | 22 batches of up to 32, 1 s each, then about 5 s to save | 27 s |
| **Total** | | **231 s** |

The user sees the progress, such as "120 of 200 pages" (**designed, not coded**). A large scan reads at most 8 pages at a time, so it takes one of the 8 places for those 4 minutes and leaves the others free. Several at once would make small files wait until more pods start.

### 4.2 What is indexed and where, and the search tools
**Decision:** Each chunk is stored in Qdrant with two vectors, one for meaning and one for exact words. **Built**
- **Why:** Meaning finds the same idea in Thai and English, if the embedding model knows both. Words find names, codes and numbers.
- **Rejected:** Vertex AI Vector Search, because it cannot run on a laptop or in tests. Elasticsearch, because it is heavier and we need only a small part of it.
- **Cost:** One more store to run and back up.
- **How:** A chunk has about 900 characters and never crosses a page, so a source is one exact page. Thai has no spaces between words, so a Thai word splitter prepares documents and questions. The best 30 by meaning and the best 30 by words are merged by rank position. **Built**

| Tool for the agent | Input | Returns | State |
|---|---|---|---|
| `search_document` | A question, and up to 20 files | The 6 best passages, each with its source | Built |
| `read_pages` | A file, and up to 10 pages | The full text in order, for "summarise chapter 3" | Designed, not coded |
| `run_python` | Code, and up to 10 spreadsheets | What the code printed | Built |
| `show_rows` | A spreadsheet, a sheet, and up to 10 conditions | How many rows match. The rows themselves go to the user, next to the answer, and not to the model | Built |

### 4.3 A deleted file, and a change of embedding model
**Deleted file. Decision:** Hide it at once, then erase it in a background job. **Built**
- **Why:** The user sees it gone immediately, and a failed erase is tried again.
- **Rejected:** Erasing inside the request. If Qdrant were down, the file would be half deleted.
- **Cost:** For a few seconds the data still exists, but no tool can reach it.
- **Also:** Files are checked before every tool call, so a run in progress loses access too. Old answers and steps may still quote the file until the 90-day rule removes the steps. Erasing those quotes on request is **designed, not coded**.

**New embedding model. Decision:** Each model gets its own collection, because vectors from two models cannot be compared. **Built**
- **Why:** Old and new vectors can never mix.
- **Rejected:** Overwriting vectors in place. Search would be wrong until the last file is done.
- **Cost:** Double storage during the change.
- **Today:** `make reindex` reads every document again, and each one cannot be searched until its turn is done. The old collection must be removed by hand.
- **Without downtime (designed, not coded):** Send uploads and deletions to both collections. Fill the new one from saved extracted text, so OCR is not paid for twice. Compare both on the questions in 4.4. Then switch model and collection together, and delete the old one after two weeks.

### 4.4 How retrieval quality is measured
**Decision:** Measure search separately from answers, on 200 questions with a known correct page. **Designed, not coded**
- **Why:** Otherwise we cannot tell whether search missed the page or the model ignored it.
- **Rejected:** Judging only the final answer.
- **Cost:** People must write and label the questions.
- **How:** Results are shown separately for Thai, English, mixed files and each file type. Labels name pages, not chunks, so they still work after we change the chunk size.

| Measure | What it tells us | First target (assumption) |
|---|---|---|
| Recall@30 | Is the right page among the 30 candidates? If not, fix reading, chunks or embeddings | 97% |
| Recall@6 | Is it among the 6 passages the model gets? If not, fix the ranking | 90% |
| Correct source | Does the named page support the sentence? | 95% |
| Correct "not in the file" | Does the agent admit that the answer is missing? | 90% |

## 5. Deployment on GCP
Everything in this section is **designed, not coded**, unless marked. The code runs today in Docker Compose.
### 5.1 Deployment of the runtime and the ingestion pipeline
**Decision:** Run all our services on GKE Autopilot (managed Kubernetes) in Singapore.
- **Why:** Long-lived workers, a store with disks, and network rules between services fit on one platform.
- **Rejected:** Cloud Run. It is simpler, but Qdrant would need a second platform.
- **Cost:** Kubernetes needs more skill to operate.
```mermaid
flowchart TB
    user["Users"] --> lb["Load balancer + Cloud Armor<br/>only public address"]

    subgraph vpc["Private network, Singapore, three zones"]
        api["API<br/>3+ pods"]
        runw["Run workers<br/>8 to 24 pods"]
        ingw["Ingestion workers<br/>2 to 6 pods"]
        tools["Tool server<br/>3+ pods"]
        search["Search service, 2+ pods<br/>Qdrant, 3 pods with disks"]
        sql[("Cloud SQL<br/>PostgreSQL, two zones")]
        gcs[("Cloud Storage<br/>originals")]
    end

    given["Given: LLM gateway,<br/>web search, sandbox"]

    lb --> api
    api --> sql
    api --> gcs
    runw --> sql
    runw --> tools
    runw --> given
    ingw --> sql
    ingw --> gcs
    ingw --> search
    ingw --> given
    tools --> search
    tools --> gcs
    tools --> given
    search --> given

    classDef ours fill:#e6eefc,stroke:#2457d6,color:#111
    classDef given fill:#f3f4f6,stroke:#8a9099,color:#111
    class lb,api,runw,ingw,tools,search,gcs ours
    class user,sql,given given
```

- **Scaling:** Run workers scale by queued plus running runs ÷ 25, not by CPU, because they mostly wait.
- **Streams:** The load balancer [cuts a response after 30 s by default](https://docs.cloud.google.com/load-balancing/docs/https/request-distribution), even while data flows. We set one hour.
- **New versions:** A worker that is told to stop hands its runs over at once (**Built**).

### 5.2 How the deployment is secured
**Decision:** Use several independent layers, so one mistake does not expose a tenant's data.
- **Why:** The tool server handles web pages and code written by a model. We assume it can be tricked.
- **Rejected:** A separate database and index for each tenant. It is safer, but means hundreds of databases to update. A customer whose contract demands it can get a separate deployment.
- **Cost:** Each new connection needs a network rule and an identity.

| Area | Control | State |
|---|---|---|
| **Network boundaries** | One public address. Traffic between services is blocked unless listed. Pods cannot reach the internet, except the sign-in provider's public keys. Assumption: the given services have private addresses | Designed, not coded |
| | Locally, Qdrant, the sandbox and web search are on closed Docker networks | Built |
| **Secrets** | Secret Manager, with separate secrets for each service. Only the LLM gateway holds model provider keys | Designed, not coded |
| | No secrets in code or images. A service without its secret does not start | Built |
| **Access between services** | Each call carries a signed identity for one receiving service, valid for 2 minutes. The tool server's key can read files but not change them | Built |
| | Each service has its own Google identity (Workload Identity). Only Cloud Storage's S3 API still needs a key per service, kept in Secret Manager | Designed, not coded |
| **One tenant's data away from another's** | The tenant comes from our own table, never from the request. Every request for user data is checked against it | Built |
| | Row-level security: PostgreSQL hides other tenants' rows, even if a filter is forgotten | Designed, not coded |
| | Only the search service reaches Qdrant. It takes the tenant from the signed identity | Built |
| | Tools see only the files of this chat, and each Python call gets a new sandbox (the local stand-in shares one container) | Built |

## 6. Deep dive: human in the loop
**Decision:** Pausing means saving the open tool call and ending the job. Resuming means queueing a new job. Approvals are **built**. Questions from the agent are **designed, not coded**.
- **Why:** Waiting three hours then costs the same as waiting three seconds: a few database rows.
- **Rejected:** A worker that waits, because waiting users would fill every place and a deployment would lose them. Also a workflow engine such as Temporal, because it is another system to run for one kind of wait.
- **Cost:** A tool with a side effect must be safe to repeat, because a crash can cause a second call.

### 6.1 How a run pauses and resumes
```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant A as API
    participant P as PostgreSQL
    participant W1 as Worker 1
    participant W2 as Worker 2
    participant T as Tool server

    W1->>W1: Model asks for save_report
    W1->>P: Save approval request, run waits, job done
    A-->>U: approval_required, stream ends
    Note over U,T: Three hours. No worker, connection or sandbox is held
    U->>A: Approve
    A->>P: Check permission again, save decision, queue new job
    W2->>P: Claim the job, read the saved steps
    W2->>T: save_report with run ID + call ID
    W2->>P: Save the step, continue the loop
    A-->>U: Stream until done
```

**The agent asks a question (designed, not coded):** `ask_user` is a tool of the runtime with a question and up to four suggested answers. It pauses in the same way, and the user's answer becomes the tool's result. A run may ask at most three questions.

### 6.2 Where the paused state lives
Everything is in PostgreSQL. No process remembers anything. **Built**

| Table | Holds | Why |
|---|---|---|
| `runs` | Status, and the exact prompt, tool list and chat from the start | A new prompt released during the wait changes nothing |
| `steps` | Each result so far, and the call that is waiting | The loop sees a call without a result and knows what to do |
| `approvals` | The exact arguments, decision and end time | What the user approved is exactly what runs |

| What can go wrong | Result | State |
|---|---|---|
| During the wait, the user lost the permission or a file was deleted | Approving is refused, but rejecting still works. A deleted file cannot be read | Built |
| The spending cap is used up | The run ends with a message, and the tool does not run | Designed, not coded |
| Two clicks, or approval at the moment of expiry | The run is locked first, so exactly one wins | Built |
| The worker dies after the tool ran, before the step was saved | The call repeats with the same key, and the tool returns the first result | Built |

### 6.3 If the user never answers
**Decision:** After 24 hours the run expires and the tool does not run. Silence never means yes. **Built**
- **Why:** An old request may no longer be what the user wants.
- **Rejected:** Letting the model continue without an answer. It would spend money while nobody is there.
- **Cost:** The user must ask again. Until then, that chat accepts no new question unless the user rejects or stops the run. A reminder one hour before the end is **designed, not coded**.

## 7. What I would not build in version 1

| Left out | Why it can wait | What would make me build it (limits are assumptions) |
|---|---|---|
| **Sub-agents** | Both use cases fit in one agent with few tools. Handing over work adds cost and loses detail | Runs often fill the model's context, or a use case needs over 15 tools and picks wrong ones |
| **Memory across chats** | A wrong memory is hard to notice and needs its own deletion rules | Over 10% of chats repeat the same facts about the user |
| **Redis for live tokens** | PostgreSQL should carry 500 runs, and one store less can fail | Tokens arrive over 1 s late, or the target passes 1,000 runs |
| **A reranker** (a second model that sorts search results) | It adds time and cost to every search | Recall@30 is good, but Recall@6 stays under 90% |
| **Sandboxes that stay open during a run** | A new one costs about 2 s, and nothing leaks between calls | Loading the same file again takes over 20% of the time in data analysis runs |
